"""Paso 9, parte 3: reúne en space/ lo que lleva la imagen Docker de la app.

space/ es el contexto de construcción de la imagen (docker build ... space): solo lo que la
app necesita para funcionar, es decir, el código de la app, el índice de Chroma, chunks.json
(el orden de los artículos) y sources.csv (las URLs). Los PDFs, el texto extraído y los
conjuntos de evaluación no entran.

Además copia las plantillas de deploy/ (Dockerfile y configuración de Streamlit) y genera el
requirements.txt de la imagen a partir del del proyecto, quitando lo que la app no usa
(pymupdf, que solo sirve para extraer los PDFs).

El nombre de la carpeta es de cuando el plan era publicar en Hugging Face Spaces; la imagen
se publica en GitHub Container Registry y la ejecuta Azure Container Apps (ver docs/diario.md).

space/ se borra y se vuelve a crear entera cada vez (está ignorada por git): ejecútalo
después de cualquier cambio en la app o en el índice, y antes de construir la imagen.

Uso (desde la raíz del proyecto, después de index.py):
    python scripts/preparar_space.py
"""
import shutil
import sys
from pathlib import Path

RAIZ = Path(__file__).resolve().parent.parent
DESTINO = RAIZ / "space"
DEPLOY = RAIZ / "deploy"

ARCHIVOS = [
    "app.py",
    "src/generate.py", "src/retrieve.py", "src/index.py", "src/registro.py", "src/protecciones.py",
    "src/seguimiento.py",
    "data/sources.csv", "data/processed/chunks.json",
]
CARPETAS = ["data/index"]
PLANTILLAS = {"Dockerfile": "Dockerfile", "config.toml": ".streamlit/config.toml"}
SIN_USO_EN_LA_APP = {"pymupdf"}


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8")  # tildes en la consola de Windows
    faltan = [r for r in ARCHIVOS + CARPETAS if not (RAIZ / r).exists()]
    if faltan:
        sys.exit("✗ Faltan (¿has ejecutado el pipeline hasta index.py?): " + ", ".join(faltan))

    if DESTINO.exists():
        shutil.rmtree(DESTINO)
    for ruta in ARCHIVOS:
        (DESTINO / ruta).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(RAIZ / ruta, DESTINO / ruta)
    for ruta in CARPETAS:
        shutil.copytree(RAIZ / ruta, DESTINO / ruta)
    for origen, destino in PLANTILLAS.items():
        (DESTINO / destino).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(DEPLOY / origen, DESTINO / destino)

    lineas = (RAIZ / "requirements.txt").read_text(encoding="utf-8").splitlines()
    requisitos = [l for l in lineas if l.strip() and l.split("==")[0].strip().lower() not in SIN_USO_EN_LA_APP]
    (DESTINO / "requirements.txt").write_text("\n".join(requisitos) + "\n", encoding="utf-8")

    archivos = [p for p in DESTINO.rglob("*") if p.is_file()]
    megas = sum(p.stat().st_size for p in archivos) / 1e6
    print(f"✓ {len(archivos)} archivos ({megas:.1f} MB) -> {DESTINO.relative_to(RAIZ)}/")
    print("  requirements: " + ", ".join(r.split("==")[0] for r in requisitos))


if __name__ == "__main__":
    main()
