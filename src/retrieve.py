"""Paso 6: busca los chunks más parecidos a una pregunta.

La pregunta no se trocea: entera se convierte en un vector con el MISMO modelo que indexó
la colección (se lee de los metadatos de la colección, para no mezclar "mapas"), y Chroma
devuelve los k chunks cuyos vectores están más cerca (similitud coseno).

Lo usan evaluate.py (paso 6), la generación de respuestas (paso 7) y la app (paso 9).

Uso (desde la raíz del proyecto, después de index.py):
    python src/retrieve.py "¿Las prácticas se cobran?"
    python src/retrieve.py "¿Quién forma el tribunal?" -k 3 --documento tfgm_esi
"""
import argparse
import json
import re
import sys

import chromadb

from index import CHUNKS, INDICE, MODELO, PREFIJOS, cargar_modelo, nombre_coleccion

SUFIJO_PARTE = re.compile(r"_p\d+$")

# Paso 8, experimento B: búsqueda diversificada por reglamento. El reglamento de la ESI usa la
# sigla "TFG" en todas partes y tapa al reglamento marco, aunque buscando solo dentro del marco
# su artículo correcto sale casi siempre el primero. Si entre los VENTANA primeros resultados
# hay alguno de la ESI (la pregunta es de TFG), se reservan RESERVA_MARCO de esos puestos para
# los mejores chunks del marco. 0 = desactivado (búsqueda normal, la de la línea base de los
# pasos 6 y 7). Solo se usa en la búsqueda por fragmentos (Buscador, opción --fragmentos de
# generate.py); la app usa ContextoPorTema, que no la necesita.
DOCUMENTO_ESPECIFICO = "tfgm_esi"
DOCUMENTO_MARCO = "tfg_uca_2012"
RESERVA_MARCO = 1  # el mejor valor del experimento B1 (0 reproduce la línea base)
# Primeros resultados que se miran: en la búsqueda por fragmentos, los que recibe el LLM; en
# ContextoPorTema, los que deciden de qué tema es la pregunta.
VENTANA = 5
# Cómo entran los chunks del marco: "sustituir" ocupa los últimos puestos de la ventana
# (experimento B1); "añadir" los pone detrás de la ventana, que crece (experimento B1+).
MODO_MARCO = "añadir"  # el mejor modo del experimento B1+


def unidad(id_chunk: str) -> str:
    """Id del artículo o disposición al que pertenece un chunk: quita el sufijo _p1, _p2..."""
    return SUFIJO_PARTE.sub("", id_chunk)


class Buscador:
    """Abre la colección de un modelo y carga ese modelo una sola vez.

    Es una clase (y no una función suelta) porque cargar el modelo tarda unos segundos:
    se hace al crear el buscador y después cada búsqueda solo calcula un embedding.
    """

    def __init__(self, modelo: str = MODELO, reserva_marco: int = RESERVA_MARCO,
                 modo_marco: str = MODO_MARCO):
        self.reserva_marco = reserva_marco
        self.modo_marco = modo_marco
        cliente = chromadb.PersistentClient(path=str(INDICE))
        self.coleccion = cliente.get_collection(nombre_coleccion(modelo))
        # El modelo que indexó la colección es el que hay que usar con las preguntas.
        self.nombre_modelo = self.coleccion.metadata["modelo"]
        self.modelo = cargar_modelo(self.nombre_modelo)
        self.prefijo = PREFIJOS.get(self.nombre_modelo, ("", ""))[1]

    def buscar(self, pregunta: str, k: int = 5, filtro: dict | None = None) -> list[dict]:
        """Devuelve los k chunks más parecidos a la pregunta, del más al menos parecido.

        filtro: condición sobre los metadatos, por ejemplo {"documento": "tfgm_esi"}.
        Cada resultado tiene id, unidad, similitud, texto y los metadatos del chunk.
        Sin filtro y con reserva_marco > 0, aplica la búsqueda diversificada (diversificar).
        """
        vector = self.modelo.encode([self.prefijo + pregunta], normalize_embeddings=True).tolist()
        resultados = self._consultar(vector, k, filtro)
        if filtro is None and self.reserva_marco > 0:
            resultados = self.diversificar(vector, resultados, k)
        return resultados

    def diversificar(self, vector: list, resultados: list[dict], k: int) -> list[dict]:
        """Asegura RESERVA_MARCO chunks del marco entre los VENTANA primeros si la pregunta es de TFG.

        Modo "sustituir": los del marco que faltan ocupan los últimos puestos de la ventana, y
        los que salen bajan, en su orden, justo detrás. El 1.er resultado no cambia.
        Modo "añadir": la ventana se queda igual y los del marco van justo detrás; se
        devuelven k + los añadidos, para que el LLM los reciba todos.
        """
        n = min(VENTANA, k)
        ventana = resultados[:n]
        if not any(r["documento"] == DOCUMENTO_ESPECIFICO for r in ventana):
            return resultados  # no es una pregunta de TFG
        faltan = self.reserva_marco - sum(r["documento"] == DOCUMENTO_MARCO for r in ventana)
        if faltan <= 0:
            return resultados  # el marco ya tiene sus puestos
        ids = {r["id"] for r in ventana}
        marco = [r for r in self._consultar(vector, n, {"documento": DOCUMENTO_MARCO})
                 if r["id"] not in ids][:faltan]
        nuevos = {r["id"] for r in marco}
        resto = [r for r in resultados if r["id"] not in nuevos]
        if self.modo_marco == "añadir":
            return (resto[:n] + marco + resto[n:])[:k + len(marco)]
        quedan = n - len(marco)
        return (resto[:quedan] + marco + resto[quedan:])[:k]

    def _consultar(self, vector: list, k: int, filtro: dict | None) -> list[dict]:
        r = self.coleccion.query(query_embeddings=vector, n_results=k, where=filtro,
                                 include=["documents", "metadatas", "distances"])
        # query admite varias preguntas a la vez y devuelve una lista por pregunta: [0]
        return [{"id": id_, "unidad": unidad(id_), "similitud": 1 - distancia,
                 "texto": texto, **metadatos}
                for id_, distancia, texto, metadatos in
                zip(r["ids"][0], r["distances"][0], r["documents"][0], r["metadatas"][0])]


class ContextoCompleto:
    """Paso 8, experimento E: en vez de buscar, devuelve SIEMPRE todos los chunks.

    Tiene el mismo método buscar() que Buscador, así que generate.py y
    evaluate_generation.py funcionan igual con uno u otro. Los chunks salen en el orden de
    los reglamentos (el de chunks.json), con los mismos campos que una búsqueda normal.
    """

    def __init__(self, modelo: str = MODELO):
        coleccion = chromadb.PersistentClient(path=str(INDICE)).get_collection(nombre_coleccion(modelo))
        r = coleccion.get(include=["documents", "metadatas"])
        orden = {c["id"]: i for i, c in enumerate(json.loads(CHUNKS.read_text(encoding="utf-8")))}
        filas = sorted(zip(r["ids"], r["documents"], r["metadatas"]), key=lambda f: orden[f[0]])
        self.resultados = [{"id": id_, "unidad": unidad(id_), "similitud": None, "texto": texto, **meta}
                           for id_, texto, meta in filas]
        self.nombre_modelo = "contexto completo"

    def buscar(self, pregunta: str, k: int = 5, filtro: dict | None = None) -> list[dict]:
        return list(self.resultados)  # k y filtro se ignoran: siempre va todo


# v2: cada documento nuevo va en su propio tema, para que una pregunta solo cargue con lo que
# necesita (cada tema se manda entero al LLM).
TEMAS = {"tfg": ["tfg_uca_2012", "tfgm_esi", "calendario_esi_26_27"],
         "practicas": ["practicas_uca_2012", "cotizacion_practicas_lgss"],  # + la cotización (BOE)
         "evaluacion": ["evaluacion_uca_2024"],             # notas, convocatorias, reclamaciones
         "master": ["acceso_master_dua_26_27"],             # acceso a máster en Andalucía (2026-27)
         "reconocimiento": ["reconocimiento_creditos_uca"]}  # convalidar créditos
TEMA_DE = {doc: tema for tema, docs in TEMAS.items() for doc in docs}
# Partes de otro tema que también recibe un tema. Los reglamentos de TFG remiten a otros para la
# nota, las reclamaciones y las convalidaciones ("¿nota mínima para aprobar el TFG?", "¿puedo
# convalidar el TFG?"), pero esas preguntas se enrutan solo a TFG. Van con él los capítulos de
# calificación (III) y de revisión y reclamación (IV) del reglamento de evaluación (unos 3 000
# tokens) y los fragmentos del de reconocimiento que hablan del TFG, no los reglamentos enteros.
EXTRA_TEMA = {"tfg": lambda r: (r["documento"] == "evaluacion_uca_2024"
                                and r["seccion"].startswith(("CAPÍTULO III", "CAPÍTULO IV")))
              or (r["documento"] == "reconocimiento_creditos_uca" and "Trabajo Fin de Grado" in r["texto"])}


class ContextoPorTema:
    """Paso 8, experimento G: recupera TEMAS enteros en vez de fragmentos.

    1. Búsqueda normal (sin diversificar): los VENTANA primeros resultados dicen de qué
       tema es la pregunta (los temas de sus documentos).
    2. Devuelve todos los chunks de los reglamentos de esos temas, completos y en orden.
    Si los primeros resultados son de dos temas, van los dos (equivale a ContextoCompleto).
    """

    def __init__(self, modelo: str = MODELO):
        self.buscador = Buscador(modelo, reserva_marco=0)
        self.todos = ContextoCompleto(modelo).resultados
        self.nombre_modelo = "contexto por tema"

    def temas(self, pregunta: str) -> set[str]:
        return {TEMA_DE[r["documento"]] for r in self.buscador.buscar(pregunta, k=VENTANA)}

    def buscar(self, pregunta: str, k: int = 5, filtro: dict | None = None) -> list[dict]:
        temas = self.temas(pregunta)
        extras = [EXTRA_TEMA[t] for t in temas if t in EXTRA_TEMA]
        return [r for r in self.todos  # k y filtro se ignoran
                if TEMA_DE[r["documento"]] in temas or any(extra(r) for extra in extras)]


def cita(resultado: dict) -> str:
    """Referencia legible de un chunk: 'Art. 22 (apartados 7-14) · practicas_uca_2012'."""
    if resultado["tipo"] == "articulo":
        texto = f"Art. {resultado['numero']}" + (f" {resultado['sufijo']}" if resultado.get("sufijo") else "")
    else:
        # Las disposiciones vienen en mayúsculas ("DISPOSICIÓN ADICIONAL PRIMERA"); los títulos
        # del calendario no ("Convocatoria de enero de 2027"), y capitalize() bajaría "TFG/M".
        titulo = resultado["titulo"]
        texto = titulo.capitalize() if titulo.isupper() else titulo
    if resultado["apartados"]:
        plural = "s" if "-" in resultado["apartados"] else ""
        texto += f" (apartado{plural} {resultado['apartados']})"
    return f"{texto} · {resultado['documento']}"


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8")  # tildes en la consola de Windows
    parser = argparse.ArgumentParser(description="Busca los chunks más parecidos a una pregunta.")
    parser.add_argument("pregunta")
    parser.add_argument("-k", type=int, default=5, help="número de resultados (por defecto 5)")
    parser.add_argument("--documento", help="buscar solo en este reglamento (id de sources.csv)")
    parser.add_argument("--modelo", default=MODELO, help=f"colección a usar (por defecto {MODELO})")
    parser.add_argument("--reserva-marco", type=int, default=RESERVA_MARCO,
                        help=f"puestos reservados al reglamento marco en preguntas de TFG (por defecto {RESERVA_MARCO})")
    args = parser.parse_args()

    buscador = Buscador(args.modelo, args.reserva_marco)
    filtro = {"documento": args.documento} if args.documento else None
    for i, r in enumerate(buscador.buscar(args.pregunta, args.k, filtro), start=1):
        print(f"\n{i}. [{r['similitud']:.3f}] {cita(r)} · {r['titulo']}")
        print("   " + r["texto"][:300].replace("\n", "\n   ") + ("..." if len(r["texto"]) > 300 else ""))


if __name__ == "__main__":
    main()
