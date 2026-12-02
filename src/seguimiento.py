"""v2.1: preguntas de seguimiento ("¿y si no fueran de empresa?", "¿cuáles son esos plazos?").

Cada pregunta se sigue respondiendo por separado (es lo que se ha evaluado), pero si parece de
seguimiento se reescribe antes como una pregunta completa, usando la pregunta y la respuesta
anteriores, y es esa la que pasa por la búsqueda y el LLM. Así el resto del sistema no cambia.

1. es_seguimiento(): reglas sencillas, sin llamar a nadie. Solo hay seguimiento si hay una
   pregunta anterior en la conversación, y la nueva empieza por "y"/"e", usa palabras que
   apuntan a algo dicho antes ("eso", "esos plazos", "allí"…) o es muy corta.
2. reescribir(): una llamada pequeña a Gemini que devuelve la pregunta completa. Si la pregunta
   ya se entiende sola, la devuelve igual. Si falla, la app usa la pregunta original.

Uso (desde la raíz del proyecto, para probarlo a mano; necesita GEMINI_API_KEY en .env):
    python src/seguimiento.py "¿Las prácticas se cobran?" "¿y si no fueran de empresa?"
"""
import argparse
import re
import sys

from google import genai
from pydantic import BaseModel, Field

from generate import MODELO_LLM, MODELOS_RESERVA, llamar
from protecciones import normalizar

# Palabras que apuntan a algo dicho antes (comparadas con el texto normalizado: sin tildes).
DEICTICOS = re.compile(
    r"\b(?:eso|esos|esas|esa|ese|esto|estos|estas|aquello|aquellos|alli|ahi|alla|"
    r"lo mismo|en ese caso|en esos casos|lo anterior|dicho|dichos|dichas)\b")
MAX_PALABRAS_CORTA = 3     # "¿y el TFM?", "¿cuántas?", "¿y en julio?"
MAX_RESPUESTA = 800        # caracteres de la respuesta anterior que se le pasan al LLM
MAX_REESCRITA = 300        # igual que el límite de la caja de texto de la app

INSTRUCCIONES = """Reescribes preguntas de una conversación sobre normativa universitaria (TFG/TFM, \
prácticas externas, evaluación, acceso a máster) para que se entiendan sin la conversación.

Recibes la pregunta anterior del estudiante, la respuesta que se le dio y su pregunta nueva.
- Si la pregunta nueva depende de la anterior (empieza por "y", usa "eso", "esos plazos", \
"allí"…, o le falta el tema), reescríbela como una pregunta completa en español, con el tema \
y los datos de la conversación que necesite. No añadas nada que el estudiante no haya preguntado.
- Si ya se entiende sola, devuélvela igual.
- No la respondas: devuelve solo la pregunta."""


class Reescrita(BaseModel):
    pregunta: str = Field(description="la pregunta nueva, completa y comprensible por sí sola")


def es_seguimiento(pregunta: str, anterior: str | None) -> bool:
    """True si conviene reescribir la pregunta con la anterior. Sin pregunta anterior, nunca."""
    if not anterior:
        return False
    t = normalizar(pregunta)
    return bool(re.match(r"^(?:y|e)\b", t) or DEICTICOS.search(t) or len(t.split()) <= MAX_PALABRAS_CORTA)


def reescribir(pregunta: str, anterior: str, respuesta_anterior: str, cliente: genai.Client) -> str:
    """La pregunta como pregunta completa. Lanza la excepción de llamar() si Gemini falla."""
    prompt = (f"Pregunta anterior: {anterior}\n\n"
              f"Respuesta anterior: {respuesta_anterior[:MAX_RESPUESTA]}\n\n"
              f"Pregunta nueva: {pregunta}")
    salida, _ = llamar(cliente, [MODELO_LLM] + MODELOS_RESERVA, prompt, INSTRUCCIONES, Reescrita)
    reescrita = " ".join(salida.pregunta.split())[:MAX_REESCRITA]
    return reescrita or pregunta


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8")  # tildes en la consola de Windows
    parser = argparse.ArgumentParser(description="Reescribe una pregunta de seguimiento.")
    parser.add_argument("anterior")
    parser.add_argument("pregunta")
    parser.add_argument("--respuesta", default="", help="respuesta que se dio a la pregunta anterior")
    args = parser.parse_args()
    if not es_seguimiento(args.pregunta, args.anterior):
        print("No parece de seguimiento: se usaría tal cual.")
        return
    print(reescribir(args.pregunta, args.anterior, args.respuesta, genai.Client()))


if __name__ == "__main__":
    main()
