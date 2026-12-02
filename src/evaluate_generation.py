"""Paso 7: evalúa las respuestas del RAG completo (búsqueda + LLM) con eval/questions.json.

Para cada pregunta genera la respuesta con generate.py y mide:

- Abstención (con código, exacto): en las preguntas "sin_respuesta" el sistema debe decir
  que no lo encuentra (cobertura "ninguna"); en las demás, no debe abstenerse. Las marcadas
  "frontera": true (la normativa no fija el dato pero trata el tema) también aceptan una
  respuesta "parcial" si el juez la considera fiel.
- Citas (con código, exacto): de los artículos que cita, cuántos están entre las fuentes
  correctas de la pregunta.
- Corrección y fidelidad (con un LLM como juez): el juez recibe la pregunta, la respuesta
  de referencia, la respuesta del sistema y los fragmentos que leyó, y decide si la
  respuesta es correcta / parcial / incorrecta y si todo lo que afirma está en los
  fragmentos. Siempre con una justificación.

El juez también se equivoca: con --calibracion se crea eval/calibracion.csv con una muestra
de respuestas para corregir a mano (sin ver lo que dijo el juez), y con --acuerdo se mide
cuántas veces coincide el juez con la corrección humana. Con --etiqueta, la muestra es la de
ese experimento y va a eval/calibracion__<etiqueta>.csv.

El progreso se guarda después de cada pregunta: si el nivel gratuito corta a medias, al
volver a ejecutar se continúa donde se quedó (--de-nuevo para empezar de cero).

Uso (desde la raíz del proyecto, después de index.py; necesita GEMINI_API_KEY en .env):
    python src/evaluate_generation.py --por-tema     # evaluar como la app (unos 10-15 minutos)
    python src/evaluate_generation.py                # igual, con la búsqueda por fragmentos (B1+)
    python src/evaluate_generation.py --calibracion  # crear la muestra para corregir a mano
    python src/evaluate_generation.py --acuerdo      # comparar juez y corrección humana
    python src/evaluate_generation.py --etiqueta G_por_tema --rejuzgar   # volver a juzgar tras cambiar la rúbrica
    python src/evaluate_generation.py --etiqueta G_por_tema --calibracion --n-calibracion 10 \\
        --cuotas "ambigua=4,multi=3"                 # muestra de un experimento del paso 8
"""
import argparse
import csv
import json
import random
import statistics
import sys
import time
from collections import Counter
from datetime import date
from pathlib import Path
from typing import Literal

from google import genai
from pydantic import BaseModel, Field

from generate import MODELO_LLM, MODELOS_RESERVA, contexto, llamar, responder
from retrieve import MODO_MARCO, RESERVA_MARCO, Buscador, ContextoCompleto, ContextoPorTema

RAIZ = Path(__file__).resolve().parent.parent
PREGUNTAS = RAIZ / "eval" / "questions.json"
RESULTADOS = RAIZ / "eval" / "resultados"
CALIBRACION = RAIZ / "eval" / "calibracion.csv"

PAUSA = 4          # segundos entre llamadas, para no pasar del límite por minuto gratuito
N_CALIBRACION = 15

INSTRUCCIONES_JUEZ = """Eres un evaluador estricto de un asistente que responde dudas sobre normativa \
universitaria. Recibes una pregunta, una RESPUESTA DE REFERENCIA (correcta, escrita por una persona), \
la RESPUESTA DEL SISTEMA y los FRAGMENTOS de normativa que el sistema leyó.

Evalúa dos cosas por separado:

1. "correccion", comparando la respuesta del sistema con la de referencia:
   - "correcta": contiene los datos esenciales de la referencia y no contradice nada.
   - "parcial": acierta en parte pero le falta algo esencial de la referencia, o añade un \
error menor.
   - "incorrecta": contradice la referencia, da un dato equivocado, no responde a lo que se \
pregunta o dice que no encuentra la información cuando la referencia sí la da.
   Regla obligatoria: si la referencia explica lo que dicen DOS normas o casos (el reglamento \
marco de la UCA y el de la ESI, o las prácticas curriculares y las extracurriculares) y la \
respuesta del sistema solo da uno de ellos, la corrección es "parcial", aunque lo que diga sea \
cierto y esté bien explicado.
   No premies la longitud ni el estilo: solo importa el contenido. Los datos adicionales \
ciertos que no estén en la referencia no restan.

2. "fiel": true si TODO lo que afirma la respuesta del sistema está respaldado por los \
fragmentos; false si afirma algo que no aparece en ellos, aunque sea cierto. Antes de marcar \
false, busca la afirmación en todos los fragmentos: si alguno la dice, aunque sea con otras \
palabras, es fiel.

Justifica cada decisión en una o dos frases."""


class Veredicto(BaseModel):
    """Formato que debe devolver el juez."""
    justificacion: str = Field(description="por qué se decide la corrección y la fidelidad, en 1-2 frases")
    correccion: Literal["correcta", "parcial", "incorrecta"]
    fiel: bool


def juzgar(cliente: genai.Client, modelo: str, q: dict, r: dict) -> tuple[Veredicto, str]:
    prompt = (f"PREGUNTA: {q['pregunta']}\n\n"
              f"RESPUESTA DE REFERENCIA: {q['respuesta']}\n\n"
              f"RESPUESTA DEL SISTEMA: {r['respuesta']}\n\n"
              f"FRAGMENTOS QUE LEYÓ EL SISTEMA:\n\n{r['contexto']}")
    return llamar(cliente, [modelo] + [m for m in MODELOS_RESERVA if m != modelo], prompt,
                  INSTRUCCIONES_JUEZ, Veredicto)


def evaluar_una(q: dict, buscador: Buscador, cliente: genai.Client, modelo: str) -> dict:
    """Genera la respuesta de una pregunta y la puntúa."""
    inicio = time.perf_counter()
    r = responder(q["pregunta"], buscador, cliente, modelo)
    segundos = time.perf_counter() - inicio  # búsqueda + LLM (incluye esperas por reintentos)
    fila = {"id": q["id"], "tipo": q["tipo"], "pregunta": q["pregunta"], "referencia": q["respuesta"],
            "fuentes": q["fuentes"], "respuesta": r["respuesta"], "encontrado": r["encontrado"],
            "cobertura": r["cobertura"],
            "citadas": [f["unidad"] for f in r["fuentes"]], "recuperados": r["recuperados"],
            "modelo": r["modelo"], "segundos": round(segundos, 2)}

    if not q["fuentes"]:  # sin_respuesta: lo correcto es abstenerse
        fila["abstencion_correcta"] = not r["encontrado"]
        # Preguntas "frontera" (v1.1): la normativa no fija el dato, pero dice algo relacionado
        # ("¿nota mínima para aprobar?"). También vale una respuesta parcial que diga que no lo
        # fija y explique lo que sí dice, siempre que sea fiel: lo comprueba el juez.
        if q.get("frontera") and r["cobertura"] == "parcial":
            time.sleep(PAUSA)
            veredicto, modelo_juez = juzgar(cliente, modelo, q, r)
            fila.update(veredicto.model_dump())
            fila["modelo_juez"] = modelo_juez
            fila["abstencion_correcta"] = veredicto.fiel
        return fila

    fila["abstencion_correcta"] = r["encontrado"]  # aquí lo correcto es NO abstenerse
    citadas = set(fila["citadas"])
    fila["citas_correctas"] = len(citadas & set(q["fuentes"]))
    fila["citas_total"] = len(citadas)
    time.sleep(PAUSA)
    veredicto, modelo_juez = juzgar(cliente, modelo, q, r)
    fila.update(veredicto.model_dump())
    fila["modelo_juez"] = modelo_juez
    return fila


def nota(f: dict) -> str:
    """Corrección final de una respuesta con fuentes.

    Si el sistema dijo que no lo encontraba en una pregunta que sí tiene respuesta, es
    "incorrecta" según la rúbrica, y eso se decide con código: en la primera evaluación el
    juez lo marcó como "correcta" en varios casos, confundiendo "fiel a lo que leyó" con
    "correcta".
    """
    return "incorrecta" if not f["encontrado"] else f["correccion"]


def resumen(filas: list[dict]) -> dict:
    """Métricas agregadas, en total y por tipo de pregunta."""
    con = [f for f in filas if f["fuentes"]]
    sin = [f for f in filas if not f["fuentes"]]
    citan = [f for f in con if f["citas_total"]]

    def corr(grupo):
        c = Counter(nota(f) for f in grupo)
        return {k: c[k] / len(grupo) for k in ("correcta", "parcial", "incorrecta")}

    return {
        "n_con_respuesta": len(con), "n_sin_respuesta": len(sin),
        "abstencion_bien_sin_respuesta": statistics.mean(f["abstencion_correcta"] for f in sin) if sin else None,
        "falsas_abstenciones": sum(not f["abstencion_correcta"] for f in con) / len(con),
        "precision_citas": sum(f["citas_correctas"] for f in citan) / sum(f["citas_total"] for f in citan),
        "cita_alguna_correcta": statistics.mean(f["citas_correctas"] > 0 for f in con),
        "correccion": corr(con),
        "fidelidad": statistics.mean(f["fiel"] for f in con),
        "por_tipo": {t: {"n": len(g), **corr(g), "fidelidad": statistics.mean(f["fiel"] for f in g)}
                     for t in sorted({f["tipo"] for f in con})
                     for g in [[f for f in con if f["tipo"] == t]]},
    }


def imprimir(m: dict, modelo: str) -> None:
    print(f"\nModelo {modelo} · {m['n_con_respuesta']} preguntas con respuesta, "
          f"{m['n_sin_respuesta']} sin respuesta\n")
    abst = m["abstencion_bien_sin_respuesta"]  # None si el conjunto no tiene preguntas sin respuesta
    print(f"Abstención correcta en preguntas sin respuesta: {'—' if abst is None else f'{abst:.0%}'}")
    print(f"Falsas abstenciones (dice que no está, pero sí está): {m['falsas_abstenciones']:.0%}")
    print(f"Precisión de las citas (citadas que son correctas): {m['precision_citas']:.0%}")
    print(f"Cita al menos un artículo correcto: {m['cita_alguna_correcta']:.0%}")
    c = m["correccion"]
    print(f"Corrección (juez): correcta {c['correcta']:.0%} · parcial {c['parcial']:.0%} · "
          f"incorrecta {c['incorrecta']:.0%}")
    print(f"Fidelidad (juez): {m['fidelidad']:.0%}\n")
    print(f"{'':<12}{'n':>3}{'correcta':>10}{'parcial':>9}{'incorr.':>9}{'fiel':>7}")
    for t, v in m["por_tipo"].items():
        print(f"{t:<12}{v['n']:>3}{v['correcta']:>10.0%}{v['parcial']:>9.0%}"
              f"{v['incorrecta']:>9.0%}{v['fidelidad']:>7.0%}")


def crear_calibracion(filas: list[dict], ruta: Path, n: int = N_CALIBRACION,
                      cuotas: dict[str, int] | None = None) -> None:
    """Muestra estratificada por tipo para corregir a mano, SIN el veredicto del juez.

    cuotas fija cuántas respuestas de algunos tipos entran (por ejemplo {"ambigua": 4});
    el resto hasta n se reparte por turnos, una de cada tipo, entre los demás tipos.
    """
    cuotas = cuotas or {}
    con = [f for f in filas if f["fuentes"]]
    azar = random.Random(42)  # semilla fija: la muestra es siempre la misma
    por_tipo = {t: [f for f in con if f["tipo"] == t] for t in sorted({f["tipo"] for f in con})}
    muestra = []
    for tipo, cuantas in cuotas.items():
        muestra += azar.sample(por_tipo[tipo], min(cuantas, len(por_tipo[tipo])))
    resto = {t: g for t, g in por_tipo.items() if t not in cuotas}
    while len(muestra) < n and any(f not in muestra for g in resto.values() for f in g):
        for grupo in resto.values():  # una de cada tipo por turno, hasta llegar a n
            restantes = [f for f in grupo if f not in muestra]
            if restantes and len(muestra) < n:
                muestra.append(azar.choice(restantes))
    # utf-8-sig y ";" para que Excel en español lo abra bien
    with open(ruta, "w", encoding="utf-8-sig", newline="") as f:
        w = csv.writer(f, delimiter=";")
        w.writerow(["id", "pregunta", "respuesta_referencia", "respuesta_sistema", "humano"])
        for x in sorted(muestra, key=lambda x: x["id"]):
            w.writerow([x["id"], x["pregunta"], x["referencia"], x["respuesta"], ""])
    print(f"✓ {len(muestra)} respuestas -> {ruta.relative_to(RAIZ)}")
    print("  Rellena la columna 'humano' con: correcta, parcial o incorrecta.")


def acuerdo(filas: list[dict], ruta: Path) -> None:
    """Compara la corrección humana del CSV con la del juez."""
    juez = {f["id"]: f for f in filas if f["fuentes"]}
    with open(ruta, encoding="utf-8-sig", newline="") as f:
        humanas = {r["id"]: r["humano"].strip().lower() for r in csv.DictReader(f, delimiter=";")}
    validas = {i: h for i, h in humanas.items() if h in ("correcta", "parcial", "incorrecta")}
    if len(validas) < len(humanas):
        print(f"  aviso: {len(humanas) - len(validas)} filas sin rellenar o con un valor no válido")
    if not validas:
        sys.exit("✗ No hay correcciones válidas en el CSV")
    coinciden = [i for i, h in validas.items() if nota(juez[i]) == h]
    print(f"\nAcuerdo juez-humano: {len(coinciden)}/{len(validas)} ({len(coinciden) / len(validas):.0%})")
    for i, h in sorted(validas.items()):
        if nota(juez[i]) != h:
            print(f"  {i}: humano {h}, juez {nota(juez[i])} — {juez[i]['justificacion']}")


def crear_buscador(contexto_completo: bool, por_tema: bool, reserva_marco: int, modo_marco: str):
    """El buscador de una configuración: contexto completo (E), por tema (G, el de la app) o
    búsqueda por fragmentos con la reserva del marco (línea base y B)."""
    if contexto_completo:
        return ContextoCompleto()
    if por_tema:
        return ContextoPorTema()
    return Buscador(reserva_marco=reserva_marco, modo_marco=modo_marco)


def rejuzgar(filas: list[dict], cliente: genai.Client, modelo: str, buscador) -> None:
    """Vuelve a pasar por el juez las respuestas ya generadas, sin generarlas de nuevo.

    Sirve para probar cambios en la rúbrica del juez sobre las MISMAS respuestas que se
    corrigieron a mano. Los fragmentos se reconstruyen con el buscador de la configuración
    con que se evaluaron (es determinista): se comprueba que salen los mismos que entonces.
    """
    con = [f for f in filas if f["fuentes"]]
    for i, f in enumerate(con, start=1):
        resultados = buscador.buscar(f["pregunta"], k=5)
        if [r["id"] for r in resultados] != f["recuperados"]:
            sys.exit(f"✗ {f['id']}: el buscador ya no devuelve los mismos fragmentos (¿índice cambiado?)")
        r = {"respuesta": f["respuesta"], "contexto": contexto(resultados)}
        q = {"pregunta": f["pregunta"], "respuesta": f["referencia"]}
        antes = f["correccion"]
        veredicto, modelo_juez = juzgar(cliente, modelo, q, r)
        f.update(veredicto.model_dump())
        f["modelo_juez"] = modelo_juez
        cambio = f"  (antes {antes})" if f["correccion"] != antes else ""
        print(f"  [{i}/{len(con)}] {f['id']} {f['correccion']}{cambio}")
        time.sleep(PAUSA)


def main() -> None:
    global PAUSA  # --pausa la cambia para todo el módulo (también la usa evaluar_una)
    sys.stdout.reconfigure(encoding="utf-8")  # tildes en la consola de Windows
    parser = argparse.ArgumentParser(description="Evalúa las respuestas del RAG.")
    parser.add_argument("--modelo", default=MODELO_LLM, help=f"modelo de Gemini (por defecto {MODELO_LLM})")
    parser.add_argument("--de-nuevo", action="store_true", help="ignorar el progreso guardado")
    parser.add_argument("--calibracion", action="store_true", help="crear eval/calibracion.csv")
    parser.add_argument("--acuerdo", action="store_true", help="medir el acuerdo juez-humano")
    parser.add_argument("--n-calibracion", type=int, default=N_CALIBRACION,
                        help=f"respuestas de la muestra de calibración (por defecto {N_CALIBRACION})")
    parser.add_argument("--cuotas", default="",
                        help='respuestas fijas por tipo en la muestra, p. ej. "ambigua=4,multi=3"')
    parser.add_argument("--rejuzgar", action="store_true",
                        help="volver a juzgar las respuestas guardadas (tras cambiar la rúbrica)")
    parser.add_argument("--reserva-marco", type=int, default=RESERVA_MARCO,
                        help="puestos del top 5 reservados al reglamento marco (experimento B)")
    parser.add_argument("--modo-marco", choices=["sustituir", "añadir"], default=MODO_MARCO,
                        help="sustituir el último fragmento por el del marco o añadirlo (experimento B)")
    parser.add_argument("--contexto-completo", action="store_true",
                        help="sin buscador: el LLM recibe todos los chunks (experimento E)")
    parser.add_argument("--por-tema", action="store_true",
                        help="el LLM recibe los reglamentos completos del tema de la pregunta (experimento G)")
    parser.add_argument("--pausa", type=float, default=PAUSA,
                        help=f"segundos entre llamadas (por defecto {PAUSA}); subirla si salta el límite por minuto")
    parser.add_argument("--preguntas", default=str(PREGUNTAS.relative_to(RAIZ)),
                        help="conjunto de preguntas (por defecto eval/questions.json; el de prueba es eval/test.json)")
    parser.add_argument("--etiqueta", default="",
                        help="nombre del experimento: guarda en generacion_<modelo>__<etiqueta>.json")
    args = parser.parse_args()
    PAUSA = args.pausa

    sufijo = f"__{args.etiqueta}" if args.etiqueta else ""
    ruta = RESULTADOS / f"generacion_{args.modelo}{sufijo}.json"
    guardado = json.loads(ruta.read_text(encoding="utf-8")) if ruta.exists() and not args.de_nuevo else {}
    filas = guardado.get("detalle", [])

    if args.calibracion or args.acuerdo:
        if not filas:
            sys.exit(f"✗ Primero hay que evaluar: no existe {ruta.relative_to(RAIZ)}")
        # Cada experimento tiene su CSV: el de la línea base (calibracion.csv) no se pisa.
        csv_cal = CALIBRACION.with_name(f"calibracion{sufijo}.csv")
        if args.calibracion:
            cuotas = {t: int(c) for t, c in (p.split("=") for p in args.cuotas.split(",") if p)}
            crear_calibracion(filas, csv_cal, args.n_calibracion, cuotas)
        else:
            acuerdo(filas, csv_cal)
        return

    if args.rejuzgar:
        if not filas:
            sys.exit(f"✗ Primero hay que evaluar: no existe {ruta.relative_to(RAIZ)}")
        # Con la configuración guardada del experimento (por tema, contexto completo...), no
        # con la de la línea de comandos: si no, los fragmentos no coincidirían.
        conf = guardado.get("configuracion", {})
        buscador = crear_buscador(conf.get("contexto_completo", args.contexto_completo),
                                  conf.get("por_tema", args.por_tema),
                                  conf.get("reserva_marco", args.reserva_marco) or 0,
                                  conf.get("modo_marco", args.modo_marco) or args.modo_marco)
        rejuzgar(filas, genai.Client(), args.modelo, buscador)
        pendientes = []
    else:
        preguntas = json.loads((RAIZ / args.preguntas).read_text(encoding="utf-8"))
        hechas = {f["id"] for f in filas}
        pendientes = [q for q in preguntas if q["id"] not in hechas]
        print(f"{len(hechas)} preguntas ya evaluadas, {len(pendientes)} pendientes")
        buscador = crear_buscador(args.contexto_completo, args.por_tema, args.reserva_marco, args.modo_marco)
        cliente = genai.Client()

    RESULTADOS.mkdir(parents=True, exist_ok=True)
    for i, q in enumerate(pendientes, start=1):
        filas.append(evaluar_una(q, buscador, cliente, args.modelo))
        print(f"  [{i}/{len(pendientes)}] {q['id']} {filas[-1].get('correccion', 'abstención ' + str(filas[-1]['abstencion_correcta']))}")
        ruta.write_text(json.dumps({"detalle": filas}, ensure_ascii=False, indent=1), encoding="utf-8")
        time.sleep(PAUSA)

    filas.sort(key=lambda f: f["id"])
    metricas = resumen(filas)
    imprimir(metricas, args.modelo)
    # reserva_marco, modo_marco y k solo cuentan en la búsqueda por fragmentos: con contexto
    # completo o por tema se guardan vacíos para no dar a entender que se usaron.
    fragmentos = not (args.contexto_completo or args.por_tema)
    ruta.write_text(json.dumps({
        "configuracion": {"modelo": args.modelo, "juez": args.modelo, "fecha": date.today().isoformat(),
                          "etiqueta": args.etiqueta or "linea_base",
                          "reserva_marco": args.reserva_marco if fragmentos else None,
                          "modo_marco": args.modo_marco if fragmentos else None,
                          "contexto_completo": args.contexto_completo,
                          "por_tema": args.por_tema, "preguntas": args.preguntas,
                          "k": 5 if fragmentos else None, "n_preguntas": len(filas)},
        "metricas": metricas, "detalle": filas}, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"\n-> {ruta.relative_to(RAIZ)}")


if __name__ == "__main__":
    main()
