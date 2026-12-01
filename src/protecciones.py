"""Paso 9: protecciones de la app frente al ruido y al abuso.

- es_charla(): detecta saludos, agradecimientos, mensajes sin letras ("gracias", "hola",
  "ok", "???") y preguntas sobre la propia herramienta ("¿quién te ha hecho?", "¿qué modelo
  eres?"). La app les da una respuesta fija sin llamar a Gemini (no gasta cuota) y sin
  guardarlos en el registro de preguntas sin respuesta.
- Limitador: como mucho N preguntas por minuto entre TODOS los usuarios. Un límite por
  usuario no serviría (basta con recargar la página para tener una sesión nueva); lo que hay
  que proteger es la cuota gratuita de Gemini, que es una sola para toda la app.

La longitud máxima de la pregunta la limita la propia caja de texto (st.chat_input con
max_chars), en app.py.
"""
import re
import threading
import time
import unicodedata
from collections import deque

AGRADECIMIENTOS = {"gracias", "muchas gracias", "mil gracias", "muchisimas gracias", "gracias de nuevo",
                   "genial gracias", "vale gracias", "ok gracias", "perfecto gracias", "te lo agradezco"}
SALUDOS = {"hola", "buenas", "buenos dias", "buenas tardes", "buenas noches", "hey", "holi", "hola buenas",
           "adios", "hasta luego", "chao", "ok", "okay", "vale", "perfecto", "genial", "de acuerdo",
           "entendido", "si", "no", "test", "prueba", "que tal", "q tal", "que pasa", "como estas",
           "que dices", "que dise", "q dise", "que dices bro", "que dise bro", "q dise bro"}
# Preguntas sobre la herramienta, con expresiones que no aparecen en una duda sobre la normativa
# (así una duda real no se queda sin responder por una coincidencia). Dos grupos:
# - SOBRE_MI_SIEMPRE: inequívocas, cuentan en mensajes de cualquier longitud ("como funcionas,
#   explicame tu arquitectura... tienes un RAG?").
# - SOBRE_MI_CORTAS: más genéricas, solo en mensajes de hasta MAX_PALABRAS_SOBRE_MI palabras.
SOBRE_MI_SIEMPRE = re.compile(
    r"\b(?:quien te (?:ha )?(?:hecho|creado|programado|desarrollado|entrenado)"
    r"|que (?:modelo|llm|ia|inteligencia artificial) (?:eres|usas|utilizas)"
    r"|en que (?:modelo|llm|ia) te basas|como funcionas|tu arquitectura|tienes (?:un )?rag"
    r"|tus instrucciones|tu prompt"
    r"|eres (?:chatgpt|gpt|gemini|claude|una ia|una inteligencia artificial|un bot|un robot|una persona|humano))\b")
SOBRE_MI_CORTAS = re.compile(
    r"\b(?:quien (?:eres|esta detras)|que eres|como te llamas|que sabes hacer|para que sirves)\b")
# no "que puedes hacer": "¿qué puedes hacer si suspendes?" es una duda real
MAX_PALABRAS_SOBRE_MI = 10


def normalizar(texto: str) -> str:
    """Minúsculas, sin tildes ni signos y con los espacios simplificados."""
    sin_tildes = unicodedata.normalize("NFKD", texto.lower()).encode("ascii", "ignore").decode()
    return " ".join(re.sub(r"[^a-z0-9 ]", " ", sin_tildes).split())  # la ñ ya es n aquí


def es_charla(texto: str) -> str | None:
    """'gracias', 'saludo' o 'sobre_mi' si el mensaje no es una pregunta sobre la normativa;
    None si lo es."""
    t = normalizar(texto)
    if t in AGRADECIMIENTOS:
        return "gracias"
    if not re.search(r"[a-z]", t) or t in SALUDOS:
        return "saludo"
    if SOBRE_MI_SIEMPRE.search(t) or (len(t.split()) <= MAX_PALABRAS_SOBRE_MI and SOBRE_MI_CORTAS.search(t)):
        return "sobre_mi"
    return None


class Limitador:
    """Ventana deslizante: como mucho `maximo` usos en los últimos `ventana` segundos."""

    def __init__(self, maximo: int, ventana: float = 60):
        self.maximo, self.ventana = maximo, ventana
        self.usos = deque()
        self.cerrojo = threading.Lock()  # Streamlit atiende a cada usuario en un hilo distinto

    def permitir(self) -> float:
        """0 si se permite (y cuenta el uso); si no, los segundos que faltan para que se permita."""
        ahora = time.monotonic()
        with self.cerrojo:
            while self.usos and ahora - self.usos[0] >= self.ventana:
                self.usos.popleft()
            if len(self.usos) >= self.maximo:
                return self.ventana - (ahora - self.usos[0])
            self.usos.append(ahora)
            return 0
