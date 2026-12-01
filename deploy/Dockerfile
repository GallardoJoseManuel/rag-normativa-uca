# Imagen de la app (la ejecuta Azure Container Apps). scripts/preparar_space.py la copia a la
# carpeta space/ junto con el código y los datos que necesita la app, y se construye con
#   docker build -t ghcr.io/gallardojosemanuel/normativa-uca:N space
FROM python:3.12-slim

# La app no se ejecuta como administrador sino con un usuario normal (id 1000; era un requisito
# de Hugging Face Spaces, el primer destino previsto, y es una buena práctica de seguridad): todo
# lo que tenga que escribir (registro/, el índice de Chroma, la caché de modelos) debe ser suyo.
RUN useradd -m -u 1000 user
USER user
ENV HOME=/home/user \
    PATH=/home/user/.local/bin:$PATH \
    HF_HOME=/home/user/.cache/huggingface \
    PYTHONUNBUFFERED=1
WORKDIR /home/user/app

# PyTorch solo para CPU: el servidor no tiene GPU y la versión normal trae varios GB de
# librerías de CUDA que no se usarían.
RUN pip install --no-cache-dir --user torch==2.15.0 --index-url https://download.pytorch.org/whl/cpu
COPY --chown=user requirements.txt .
RUN pip install --no-cache-dir --user -r requirements.txt

# bge-m3 se descarga al construir la imagen, no al arrancar: cuando la app despierta, el
# modelo ya está dentro. Se carga igual que en la app (cargar_modelo, con la versión fijada en
# index.py) para que se descargue exactamente lo mismo que luego se usa. Va antes de copiar el
# resto del código para que Docker reutilice esta capa (2,2 GB) si solo cambia la app.
COPY --chown=user src/index.py src/index.py
RUN cd src && python -c "from index import MODELO, cargar_modelo; cargar_modelo(MODELO)"

COPY --chown=user . .

EXPOSE 8501
CMD ["streamlit", "run", "app.py", "--server.port=8501", "--server.address=0.0.0.0", \
     "--server.headless=true", "--browser.gatherUsageStats=false"]
