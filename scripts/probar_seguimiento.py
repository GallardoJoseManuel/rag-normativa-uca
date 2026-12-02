"""v2.1: prueba las preguntas de seguimiento (src/seguimiento.py).

1. Detección, sin llamar a Gemini: con una pregunta anterior cualquiera, ¿cuántas preguntas de
   los conjuntos de evaluación (que se entienden solas) se tomarían por seguimiento? Esas se
   reescribirían de más; no es grave si la reescritura las deja igual, pero conviene que sean
   pocas.
2. Reescritura y respuesta: para cada pareja de eval/seguimiento.json, la pregunta reescrita
   (con la esperada al lado, para revisarla a mano) y la respuesta que da el sistema con ella.

Uso (desde la raíz del proyecto; el paso 2 necesita GEMINI_API_KEY en .env):
    python scripts/probar_seguimiento.py              # los dos pasos
    python scripts/probar_seguimiento.py --solo-deteccion
"""
import argparse
import json
import sys
import time
from pathlib import Path

RAIZ = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RAIZ / "src"))

from protecciones import normalizar  # noqa: E402
from seguimiento import es_seguimiento  # noqa: E402

CONJUNTOS = ["eval/questions.json", "eval/dev_informal.json", "eval/test.json"]
PAREJAS = RAIZ / "eval" / "seguimiento.json"


def deteccion() -> None:
    preguntas = []
    for ruta in CONJUNTOS:
        if (RAIZ / ruta).exists():
            preguntas += [q["pregunta"] for q in json.loads((RAIZ / ruta).read_text(encoding="utf-8"))]
    detectadas = [p for p in preguntas if es_seguimiento(p, "¿Las prácticas en empresa se cobran?")]
    print(f"Detección: {len(detectadas)} de {len(preguntas)} preguntas autónomas se tomarían por seguimiento")
    for p in detectadas:
        print(f"  - {p}")
    parejas = json.loads(PAREJAS.read_text(encoding="utf-8"))
    for s in parejas:
        es = es_seguimiento(s["pregunta"], s["anterior"])
        debe = normalizar(s["esperada"]) != normalizar(s["pregunta"])
        print(f"  {s['id']}: {'seguimiento' if es else 'autónoma':11} (debería: {'seguimiento' if debe else 'autónoma'})"
              f"{'' if es == debe else '  <- FALLO'}")


def reescritura() -> None:
    from google import genai

    from generate import responder
    from retrieve import ContextoPorTema
    from seguimiento import reescribir
    buscador, cliente = ContextoPorTema(), genai.Client()
    for s in json.loads(PAREJAS.read_text(encoding="utf-8")):
        if not es_seguimiento(s["pregunta"], s["anterior"]):
            print(f"\n== {s['id']} no se reescribe: {s['pregunta']}")
            continue
        r = reescribir(s["pregunta"], s["anterior"], s["respuesta_anterior"], cliente)
        time.sleep(3)
        resp = responder(r, buscador, cliente)
        print(f"\n== {s['id']} {s['anterior']!r} -> {s['pregunta']!r}\n  reescrita: {r}\n  esperada:  {s['esperada']}"
              f"\n  respuesta ({resp['cobertura']}): {resp['respuesta'][:300]}")
        time.sleep(3)


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8")  # tildes en la consola de Windows
    parser = argparse.ArgumentParser(description="Prueba las preguntas de seguimiento.")
    parser.add_argument("--solo-deteccion", action="store_true", help="sin llamar a Gemini")
    args = parser.parse_args()
    deteccion()
    if not args.solo_deteccion:
        reescritura()


if __name__ == "__main__":
    main()
