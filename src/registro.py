"""Paso 9, parte 2: registro anónimo de las preguntas que la app no sabe responder.

Cuando el LLM se abstiene, la pregunta se apunta (solo el texto y la fecha, nada que
identifique a quien pregunta) en un archivo JSON Lines de la carpeta registro/. Sirve para
saber qué dudas reales se quedan sin respuesta y qué normativa convendría añadir.

En el servidor (Azure Container Apps) el disco no es permanente: lo que se escribe se pierde
cuando la app se reinicia o se apaga por falta de uso. Por eso, si está definida la variable de entorno REGISTRO_DATASET
(por ejemplo "usuario/normativa-uca-registro"), un CommitScheduler de huggingface_hub sube la
carpeta a ese dataset privado cada MINUTOS minutos, en un hilo aparte (solo si hay preguntas
nuevas), y una última vez al cerrarse la app. Usa el token de la
variable HF_TOKEN (con permiso de escritura). Sin REGISTRO_DATASET, el registro se queda en
local (registro/, ignorada por git).

Para que nadie pueda llenarlo de basura: cada arranque de la app guarda como mucho
MAX_LINEAS preguntas y no repite una que ya haya guardado (comparando el texto normalizado:
sin mayúsculas, tildes ni signos).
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

log = logging.getLogger(__name__)


class Registro:
    def __init__(self, carpeta: Path = CARPETA):
        carpeta.mkdir(parents=True, exist_ok=True)
        # Un archivo por arranque de la app: dos arranques nunca escriben en el mismo archivo,
        # así que al subirlos al dataset no se pisan.
        self.archivo = carpeta / f"sin_respuesta_{uuid.uuid4().hex[:8]}.jsonl"
        self.vistas: set[str] = set()  # preguntas ya guardadas en este arranque (normalizadas)
        self.scheduler = None
        repo = os.getenv(VARIABLE_DATASET)
        if repo:
            try:
                from huggingface_hub import CommitScheduler
                self.scheduler = CommitScheduler(
                    repo_id=repo, repo_type="dataset", folder_path=carpeta,
                    path_in_repo="sin_respuesta", allow_patterns="*.jsonl",
                    every=MINUTOS, private=True)
            except Exception:  # token mal configurado, sin red...: la app sigue, el registro queda en local
                log.exception("No se ha podido conectar con el dataset %s; el registro queda en local", repo)
        # El scheduler lee la carpeta desde otro hilo: se escribe con su cerrojo para que no
        # suba una línea a medio escribir.
        self.cerrojo = self.scheduler.lock if self.scheduler else threading.Lock()

    @property
    def remoto(self) -> bool:
        return self.scheduler is not None

    def anotar(self, pregunta: str) -> bool:
        """Guarda la pregunta; False si no se guarda (repetida o tope alcanzado)."""
        clave = normalizar(pregunta)
        fila = {"fecha": datetime.now(timezone.utc).isoformat(timespec="seconds"), "pregunta": pregunta}
        with self.cerrojo:
            if clave in self.vistas or len(self.vistas) >= MAX_LINEAS:
                return False
            with self.archivo.open("a", encoding="utf-8") as f:
                f.write(json.dumps(fila, ensure_ascii=False) + "\n")
            self.vistas.add(clave)
        return True
