"""Paso 7: responde una pregunta con un LLM a partir de los chunks recuperados.

1. retrieve.py decide de qué tema es la pregunta (TFG/TFM o prácticas) y devuelve los
   reglamentos de ese tema completos (ContextoPorTema, decisión del paso 8). Con
   --fragmentos se usan solo los k chunks más parecidos (Buscador, el RAG por fragmentos).
2. Se monta UN texto con los chunks numerados [1]..[n] y la pregunta, y se envía al LLM
   junto con las instrucciones (system prompt).
3. El LLM devuelve una salida estructurada (JSON): cuánto de la pregunta cubre la normativa
   (completa, parcial o ninguna), la respuesta con citas [n] y los números de los fragmentos
   que ha usado.

El LLM no busca nada por su cuenta ni tiene memoria entre preguntas: solo lee lo que le
mandamos. El proveedor es Gemini (nivel gratuito); la clave se lee de la variable de
entorno GEMINI_API_KEY, que se carga del archivo .env (ignorado por git).

El nivel gratuito a veces responde "alta demanda" (503) o "límite alcanzado" (429), o corta
la conexión: se reintenta con espera creciente y, si sigue fallando, se prueba con el modelo
de reserva. Si el 429 es del límite DIARIO, reintentar no sirve (no se recupera hasta el día
siguiente): se salta al modelo de reserva enseguida y ese modelo no se vuelve a intentar hasta
que Gemini dice que se recupera.

Uso (desde la raíz del proyecto, después de index.py):
    python src/generate.py "¿Las prácticas se cobran?"
    python src/generate.py "¿Cuántas horas al día?" --modelo gemini-3.5-flash-lite
    python src/generate.py "¿Quién forma el tribunal?" --fragmentos -k 5
"""
import argparse
import re
import sys
import time
from pathlib import Path
from typing import Literal

from dotenv import load_dotenv
from google import genai
from google.genai import errors, types

try:  # la librería de Gemini usa httpx2 (o httpx, según la versión) para las peticiones
    from httpx2 import TransportError
except ImportError:
    from httpx import TransportError
from pydantic import BaseModel, Field

from retrieve import Buscador, ContextoPorTema, cita

RAIZ = Path(__file__).resolve().parent.parent
load_dotenv(RAIZ / ".env")

# En el nivel gratuito, los modelos Flash completos respondían "alta demanda" (503) de forma
# persistente; los Flash-Lite sí responden.
MODELO_LLM = "gemini-3.5-flash-lite"
MODELOS_RESERVA = ["gemini-3.1-flash-lite"]
K = 5
REINTENTOS = 3
# Modelos con el límite diario agotado -> instante (time.monotonic) hasta el que no se intentan.
# Es memoria del proceso: la app la comparte entre todos los usuarios.
AGOTADOS: dict[str, float] = {}
ESPERA_DIARIA = 3600  # si Gemini no dice cuánto falta, se vuelve a probar al cabo de una hora


def limite_diario(error: Exception) -> float | None:
    """Segundos hasta que se recupera el modelo si el error es del límite diario; None si no lo es.

    Gemini indica el límite superado en el mensaje ("...PerDay...", "requests per day") y
    cuánto falta en RetryInfo ("retryDelay': '46280s'").
    """
    texto = str(error)
    if "PerDay" not in texto and "per day" not in texto.lower():
        return None
    espera = re.search(r"retryDelay'?:\s*'(\d+)s'", texto)
    return float(espera.group(1)) if espera else ESPERA_DIARIA

INSTRUCCIONES = """Eres un asistente que responde dudas de estudiantes sobre la normativa de la \
Universidad de Cádiz: Trabajos Fin de Grado y Máster (TFG/TFM) y prácticas académicas externas.

Reglas:
1. Responde ÚNICAMENTE con la información de los fragmentos de normativa que se te dan. No uses \
conocimientos propios ni normativa de otras universidades, aunque creas saber la respuesta.
2. Cita cada dato con el número de su fragmento entre corchetes, por ejemplo [2].
3. Antes de decir que algo no está, busca si la normativa trata el tema de la pregunta, aunque sea \
con otras palabras o de forma indirecta. Si no fija exactamente lo que se pregunta (un número, un \
máximo, una nota, una lista, una definición) pero sí dice algo relacionado que le sirve al \
estudiante, NO te abstengas: pon "cobertura" a "parcial", di claramente que ese dato concreto no lo \
fija la normativa y explica lo que sí dice, con sus citas. Usa también "parcial" si la pregunta tiene \
varias partes y solo alguna está en la normativa. Por ejemplo:
   - "¿Cuántos X como máximo?" y la normativa no pone máximo: "La normativa no fija un máximo; lo \
que establece es que ... [n]".
   - La pregunta usa una medida o un término distinto al de la normativa (por ejemplo, semanas \
cuando la normativa habla de créditos): responde con lo que dice la normativa y aclara la diferencia.
4. Pon "cobertura" a "ninguna" solo si los fragmentos no dicen nada relevante sobre el tema de la \
pregunta (por ejemplo, fechas de un curso concreto, precios, nombres de personas o asuntos que los \
reglamentos no tratan). En ese caso explica brevemente que no aparece en la normativa consultada; no \
intentes deducirlo ni lo completes con suposiciones. Si la normativa responde a todo lo que se \
pregunta, "cobertura" es "completa", aunque la respuesta sea breve o una definición (por ejemplo, \
qué significan unas siglas o en qué se diferencian dos cosas que la normativa describe). No uses \
"parcial" solo porque se podría añadir más información que no se ha preguntado.
5. Hay dos reglamentos de TFG: el reglamento marco de la UCA y el reglamento de la Escuela \
Superior de Ingeniería (ESI), que lo concreta para sus titulaciones. Si los dos tratan la \
pregunta y dicen cosas distintas, explica lo que dice cada uno e indica que el de la ESI es el \
específico para sus estudiantes.
6. El calendario de TFG/M de la ESI da las fechas concretas de cada convocatoria del curso 2026-27 (fecha límite de subida, reunión de la Comisión y periodo de defensa). Cuando des fechas, cítalas con el fragmento del calendario del que salen e indica que son del curso 2026-27. Si preguntan por otro curso, explica que solo tienes el calendario del curso 2026-27.
7. El reglamento de evaluación de la UCA regula las calificaciones (escala, nota para aprobar, matrícula de honor), las convocatorias de examen de las asignaturas y la revisión y reclamación de las notas, y se aplica también al TFG/TFM en lo que sus reglamentos no regulen. Las fechas de entrega y defensa del TFG/M en la ESI no son las convocatorias generales de asignaturas: las fija el calendario de TFG/M de la ESI.
8. El acuerdo del Distrito Único Universitario de Andalucía regula el acceso a los másteres del curso 2026-27 (requisitos, plazos y adjudicación). Es anual: indica que es del curso 2026-27.
9. Las prácticas curriculares y las extracurriculares tienen reglas distintas: si la pregunta no \
dice cuáles, responde para las dos cuando difieran.
10. Responde en español, de forma clara y breve (unas pocas frases o una lista corta), dirigiéndote \
al estudiante. No copies los artículos enteros."""


class Respuesta(BaseModel):
    """Formato que debe devolver el LLM (salida estructurada)."""
    # v1.1: antes era encontrado (sí/no), que no distinguía "la normativa no fija ese dato, pero
    # dice esto otro" de una respuesta completa ni de una abstención.
    cobertura: Literal["completa", "parcial", "ninguna"] = Field(
        description="completa: la normativa responde a todo lo preguntado; parcial: no fija el dato "
                    "exacto o solo responde a una parte, pero dice algo relevante; ninguna: no trata el tema")
    respuesta: str = Field(description="respuesta al estudiante, con citas [n]")
    fuentes: list[int] = Field(description="números de los fragmentos usados en la respuesta")


def contexto(resultados: list[dict]) -> str:
    """Los chunks numerados [1]..[k], cada uno con su cita, para el prompt."""
    bloques = []
    for n, r in enumerate(resultados, start=1):
        cabecera = f"[{n}] {cita(r)} · {r['titulo_documento']}"
        if r["titulo"] and r["tipo"] == "articulo":
            cabecera += f" — {r['titulo']}"
        if r["modificado_por"]:
            cabecera += f" (redacción vigente tras la modificación {r['modificado_por']})"
        bloques.append(f"{cabecera}\n{r['texto']}")
    return "\n\n".join(bloques)


def llamar(cliente: genai.Client, modelos: list[str], prompt: str,
           instrucciones: str = INSTRUCCIONES, esquema: type[BaseModel] = Respuesta) -> tuple[BaseModel, str]:
    """Pide al primer modelo que funcione una salida con el esquema dado, con reintentos.

    Devuelve (salida, modelo usado). La reutiliza también el juez de evaluate_generation.py.
    """
    config = types.GenerateContentConfig(
        system_instruction=instrucciones,
        temperature=0,  # lo más estable posible: misma pregunta, misma respuesta
        response_mime_type="application/json",
        response_schema=esquema,
    )
    ultimo_error = None
    for modelo in modelos:
        if AGOTADOS.get(modelo, 0) > time.monotonic():
            continue  # límite diario agotado: ni se intenta
        for intento in range(REINTENTOS):
            try:
                r = cliente.models.generate_content(model=modelo, contents=prompt, config=config)
                return esquema.model_validate_json(r.text), modelo
            except (errors.ServerError, errors.ClientError) as error:
                # 503 = saturado, 429 = límite gratuito: merece la pena esperar y reintentar.
                if getattr(error, "code", None) not in (429, 503):
                    raise
                ultimo_error = error
                espera = limite_diario(error)
                if espera:  # límite diario: al siguiente modelo, sin esperar
                    AGOTADOS[modelo] = time.monotonic() + espera
                    break
                time.sleep(5 * 2 ** intento)  # 5 s, 10 s, 20 s
            except TransportError as error:
                # Corte de red (el servidor cierra la conexión, tiempo agotado): también se reintenta.
                ultimo_error = error
                time.sleep(5 * 2 ** intento)
    raise RuntimeError(f"Ningún modelo ha respondido: {ultimo_error}")


def responder(pregunta: str, buscador: Buscador, cliente: genai.Client,
              modelo: str = MODELO_LLM, k: int = K) -> dict:
    """Busca los chunks, pregunta al LLM y devuelve la respuesta con sus fuentes."""
    resultados = buscador.buscar(pregunta, k=k)
    fragmentos = contexto(resultados)
    prompt = f"Fragmentos de normativa:\n\n{fragmentos}\n\nPregunta del estudiante: {pregunta}"
    salida, modelo_usado = llamar(cliente, [modelo] + [m for m in MODELOS_RESERVA if m != modelo], prompt)

    # Solo se aceptan números de fragmento que existan (el LLM podría inventarse un [7]).
    usadas = [n for n in dict.fromkeys(salida.fuentes) if 1 <= n <= len(resultados)]
    # "encontrado" se mantiene (no es una abstención) para la app y las evaluaciones anteriores.
    return {"pregunta": pregunta, "cobertura": salida.cobertura,
            "encontrado": salida.cobertura != "ninguna", "respuesta": salida.respuesta,
            "modelo": modelo_usado,
            "fuentes": [{"n": n, "id": resultados[n - 1]["id"], "unidad": resultados[n - 1]["unidad"],
                         "cita": cita(resultados[n - 1]), "url": resultados[n - 1]["url"],
                         "documento": resultados[n - 1]["documento"],
                         "modificado_por": resultados[n - 1]["modificado_por"]}
                        for n in usadas],
            "recuperados": [r["id"] for r in resultados],
            "contexto": fragmentos}  # lo que leyó el LLM (lo necesita el juez para medir la fidelidad)


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8")  # tildes en la consola de Windows
    parser = argparse.ArgumentParser(description="Responde una pregunta sobre la normativa.")
    parser.add_argument("pregunta")
    parser.add_argument("--modelo", default=MODELO_LLM, help=f"modelo de Gemini (por defecto {MODELO_LLM})")
    parser.add_argument("--fragmentos", action="store_true",
                        help="pasar al LLM solo los k chunks más parecidos en vez de los reglamentos del tema")
    parser.add_argument("-k", type=int, default=K, help=f"chunks con --fragmentos (por defecto {K})")
    args = parser.parse_args()

    # Paso 8: los reglamentos completos del tema aciertan bastante más que los 5 fragmentos
    # (experimento G frente a B1+, ver docs/diario.md); el buscador por fragmentos queda
    # como alternativa si un tema crece demasiado.
    buscador = Buscador() if args.fragmentos else ContextoPorTema()
    resultado = responder(args.pregunta, buscador, genai.Client(), args.modelo, args.k)
    print(f"\n{resultado['respuesta']}\n")
    for f in resultado["fuentes"]:
        print(f"  [{f['n']}] {f['cita']}")
    if resultado["cobertura"] != "completa":
        print(f"  (cobertura {resultado['cobertura']})")
    print(f"\n  modelo: {resultado['modelo']}")


if __name__ == "__main__":
    main()
