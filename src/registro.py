"""Paso 9: registro anónimo de lo que pasa en la app (nada que identifique a quien la usa).

Dos cosas, cada una en su carpeta dentro de registro/ y en archivos JSON Lines (una línea JSON
por entrada):
- sin_respuesta/: las preguntas en las que el LLM se abstiene o solo responde en parte (texto,
  fecha y cobertura: "ninguna" o "parcial"). Sirven para saber qué dudas reales se quedan sin
  respuesta completa y qué normativa convendría añadir.
- valoraciones/: los 👍/👎 de los usuarios a cada respuesta, con la pregunta, la respuesta,
  los artículos citados y un comentario opcional. Sirven para encontrar respuestas malas.

En el servidor (Azure Container Apps) el disco no es permanente: lo que se escribe se pierde
cuando la app se reinicia o se apaga por falta de uso. Por eso, si está definida la variable
de entorno REGISTRO_DATASET (por ejemplo "usuario/normativa-uca-registro"), un CommitScheduler
de huggingface_hub sube la carpeta registro/ a ese dataset privado cada MINUTOS minutos, en un
hilo aparte (solo si hay cambios), y una última vez al cerrarse la app. Usa el token de la
variable HF_TOKEN (con permiso de escritura). Sin REGISTRO_DATASET, todo se queda en local
(registro/, ignorada por git).

Para que nadie pueda llenarlo de basura, cada arranque de la app guarda como mucho MAX_LINEAS
entradas de cada tipo, no repite una pregunta sin respuesta que ya haya guardado (comparando
el texto normalizado: sin mayúsculas, tildes ni signos) y corta los comentarios a
MAX_COMENTARIO caracteres.
"""
import json
import logging
import os
import threading
import uuid
from datetime import datetime, timezone
from pathlib import Path

from protecciones import normalizar

RAIZ = Path(__file__).resolve().parent.parent
CARPETA = RAIZ / "registro"
VARIABLE_DATASET = "REGISTRO_DATASET"
MINUTOS = 2  # la app se apaga a los pocos minutos sin uso (Azure con 0 réplicas mínimas)
MAX_LINEAS = 500
MAX_COMENTARIO = 500

log = logging.getLogger(__name__)


def ahora() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class Registro:
    def __init__(self, carpeta: Path = CARPETA):
        # Un archivo por arranque de la app y por tipo: dos arranques nunca escriben en el
        # mismo archivo, así que al subirlos al dataset no se pisan.
        sufijo = uuid.uuid4().hex[:8]
        self.archivos = {"sin_respuesta": carpeta / "sin_respuesta" / f"sin_respuesta_{sufijo}.jsonl",
                         "valoraciones": carpeta / "valoraciones" / f"valoraciones_{sufijo}.jsonl"}
        for archivo in self.archivos.values():
            archivo.parent.mkdir(parents=True, exist_ok=True)
        self.lineas = {tipo: 0 for tipo in self.archivos}
        self.vistas: set[str] = set()  # preguntas sin respuesta ya guardadas (normalizadas)
        self.scheduler = None
        repo = os.getenv(VARIABLE_DATASET)
        if repo:
            try:
                from huggingface_hub import CommitScheduler
                # Se sube la carpeta entera: registro/sin_respuesta/x.jsonl va a sin_respuesta/x.jsonl.
                self.scheduler = CommitScheduler(
                    repo_id=repo, repo_type="dataset", folder_path=carpeta,
                    allow_patterns="*.jsonl", every=MINUTOS, private=True)
            except Exception:  # token mal configurado, sin red...: la app sigue, el registro queda en local
                log.exception("No se ha podido conectar con el dataset %s; el registro queda en local", repo)
        # El scheduler lee la carpeta desde otro hilo: se escribe con su cerrojo para que no
        # suba una línea a medio escribir.
        self.cerrojo = self.scheduler.lock if self.scheduler else threading.Lock()

    @property
    def remoto(self) -> bool:
        return self.scheduler is not None

    def _escribir(self, tipo: str, fila: dict) -> bool:
        """Añade una línea al archivo del tipo; False si ya se ha llegado al tope. Con el cerrojo cogido."""
        if self.lineas[tipo] >= MAX_LINEAS:
            return False
        with self.archivos[tipo].open("a", encoding="utf-8") as f:
            f.write(json.dumps(fila, ensure_ascii=False) + "\n")
        self.lineas[tipo] += 1
        return True

    def anotar(self, pregunta: str, cobertura: str = "ninguna") -> bool:
        """Guarda una pregunta sin respuesta completa ("ninguna" o "parcial"); False si no se
        guarda (repetida o tope alcanzado)."""
        clave = normalizar(pregunta)
        with self.cerrojo:
            if clave in self.vistas:
                return False
            guardada = self._escribir("sin_respuesta", {"fecha": ahora(), "pregunta": pregunta,
                                                        "cobertura": cobertura})
            if guardada:
                self.vistas.add(clave)
        return guardada

    def valorar(self, pregunta: str, respuesta: str, citas: list[str], encontrado: bool,
                util: bool, comentario: str = "") -> bool:
        """Guarda un 👍 (util=True) o 👎 a una respuesta; False si se ha llegado al tope."""
        fila = {"fecha": ahora(), "valoracion": "bien" if util else "mal",
                "comentario": comentario.strip()[:MAX_COMENTARIO],
                "pregunta": pregunta, "respuesta": respuesta, "citas": citas, "encontrado": encontrado}
        with self.cerrojo:
            return self._escribir("valoraciones", fila)
