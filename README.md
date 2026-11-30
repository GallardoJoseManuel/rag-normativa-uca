# rag-normativa-uca

Asistente que responde preguntas sobre la normativa de Trabajos Fin de Grado/Máster y de
prácticas externas de la Universidad de Cádiz, citando el documento y el artículo de donde
saca cada respuesta. Si la información no está en los documentos, lo dice en lugar de
inventarla.

**Pruébalo:** https://normativa-uca.thankfulstone-3bf10c7a.francecentral.azurecontainerapps.io
(si nadie la ha usado en un rato, la primera carga tarda un par de minutos en arrancar).

> **Estado:** en desarrollo. El proceso completo, con las decisiones y los problemas
> encontrados, está documentado en el [diario de desarrollo](docs/diario.md).

## Cómo funciona

El proyecto es un sistema RAG (*Retrieval-Augmented Generation*): en lugar de pedirle a un
LLM que responda de memoria, primero se buscan los fragmentos de la normativa relacionados
con la pregunta y se le pasan junto con ella.

**Indexación** (una vez, o cuando cambian los documentos):

```
PDFs → extraer texto → limpiar → trocear en chunks → calcular embeddings → base vectorial
```

**Consulta** (cada pregunta):

```
pregunta → embedding → buscar los chunks más cercanos → tema (TFG/TFM o prácticas)
         → prompt con los reglamentos completos de ese tema → LLM → respuesta con citas
```

El buscador no le pasa al LLM solo 5 fragmentos: decide de qué tema es la pregunta y le
pasa los reglamentos de ese tema completos. En los experimentos del paso 8 esto acertó
bastante más, sobre todo cuando el reglamento de la UCA y el de la Escuela dicen cosas
distintas (ver [Resultados](#resultados)).

## Hoja de ruta

| # | Paso | Qué se hace | Archivo | Estado |
|---|---|---|---|---|
| 0 | Preparación | Repositorio, entorno, corpus, `sources.csv` | — | ✅ |
| 1 | Análisis exploratorio | Entender los documentos y sus problemas | `scripts/explorar_pdfs.py` | ✅ |
| 2 | Extracción y limpieza | PDF → texto limpio, división en artículos y consolidación de las modificaciones de 2014 y 2015 | `src/ingest.py`, `src/articulos.py`, `src/consolidar.py` | ✅ |
| 3 | Troceado (*chunking*) | Un chunk por artículo; los de más de 300 palabras se dividen por apartados. Cada chunk lleva un encabezado de contexto y metadatos para citar | `src/chunks.py` | ✅ |
| 4 | Conjunto de evaluación | 62 preguntas de 6 tipos (directas, parafraseadas, cifras, varios artículos, ambiguas y sin respuesta) con su respuesta y sus artículos | `eval/questions.json`, `scripts/validar_preguntas.py`, `scripts/revisar_preguntas.py` | ✅ |
| 5 | Indexación | Embedding de cada chunk con `BAAI/bge-m3` (1024 dimensiones), guardado en Chroma con sus metadatos | `src/index.py` | ✅ |
| 6 | Recuperación | Buscar los k chunks más parecidos a una pregunta y medir si aciertan (Acierto@k, Recall@k, MRR) | `src/retrieve.py`, `src/evaluate.py` | ✅ |
| 7 | Generación | Prompt + LLM (Gemini, nivel gratuito) → respuesta con citas, o "no lo encuentro" si no está en los documentos; evaluación con LLM como juez calibrado a mano | `src/generate.py`, `src/evaluate_generation.py` | ✅ |
| 8 | Mejoras y experimentos | Diagnóstico de los fallos, búsqueda diversificada por reglamento, contexto completo y por tema; se adopta el contexto por tema | `src/retrieve.py`, `src/generate.py` | ✅ |
| 9 | Interfaz y despliegue | App en Streamlit, empaquetada con Docker y publicada en Azure Container Apps; registro anónimo de las preguntas sin respuesta | `app.py`, `deploy/` | ✅ |
| 10 | Documentación final | Resultados, gráficas y lecciones aprendidas | `README.md` | |

## Resultados

Recuperación con `BAAI/bge-m3` sobre las 57 preguntas de evaluación con respuesta
(línea base, sin mejoras; detalle en [`eval/resultados/`](eval/resultados/)):

| Acierto@1 | Acierto@3 | Acierto@5 | Recall@5 | MRR |
|---|---|---|---|---|
| 72 % | 86 % | 91 % | 72 % | 0,79 |

*Acierto@k*: hay al menos un artículo correcto entre los k primeros resultados.
*Recall@k*: fracción de los artículos correctos que aparecen entre los k primeros.
*MRR*: media de 1 / posición del primer artículo correcto.

Punto débil: en las preguntas que responden a la vez el reglamento marco de la UCA y el
de la Escuela, casi nunca llegan los dos (Recall@5 del 37 %), porque el marco no usa la
sigla "TFG" y los alumnos sí. El análisis está en el [diario](docs/diario.md).

### Generación

Respuestas de punta a punta (búsqueda + Gemini 3.5 Flash-Lite, k = 5) sobre las 62
preguntas de evaluación:

| Métrica | Valor | Cómo se mide |
|---|---|---|
| Se abstiene cuando la normativa no lo dice | 100 % (5/5) | código |
| Falsas abstenciones (dice que no está, pero sí está) | 11 % | código |
| Precisión de las citas | 91 % | código |
| Corrección | correcta 61 % · parcial 28 % · incorrecta 11 % | LLM como juez |
| Fidelidad (no afirma nada que no esté en los fragmentos) | 95 % | LLM como juez |

- **El LLM no se inventa nada cuando el buscador falla:** 5 de las 6 falsas abstenciones
  son exactamente los 5 fallos de recuperación. Casi todos los errores vienen de la
  búsqueda, no de la generación.
- **Las preguntas ambiguas son el punto débil** (9 % correctas, 73 % parciales): como no
  llega el reglamento marco, la respuesta solo explica el de la Escuela.
- **El juez está calibrado a mano:** coincide con la corrección humana en 12 de 15
  respuestas (80 %). La calibración destapó un sesgo sistemático (daba por correctas las
  respuestas incompletas de las preguntas ambiguas), que se corrigió en la rúbrica.
  También hubo errores sueltos, que se documentan en el [diario](docs/diario.md).

### Mejoras (paso 8)

El diagnóstico mostró que el problema no estaba dentro de cada reglamento (buscando solo en
el marco, su artículo correcto sale casi siempre el primero), sino entre reglamentos: el de
la Escuela tapa al marco. Por eso no se probaron un *reranker* ni la búsqueda híbrida, y sí
estas opciones, de una en una:

| Configuración | Correcta · parcial · incorrecta | Ambiguas correctas | Falsas abstenciones | Tokens por pregunta |
|---|---|---|---|---|
| Línea base (paso 7): 5 fragmentos | 61 · 28 · 11 % | 9 % | 11 % | — |
| B1+: 5 fragmentos + 1 del marco | 72 · 21 · 7 % | 45 % | 7 % | ~1 700 |
| **G: reglamentos completos del tema** | **95 · 4 · 2 %** | **91 %** | **0 %** | ~15 100 |
| E: toda la normativa | 98 · 0 · 2 % | 91 % | 2 % | 29 200 |

- **Se adopta G.** Da casi la misma calidad que E con la mitad de tokens, responde en
  1,5 s de mediana y crece con el tema, no con todo el corpus. El tema se acertó en las 57
  preguntas con respuesta.
- **El juez es algo más blando con contextos largos:** en una muestra de 10 respuestas de G
  coincide con la corrección hecha a mano en 8, y los dos desacuerdos son respuestas que
  solo cubren uno de los dos reglamentos. La tasa real de G estaría más cerca del 85-90 %,
  todavía muy por encima de B1+.
- **Lo que hay que vigilar:** el límite de tokens por minuto del nivel gratuito y el tamaño
  de cada tema al añadir más normativa. Si un tema crece mucho, se vuelve a los fragmentos
  (`--fragmentos`), que se conservan.

## Datos

Los documentos son normativa pública de la Universidad de Cádiz y de la Escuela Superior de
Ingeniería. No se incluyen en el repositorio: [`data/sources.csv`](data/sources.csv) recoge
el título, el organismo, la fecha y la URL oficial de cada uno. Se guardan en `data/raw/`.

## Estructura del código

`src/` contiene el *pipeline* (cada script lee la salida del anterior); `scripts/`, las
herramientas de análisis y comprobación.

```
data/raw/*.pdf
  │ src/ingest.py        texto limpio de cada PDF             → data/processed/<id>.txt
  │ src/articulos.py     división en artículos y disposiciones → data/processed/articulos/
  │ src/consolidar.py    aplica data/parches.json (2014, 2015)  → data/processed/consolidado/
  │ src/chunks.py        chunks con encabezado de contexto     → data/processed/chunks.json
  │ src/index.py         embeddings (bge-m3) en Chroma          → data/index/
  ▼
src/retrieve.py          pregunta → los k chunks más parecidos
src/generate.py          pregunta → reglamentos del tema → LLM → respuesta con citas
src/evaluate.py          métricas de recuperación con eval/questions.json → eval/resultados/
src/evaluate_generation.py  calidad de las respuestas (código + LLM como juez) → eval/resultados/
app.py                   interfaz web (Streamlit) sobre src/generate.py
src/registro.py          registro anónimo de las preguntas sin respuesta (dataset privado de Hugging Face)
src/protecciones.py      filtro de saludos y límite de preguntas por minuto de la app
```

| Script | Qué hace |
|---|---|
| `scripts/explorar_pdfs.py` | Análisis exploratorio: caracteres por página, tablas, encabezados repetidos, caracteres raros |
| `scripts/validar_extraccion.py` | Comprueba palabra a palabra que la extracción no inventa ni pierde texto |
| `scripts/borrador_parches.py` | Borrador de los parches de una modificación nueva, para revisarlo a mano |
| `scripts/validar_preguntas.py` | Comprueba el formato y las fuentes del conjunto de evaluación |
| `scripts/revisar_preguntas.py` | Muestra cada pregunta junto al texto de sus fuentes, para revisarla |
| `scripts/preparar_space.py` | Reúne en `space/` lo que lleva la imagen Docker de la app (código, índice y plantillas de `deploy/`) |

## Uso

Con el entorno virtual activado:

```bash
pip install -r requirements.txt
python scripts/explorar_pdfs.py        # análisis exploratorio de los PDFs
python src/ingest.py                   # extrae y limpia el texto -> data/processed/
python scripts/validar_extraccion.py   # comprueba que no se pierde ni se inventa texto
python src/articulos.py                # divide cada reglamento en artículos -> data/processed/articulos/
python src/consolidar.py               # aplica data/parches.json -> data/processed/consolidado/ (versión vigente)
python src/chunks.py                   # trocea la versión vigente -> data/processed/chunks.json
python scripts/validar_preguntas.py    # comprueba el conjunto de evaluación (eval/questions.json)
python scripts/revisar_preguntas.py    # muestra cada pregunta con el texto de sus fuentes, para revisarla
python src/index.py                    # embeddings de los chunks -> base vectorial en data/index/ (descarga el modelo la primera vez)
python src/retrieve.py "¿Las prácticas se cobran?"   # busca los chunks más parecidos a una pregunta
python src/evaluate.py                 # mide el buscador con eval/questions.json -> eval/resultados/
python src/generate.py "¿Las prácticas se cobran?"   # respuesta con citas (necesita GEMINI_API_KEY en .env)
python src/generate.py "¿Las prácticas se cobran?" --fragmentos   # igual, pero solo con los 5 fragmentos más parecidos
streamlit run app.py                   # la app web en local (http://localhost:8501)
python scripts/preparar_space.py       # carpeta space/ con lo que lleva la imagen Docker

# Publicar una versión nueva (N) de la app:
docker build -t ghcr.io/gallardojosemanuel/normativa-uca:N space
docker push ghcr.io/gallardojosemanuel/normativa-uca:N
az containerapp update -n normativa-uca -g rg-normativa-uca --image ghcr.io/gallardojosemanuel/normativa-uca:N
python src/evaluate_generation.py      # evalúa las respuestas con un LLM como juez -> eval/resultados/
python src/evaluate_generation.py --calibracion   # muestra para corregir a mano -> eval/calibracion.csv
python src/evaluate_generation.py --acuerdo       # acuerdo entre el juez y la corrección humana
python src/evaluate_generation.py --rejuzgar      # vuelve a juzgar las mismas respuestas tras cambiar la rúbrica

# Experimentos del paso 8 (cada uno se guarda con su etiqueta en eval/resultados/):
python src/evaluate.py --reserva-marco 1 --etiqueta B1_reserva1           # recuperación con búsqueda diversificada
python src/evaluate_generation.py --por-tema --etiqueta G_por_tema        # generación con los reglamentos del tema
python src/evaluate_generation.py --contexto-completo --etiqueta E_contexto_completo   # con toda la normativa
python src/evaluate_generation.py --etiqueta G_por_tema --calibracion --n-calibracion 10 --cuotas "ambigua=4,multi=3"

# Solo si se añade una modificación nueva de la normativa:
python scripts/borrador_parches.py     # borrador de los parches (revisarlo y pasarlo a data/parches.json)
```

## Licencia

El código se distribuye bajo licencia [MIT](LICENSE). El proyecto usa
[PyMuPDF](https://pymupdf.readthedocs.io/), distribuido bajo AGPL-3.0.
