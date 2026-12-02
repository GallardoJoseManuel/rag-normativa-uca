"""Paso 9: app web (Streamlit) para preguntar dudas sobre la normativa.

Es solo la interfaz: cada pregunta pasa por responder() de src/generate.py, con el contexto
por tema (la configuración elegida en el paso 8), igual que en la evaluación.

Cada pregunta es independiente: el historial se muestra en pantalla, pero no se le pasa al
LLM (es lo que se ha evaluado; una pregunta de seguimiento como "¿y si son extracurriculares?"
necesitaría reescribirse antes de buscar).

Streamlit vuelve a ejecutar este script entero cada vez que el usuario hace algo. Por eso
lo lento (cargar bge-m3 y la colección de Chroma) va en una función con @st.cache_resource,
que se ejecuta una sola vez, y el historial va en st.session_state.

Cuando el LLM se abstiene o solo responde en parte, la pregunta se guarda de forma anónima con
src/registro.py (en local o, en el servidor, en un dataset privado de Hugging Face) y la app lo
avisa.

Uso (desde la raíz del proyecto, después de index.py; necesita GEMINI_API_KEY en .env):
    streamlit run app.py
"""
import csv
import logging
import re
import sys
from pathlib import Path

import streamlit as st

RAIZ = Path(__file__).resolve().parent
sys.path.insert(0, str(RAIZ / "src"))  # para importar los módulos del pipeline

from google import genai  # noqa: E402

from generate import responder  # noqa: E402  (carga también el .env)
from protecciones import Limitador, es_charla, normalizar  # noqa: E402
from registro import MAX_COMENTARIO, Registro  # noqa: E402
from retrieve import ContextoPorTema  # noqa: E402
from seguimiento import es_seguimiento, reescribir  # noqa: E402

log = logging.getLogger("app")

# Nombres cortos para las citas (los títulos de sources.csv son muy largos).
NOMBRES = {
    "tfg_uca_2012": "Reglamento marco de TFG/TFM de la UCA",
    "tfgm_esi": "Reglamento de TFG/TFM de la ESI",
    "calendario_esi_26_27": "Calendario de TFG/TFM de la ESI (curso 2026-27)",
    "practicas_uca_2012": "Reglamento de prácticas externas de la UCA",
    "evaluacion_uca_2024": "Reglamento de evaluación de los alumnos de la UCA",
    "acceso_master_dua_26_27": "Acuerdo de admisión en másteres de Andalucía (curso 2026-27)",
    "reconocimiento_creditos_uca": "Reglamento de reconocimiento y transferencia de créditos de la UCA",
    "cotizacion_practicas_lgss": "Ley General de la Seguridad Social (cotización de las prácticas)",
}
MAX_CARACTERES = 300       # longitud máxima de una pregunta
PREGUNTAS_POR_MINUTO = 10  # entre todos los usuarios: protege la cuota gratuita de Gemini
CHARLA = {
    # Respuestas fijas, siempre con el mismo tono aunque el mensaje sea informal ("q dise bro").
    "gracias": "¡De nada! Si tienes otra duda sobre el TFG, el TFM o las prácticas, pregúntame.",
    "saludo": "¡Hola! Respondo dudas sobre la normativa de TFG/TFM y de prácticas externas de la UCA. "
              "Escribe tu pregunta completa, por ejemplo: «¿Cuántas horas al día puedo hacer de prácticas?»",
    "sobre_mi": "Soy un asistente que responde dudas sobre la normativa de TFG/TFM y de prácticas externas "
                "de la UCA. Es un proyecto personal, no una herramienta oficial de la universidad: busca en "
                "los reglamentos oficiales los artículos que tratan tu duda y un modelo de lenguaje (Gemini, de "
                "Google) redacta la respuesta a partir de ellos, citando cada artículo. En el menú lateral tienes "
                "qué normativa consulta y qué no cubre.",
}
# Aviso debajo de la respuesta según cuánto de la pregunta cubre la normativa (v1.1).
NOTAS = {
    "parcial": "Parte de lo que preguntas no lo fija la normativa que consulta esta herramienta: "
               "la respuesta explica lo que sí dice. Para el resto, pregunta en la secretaría del centro.",
    "ninguna": "No está en la normativa que consulta esta herramienta. "
               "Mira el apartado «Qué no cubre» o pregunta en la secretaría del centro.",
}
CITAS = re.compile(r"(?:,?\s*\[\d+(?:\s*[,\-–]\s*\d+)*\])+")  # [3], [3], [45], [36, 44, 46] o [1-121]
# Enlaces que escriba el LLM (alguien podría pedirle que añada uno a una web falsa): se dejan en
# texto plano. Los únicos enlaces de la app son los de las fuentes, que salen de sources.csv.
ENLACE_MARKDOWN = re.compile(r"!?\[([^\]]*)\]\([^)]*\)")  # [texto](url) e imágenes ![texto](url)
URL_SUELTA = re.compile(r"<?(?:https?://|ftp://|www\.)[^\s<>]+>?|\S+@\S+\.[a-z]{2,}", re.IGNORECASE)
EJEMPLOS = [
    "¿Las prácticas en empresa se cobran?",
    "¿Quién forma el tribunal del TFG en la ESI?",
    "¿Puedo hacer el TFG con un tutor de una empresa?",
]

ALCANCE = """**Qué normativa consulta**
- Reglamento marco de TFG y TFM de la UCA (2012, con la modificación de 2014)
- Reglamento de TFG/TFM de la Escuela Superior de Ingeniería (ESI)
- Calendario de TFG/TFM de la ESI del curso 2026-27 (fechas de entrega y de defensa)
- Reglamento de prácticas externas de la UCA (2012, con la modificación de 2015)
- Reglamento de evaluación de los alumnos de la UCA (2024): notas, convocatorias y reclamaciones
- Acuerdo de admisión en los másteres de las universidades públicas andaluzas (curso 2026-27)
- Reglamento de reconocimiento y transferencia de créditos de la UCA (convalidaciones)
- Cotización de las prácticas a la Seguridad Social (Ley General de la Seguridad Social, BOE)

**Qué no cubre (todavía):** el calendario de otros cursos o centros, la rúbrica de evaluación, las normas \
propias de otros centros o másteres, las prácticas específicas de la ESI ni la matrícula (precios y \
plazos).

**Consejos**
- Puedes seguir con la pregunta anterior ("¿y en marzo?"): solo se tiene en cuenta la \
última, y verás cómo se ha entendido. Si cambias de tema, haz la pregunta completa.
- Las respuestas son orientativas. Comprueba siempre el artículo citado y, ante la duda, \
consulta con tu tutor o con la secretaría del centro.

**Privacidad:** si la herramienta no encuentra la respuesta completa, la pregunta se guarda de forma \
anónima (solo el texto, la fecha y si se respondió en parte o no) para saber qué normativa \
falta añadir. Si valoras una \
respuesta con 👍 o 👎, se guardan también de forma anónima la pregunta, la respuesta y tu \
comentario, para mejorar la herramienta. No escribas datos personales."""


@st.cache_data
def fuentes_csv() -> dict[str, dict]:
    """Filas de data/sources.csv por id: la URL de cada reglamento y el año y la URL de sus
    modificaciones."""
    with open(RAIZ / "data" / "sources.csv", encoding="utf-8", newline="") as f:
        return {r["id"]: r for r in csv.DictReader(f)}


@st.cache_resource(show_spinner="Cargando el buscador (solo la primera vez)...")
def cargar() -> tuple[ContextoPorTema, genai.Client]:
    return ContextoPorTema(), genai.Client()


@st.cache_resource
def registro() -> Registro:
    """Uno para toda la app: todas las sesiones escriben en el mismo archivo."""
    return Registro()


@st.cache_resource
def limitador() -> Limitador:
    """Uno para toda la app: cuenta las preguntas de todos los usuarios juntos."""
    return Limitador(PREGUNTAS_POR_MINUTO)


def mostrar_fuentes(fuentes: list[dict]) -> None:
    """Artículos citados, a la vista (sin desplegable), con enlace al PDF oficial.

    Cada uno lleva una etiqueta con el artículo, en el color principal del tema; el número
    entre corchetes es el que aparece en el texto de la respuesta.
    """
    if not fuentes:
        return
    docs = fuentes_csv()
    lineas = []
    for f in fuentes:
        articulo = f["cita"].split(" · ")[0]
        # La URL se lee de sources.csv y no de la copia guardada en el chunk: si la UCA mueve
        # un PDF, basta con corregir el CSV, sin volver a trocear ni indexar.
        url = docs[f["documento"]]["url"] if f["documento"] in docs else f["url"]
        linea = (f":primary-badge[{articulo}] [{NOMBRES.get(f['documento'], f['documento'])}]({url})"
                 f" · citado como \\[{f['n']}\\]")
        if f["modificado_por"]:
            mod = docs[f["modificado_por"]]
            linea += (f" · redacción modificada en {mod['fecha_publicacion'][:4]} "
                      f"([ver modificación]({mod['url']}))")
        lineas.append(linea)
    st.markdown("**Fuentes**  \n" + "  \n".join(lineas))


def sin_enlaces(texto: str) -> str:
    """Quita los enlaces del texto del LLM: [texto](url) se queda en "texto", y las direcciones
    sueltas (que Streamlit convertiría en enlaces) desaparecen. Las citas [n] no se tocan."""
    texto = ENLACE_MARKDOWN.sub(r"\1", texto)
    return re.sub(r"[ \t]{2,}", " ", URL_SUELTA.sub("", texto)).strip()


def guardar_valoracion(mensaje: dict, util: bool, comentario: str = "") -> None:
    try:
        registro().valorar(mensaje["pregunta"], mensaje["texto"],
                           [f["cita"] for f in mensaje.get("fuentes", [])],
                           mensaje["encontrado"], util, comentario)
    except Exception:  # como el registro: un fallo aquí nunca debe romper la app
        log.exception("No se ha podido guardar la valoración")
    mensaje["valorada"] = True  # una sola valoración por respuesta
    st.rerun()  # para que desaparezcan los botones y salga el agradecimiento


def pedir_valoracion(mensaje: dict, i: int) -> None:
    """👍/👎 debajo de cada respuesta del LLM; con 👎, un comentario opcional.

    i (la posición del mensaje en el historial) da a los botones una clave única: Streamlit
    reejecuta el script con cada clic y la necesita para saber qué botón se pulsó.
    """
    if mensaje.get("valorada"):
        st.caption("Gracias por tu valoración.")
        return
    voto = st.feedback("thumbs", key=f"voto_{i}")  # None, 1 (👍) o 0 (👎)
    if voto == 1:
        guardar_valoracion(mensaje, util=True)
    elif voto == 0:
        with st.form(f"comentario_{i}", border=False):
            comentario = st.text_area("¿Qué ha fallado? (opcional)", max_chars=MAX_COMENTARIO)
            if st.form_submit_button("Enviar"):
                guardar_valoracion(mensaje, util=False, comentario=comentario)


def mostrar(mensaje: dict, i: int) -> None:
    with st.chat_message(mensaje["rol"]):
        if mensaje.get("error"):
            st.warning(mensaje["texto"])
            return
        if mensaje["rol"] == "user":
            # La pregunta se muestra tal cual, sin interpretar markdown: si alguien escribe un
            # enlace, no sale como enlace que se pueda pulsar (ni en una captura de pantalla).
            st.text(mensaje["texto"])
            return
        if mensaje.get("entendida"):  # pregunta de seguimiento: cómo se ha interpretado
            st.caption(f"Entendido como: «{mensaje['entendida']}»")
        st.markdown(mensaje["texto"])
        if mensaje["rol"] == "assistant":
            mostrar_fuentes(mensaje.get("fuentes", []))
            nota = NOTAS.get(mensaje.get("cobertura"))
            if nota:
                if mensaje.get("registrada"):
                    nota += " Tu pregunta se ha guardado de forma anónima para saber qué falta añadir."
                st.caption(nota)
            if "pregunta" in mensaje:  # solo las respuestas del LLM (no saludos ni errores)
                pedir_valoracion(mensaje, i)


def ultima_respuesta(historial: list[dict]) -> dict | None:
    """La última respuesta del LLM de la conversación (no saludos ni errores), o None."""
    return next((m for m in reversed(historial) if "pregunta" in m), None)


def contestar(pregunta: str, anterior: dict | None = None) -> dict:
    """Respuesta para el historial; los fallos se convierten en un mensaje para el usuario.

    anterior es la última respuesta del LLM: si la pregunta parece de seguimiento ("¿y si no
    fueran de empresa?"), se reescribe con ella como pregunta completa antes de responder.
    """
    tipo = es_charla(pregunta)
    if tipo:  # saludo, agradecimiento o pregunta sobre la herramienta: respuesta fija, sin gastar cuota ni registrar nada
        return {"rol": "assistant", "texto": CHARLA[tipo]}
    espera = limitador().permitir()
    if espera:
        return {"rol": "assistant", "error": True,
                "texto": f"Hay muchas preguntas a la vez. Prueba de nuevo en {espera:.0f} segundos."}
    buscador, cliente = cargar()
    entendida = None
    if anterior and es_seguimiento(pregunta, anterior["pregunta"]):
        try:
            reescrita = sin_enlaces(reescribir(pregunta, anterior["pregunta"], anterior["texto"], cliente))
            if normalizar(reescrita) != normalizar(pregunta):
                entendida = reescrita
        except Exception:  # si falla, se responde la pregunta tal cual: no merece un error
            log.exception("No se ha podido reescribir la pregunta de seguimiento")
    consulta = entendida or pregunta
    try:
        r = responder(consulta, buscador, cliente)
    except RuntimeError:  # llamar() agotó los reintentos: límite gratuito, saturación o red
        log.exception("Gemini no ha respondido tras los reintentos")
        return {"rol": "assistant", "error": True,
                "texto": "Ahora mismo el servicio está saturado o se ha alcanzado el límite de uso "
                         "gratuito. Prueba de nuevo en un minuto."}
    except Exception:
        # El usuario ve un mensaje genérico; el detalle queda en el registro del servidor
        # (la consola del contenedor), para poder diagnosticarlo.
        log.exception("Error al generar la respuesta")
        return {"rol": "assistant", "error": True,
                "texto": "Ha habido un error inesperado al generar la respuesta. Prueba de nuevo."}
    r["respuesta"] = sin_enlaces(r["respuesta"])
    registrada = False
    if r["cobertura"] != "completa":
        # Las parciales también se guardan: "¿nota mínima para aprobar?" tiene respuesta a medias
        # en estos reglamentos, pero señala normativa que falta (la de evaluación).
        try:
            registrada = registro().anotar(consulta, r["cobertura"])  # la completa, si se reescribió
        except Exception:  # el registro nunca debe impedir que el usuario vea la respuesta
            pass
    if r["cobertura"] == "ninguna":
        # Una abstención no cita nada. A veces el LLM añade "[1, 2, ..., 54]" (el fallo
        # degenerado que se vio en q060 del experimento E): se quita, con sus fuentes.
        r["respuesta"], r["fuentes"] = CITAS.sub("", r["respuesta"]), []
    return {"rol": "assistant", "pregunta": consulta, "entendida": entendida, "texto": r["respuesta"],
            "fuentes": r["fuentes"], "encontrado": r["encontrado"], "cobertura": r["cobertura"],
            "registrada": registrada}


def main() -> None:
    st.set_page_config(page_title="Normativa UCA · TFG/TFM y prácticas", page_icon="📘")
    st.title("Dudas de TFG/TFM y prácticas", anchor=False, icon=":material/menu_book:")
    st.markdown("Responde con la normativa de la UCA y de la Escuela Superior de Ingeniería, "
                "citando el artículo de cada dato.")
    st.markdown(":primary-badge[:material/format_quote: Cita el artículo] "
                ":primary-badge[:material/help: Dice cuando no lo sabe] "
                ":primary-badge[:material/gavel: 8 documentos]")
    st.caption("Proyecto personal, no es una herramienta oficial de la UCA. Las respuestas son "
               "orientativas: comprueba el artículo citado. En el menú lateral tienes qué "
               "normativa consulta y qué no cubre.")
    with st.sidebar:
        st.markdown(ALCANCE)

    try:
        cargar()
    except Exception:
        log.exception("No se ha podido iniciar el asistente")
        st.error("No se ha podido iniciar el asistente. Si eres el administrador, comprueba "
                 "que GEMINI_API_KEY está configurada y que existe el índice (src/index.py).")
        st.stop()

    if "historial" not in st.session_state:
        st.session_state.historial = []
    historial = st.session_state.historial

    ejemplo = None
    if not historial:
        st.markdown("**Prueba con una pregunta de ejemplo:**")
        # En fila en pantallas anchas; en el móvil, Streamlit apila las columnas.
        for columna, texto in zip(st.columns(len(EJEMPLOS)), EJEMPLOS):
            if columna.button(texto, width="stretch", wrap=True):  # wrap: el texto entero, en varias líneas
                ejemplo = texto

    for i, mensaje in enumerate(historial):
        mostrar(mensaje, i)

    pregunta = st.chat_input("Escribe tu duda",  # corto: en el móvil el texto largo se cortaba
                             max_chars=MAX_CARACTERES) or ejemplo
    if pregunta:
        anterior = ultima_respuesta(historial)  # antes de añadir la pregunta nueva
        historial.append({"rol": "user", "texto": pregunta})
        mostrar(historial[-1], len(historial) - 1)
        with st.spinner("Consultando la normativa..."):
            historial.append(contestar(pregunta, anterior))
        mostrar(historial[-1], len(historial) - 1)


main()
