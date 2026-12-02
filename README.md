# rag-normativa-uca

Asistente que responde dudas sobre la normativa de **Trabajos Fin de Grado/Máster** y de
**prácticas externas** de la Universidad de Cádiz, **citando el artículo** de donde saca cada
dato. Si la información no está en los reglamentos, lo dice en lugar de inventarla.

**Pruébalo:** https://normativa-uca.thankfulstone-3bf10c7a.francecentral.azurecontainerapps.io

> Si nadie la ha usado en un rato, tarda alrededor de un minuto en arrancar: si ves
> *"App port is not ready"*, espera y recarga.

| Tema claro | Tema oscuro |
|---|---|
| ![La app en tema claro: la pregunta de si se cobran las prácticas, la respuesta con citas y su fuente enlazada al PDF oficial](docs/img/app-claro.png) | ![La misma pantalla en tema oscuro](docs/img/app-oscuro.png) |

La app usa el tema del dispositivo. Cada respuesta cita los artículos en el texto ([22])
y debajo enlaza al PDF oficial de cada uno.

Es un sistema RAG (*Retrieval-Augmented Generation*) construido de principio a fin: extracción
y consolidación de los PDF, búsqueda con embeddings, generación con un LLM, evaluación con un
conjunto de preguntas propio y un LLM como juez calibrado a mano, y despliegue en la nube. El
proceso completo, con cada decisión y cada problema, está en el
[diario de desarrollo](docs/diario.md).

## En cifras (versión 2)

Sobre 62 preguntas de evaluación escritas a mano (60 con respuesta y 2 sin ella; con la v2 hay
tres que ya tienen respuesta en el corpus):

| | |
|---|---|
| Respuestas correctas | **97 %** según el juez (0 % incorrectas). En la v1, la calibración a mano lo rebajaba a ~85-90 % por un sesgo del juez con contextos largos; para la v2 no se ha recalibrado |
| Preguntas "ambiguas" (cuando el reglamento de la UCA y el de la Escuela dicen cosas distintas) | **82 %** correctas y el resto parciales, ninguna incorrecta (9 % correctas en la primera versión) |
| Se abstiene cuando la normativa no lo dice | **100 %** (2 de 2) |
| Dice "no lo encuentro" cuando sí está | **0 %** |
| Fidelidad (no afirma nada que no esté en la normativa) | **100 %** |
| Tiempo de respuesta | **~1,5 s** de mediana |

**Con preguntas reales de usuarios.** Gran parte de lo que preguntan los compañeros en la app
trata de normativa que todavía no está incluida (calendario, matrícula, acceso al máster...):
ahí se abstiene, que es lo correcto, y esas preguntas deciden qué PDFs añadir en la v2. Para
medir el resto se apartó un conjunto de prueba con 9 preguntas reales (informales y con faltas;
no se publica porque son de otras personas):

| 9 preguntas reales (revisadas a mano) | v1 | v1.1 |
|---|---|---|
| Correctas de las 7 con respuesta en la normativa incluida | 2 (y 1 parcial) | **6** |
| Se abstiene cuando sí está | 5 de 7 | **0 de 7** |
| Se abstiene bien en las 2 sin respuesta | 2 de 2 | 2 de 2 |

La v1 se abstenía cuando no podía contestar *exactamente* lo preguntado ("¿cuántos días de
prácticas?", y la normativa habla de horas y meses). La v1.1 responde "la normativa no fija X;
lo que establece es Y", con citas, y lo marca como respuesta parcial. Con 9 preguntas la cifra
es orientativa (ver [Resultados](#v11-preguntas-reales)).

Cobertura (v2):
- TFG/TFM: reglamento marco de la UCA (2012, con su modificación de 2014), reglamento de la
  Escuela Superior de Ingeniería y el **calendario de TFG/M de la ESI del curso 2026-27**
  (transcrito a mano: es una imagen).
- Prácticas: reglamento de prácticas externas de la UCA (2012, con su modificación de 2015) y la
  **cotización a la Seguridad Social** (disposición adicional 52.ª de la Ley General de la
  Seguridad Social, BOE).
- **Evaluación**: reglamento de evaluación de los alumnos de la UCA (2024): notas,
  convocatorias, revisión y reclamación.
- **Acceso a máster**: acuerdo del Distrito Único Universitario de Andalucía para el curso
  2026-27.
- **Reconocimiento de créditos**: reglamento de la UCA (texto consolidado hasta 2019).

## Cómo funciona

```mermaid
flowchart LR
    subgraph indexacion["Indexación (una vez)"]
        A[PDF oficiales] --> B[Texto limpio<br/>y artículos]
        B --> C[Versión vigente<br/>con las modificaciones]
        C --> D[Chunks por artículo<br/>con encabezado]
        D --> E[(Chroma<br/>bge-m3)]
    end
    subgraph consulta["Consulta (cada pregunta)"]
        P[Pregunta] --> Q[Embedding<br/>bge-m3]
        Q --> R{¿De qué tema es?<br/>TFG/TFM o prácticas}
        E -.-> R
        R --> S[Reglamentos completos<br/>de ese tema]
        S --> T[Gemini 3.5 Flash-Lite<br/>salida estructurada]
        T --> U[Respuesta con citas:<br/>completa, parcial o abstención]
    end
```

1. **Indexación.** Los PDF se convierten en texto limpio, se dividen en artículos y se les
   aplican las modificaciones posteriores (2014 y 2015) para tener la **versión vigente**.
   Cada artículo es un *chunk* (los largos se dividen por apartados) con un encabezado de
   contexto, y se convierte en un vector con `BAAI/bge-m3`.
2. **Enrutado por tema.** La pregunta se compara con los chunks y los cinco más parecidos
   dicen de qué tema es. No se usan para responder, sino para **elegir los reglamentos**.
3. **Generación.** Gemini recibe los reglamentos completos de ese tema (unos 15 000 tokens) y
   devuelve un JSON con la respuesta, los fragmentos que ha usado y su **cobertura**:
   *completa*, *parcial* (la normativa no fija el dato exacto, pero dice algo relevante) o
   *ninguna* (abstención). Las citas enlazan al PDF oficial y avisan si el artículo fue
   modificado.

¿Por qué reglamentos completos y no los cinco fragmentos más parecidos, como en un RAG
clásico? Ver [Resultados](#resultados).

## Resultados

### Evolución

Cada fila es un experimento del paso 8, cambiando una sola cosa cada vez:

| Configuración | Correcta · parcial · incorrecta | Ambiguas correctas | Falsas abstenciones | Tokens por pregunta |
|---|---|---|---|---|
| Línea base: 5 fragmentos más parecidos | 61 · 28 · 11 % | 9 % | 11 % | — |
| B1+: 5 fragmentos + el mejor del reglamento marco | 72 · 21 · 7 % | 45 % | 7 % | ~1 700 |
| **G: reglamentos completos del tema** ✅ | **95 · 4 · 2 %** | **91 %** | **0 %** | ~15 100 |
| E: toda la normativa | 98 · 0 · 2 % | 91 % | 2 % | ~29 200 |

- **El problema estaba entre documentos, no dentro de ellos.** Buscando solo en el reglamento
  marco, su artículo correcto salía el primero casi siempre; pero el reglamento de la Escuela
  (que usa la sigla "TFG" en todas partes, como los alumnos) lo tapaba. Por eso no se probaron
  un *reranker* ni la búsqueda híbrida, que reordenan dentro de lo recuperado.
- **Se adoptó G:** casi la misma calidad que E con la mitad de tokens, y crece con el tema, no
  con todo el corpus. El tema se acierta en las 57 preguntas con respuesta.
- Las diferencias de 3-4 preguntas entre ejecuciones son ruido: se midió repitiendo una
  configuración sin cambios.

### v1.1: preguntas reales

Las 62 preguntas de desarrollo se escribieron leyendo los artículos y no mostraban el problema
que apareció con las reales. Se escribieron 23 preguntas de desarrollo informales, entre ellas
10 "de concepto cercano" (piden un dato que la normativa no fija, pero sobre cuyo tema sí dice
algo), y con ellas se ajustó el prompt y el formato de salida:

| | Informales (23) | Desarrollo (62) | Prueba (9 reales, a mano) |
|---|---|---|---|
| v1: correcta · parcial · incorrecta | 74 · 11 · 16 % | 95 · 4 · 2 % | 29 · 14 · 57 % |
| v1.1: correcta · parcial · incorrecta | 89 · 11 · 0 % | **95 · 5 · 0 %** | **86 · 0 · 14 %** |
| Falsas abstenciones v1 → v1.1 | 16 → 0 % | 0 → 0 % | 71 → 0 % |
| Fidelidad v1.1 | 100 % | 100 % | 100 % |

1. **Prompt:** abstenerse solo si la normativa no dice nada relevante; si no fija el dato
   exacto, decirlo y explicar lo que sí dice.
2. **Cobertura** completa / parcial / ninguna en vez de "encontrado" (sí/no). La app muestra las
   parciales con sus citas y un aviso, y también las guarda en el registro.

El conjunto de prueba se pasó una sola vez con la v1.1. La cifra es optimista: son 9 preguntas y
el tipo "de concepto cercano" se sacó de sus fallos.

### v2: la normativa que piden los usuarios

El registro de la app (dudas sin respuesta completa) decidió qué añadir: lo más pedido eran los
plazos de entrega y defensa del TFG, y después las notas, la cotización y el acceso a máster.
Cada documento nuevo va en su propio tema del enrutado, para que una pregunta no cargue con
todo; las de TFG reciben además las partes de otros documentos a las que remiten sus
reglamentos (calificación, reclamaciones y que el TFG no se convalida).

| | v1.1 | v2 |
|---|---|---|
| Desarrollo (62): correcta · parcial · incorrecta | 95 · 5 · 0 % | **97 · 3 · 0 %** |
| Informales (38 en la v2): correcta · parcial · incorrecta | 100 · 0 · 0 % (23) | **97 · 3 · 0 %** |
| Fidelidad | 100 % | 100 % |

Las preguntas que antes no tenían respuesta y ahora sí ("¿es sobre 10?", "¿nota mínima para
aprobar el TFG?", "¿cotizan las prácticas?", "¿qué día acaba el plazo de junio?") se responden
bien. Los fragmentos que ya existían no cambian: se comprobó que son idénticos.

### Recuperación (línea base)

| Acierto@1 | Acierto@5 | Recall@5 | Recall@5 en ambiguas | MRR |
|---|---|---|---|---|
| 72 % | 91 % | 72 % | 37 % | 0,79 |

*Acierto@k*: hay al menos un artículo correcto entre los k primeros. *Recall@k*: fracción de
los artículos correctos entre los k primeros. *MRR*: media de 1 / posición del primer acierto.

### El juez también se evalúa

La corrección la puntúa un LLM con una rúbrica, y ese juez se **calibró a mano**:
- Con respuestas de 5 fragmentos coincide con la corrección humana en **12 de 15** (80 %). La
  calibración destapó un sesgo (daba por buenas respuestas que solo explicaban uno de los dos
  reglamentos) y se corrigió la rúbrica.
- Con contextos largos (G) coincide en **8 de 10**, y los dos desacuerdos son ese mismo sesgo:
  por eso la cifra real de G se estima en un 85-90 %, todavía muy por encima de B1+.
- En el conjunto de prueba con preguntas reales: con la v1 falló en una de 7 (dio por buena una
  abstención) y en otra tenía razón frente a una referencia mal escrita, que se corrigió; con la
  v1.1 coincide con la revisión a mano en las 7.

## La app

- **Interfaz:** tema claro y oscuro (cada usuario ve el de su dispositivo), las fuentes de cada
  respuesta a la vista con enlace al PDF oficial y aviso de que es un proyecto personal, no una
  herramienta oficial de la UCA. Solo con las opciones de tema de Streamlit, sin CSS propio.
- **Streamlit**, empaquetada en una imagen **Docker** (Python 3.12, PyTorch solo CPU y el
  modelo dentro de la imagen, fijado en una versión concreta) y publicada en **Azure Container
  Apps**, que la apaga cuando nadie la usa (de 0 a 1 réplicas).
- **Registro anónimo** en un *dataset* privado de Hugging Face: las preguntas que no sabe
  responder o que responde solo en parte (con su cobertura) y las valoraciones 👍/👎 de los usuarios, con comentario opcional. Es la guía para
  decidir qué normativa añadir.
- **Preguntas de seguimiento** (v2.1): si una pregunta parece depender de la anterior ("¿y en
  marzo?", "¿y eso cuenta para la nota media?"), se reescribe como pregunta completa con una
  llamada pequeña al LLM y la app muestra cómo la ha entendido. El resto del sistema no cambia:
  cada pregunta se sigue respondiendo por separado.
- **Protecciones:** preguntas de 300 caracteres como máximo, 10 preguntas por minuto entre todos
  los usuarios (para no agotar la cuota gratuita de Gemini), saludos y agradecimientos
  respondidos sin llamar al LLM, y topes en el registro. Alerta de presupuesto en Azure.
- La clave de Gemini y el token de Hugging Face son **secretos** de Azure: no están en el
  código ni en la imagen.

## Lecciones aprendidas

- **Diagnosticar antes de mejorar.** Mirar dónde quedaba el artículo correcto descartó las
  mejoras "de manual" (*reranker*, búsqueda híbrida) y llevó a la que funcionó.
- **Con un corpus pequeño, más contexto gana a mejor búsqueda.** Tres reglamentos caben enteros
  en el contexto del LLM; el RAG por fragmentos volverá a compensar cuando el corpus crezca. El
  código de búsqueda por fragmentos se conserva (`--fragmentos`).
- **El evaluador también se equivoca.** Un LLM como juez es útil, pero hay que medirlo contra
  una corrección humana, y volver a hacerlo cuando cambia el tipo de respuesta.
- **Evaluar pronto con usuarios reales.** Un conjunto de evaluación escrito por quien conoce el
  texto mide el techo del sistema: con las preguntas de los compañeros la v1 bajó del ~90 % al
  ~30 %. Hizo falta un conjunto de prueba aparte, usado una sola vez, para medirlo y corregirlo.
- **Premiar demasiado "no inventar" tiene un coste.** La v1 nunca inventaba, pero se abstenía
  ante cualquier pregunta que no pudiera contestar al pie de la letra.
- **Un cambio cada vez y conocer el ruido.** Sin saber cuánto varía el resultado sin cambiar
  nada, cualquier diferencia de 2-3 preguntas parece una mejora.
- **Los errores silenciosos cuestan caro.** La app mostraba "error inesperado" y no había forma
  de saber por qué; ahora el detalle va al registro del servidor y el usuario ve un mensaje
  claro.
- **Las condiciones de los servicios cambian.** El plan era publicar en Hugging Face Spaces,
  pero al ir a desplegar ya cobraba por los Spaces con Docker. En vez de cambiar el modelo
  para caber en un alojamiento con menos memoria, se buscó otro alojamiento (Azure for
  Students): el servidor se adapta a la herramienta, no al revés.

## Limitaciones

- No cubre el calendario de otros cursos o centros, la rúbrica de evaluación, normas propias de
  otros centros o másteres, las prácticas específicas de la ESI ni la matrícula (precios y
  plazos).
- El calendario de la ESI y el acuerdo de acceso a máster son del curso 2026-27: hay que
  actualizarlos cada curso.
- De la conversación solo usa la pregunta y la respuesta anteriores, y solo cuando la nueva
  parece de seguimiento (empieza por "y", usa "eso", "allí"… o tiene 3 palabras o menos). Una
  pregunta incompleta sin esas señales se responde tal cual.
- Las cifras de desarrollo son el techo del sistema (preguntas escritas leyendo los artículos y
  usadas para decidir). El conjunto de prueba con preguntas reales es pequeño (9) y ya se ha
  usado: la próxima medida limpia necesita preguntas nuevas del registro.
- Una pregunta que mezcla TFG y prácticas puede buscarse solo en uno de los dos temas (el
  enrutado mira los cinco fragmentos más parecidos).
- En las preguntas que la normativa no responde, a veces da una respuesta parcial en vez de
  abstenerse. No inventa, pero lo relacionado puede inducir a error. (El caso que lo mostró,
  la cotización de las prácticas, ya está cubierto en la v2.)
- A veces marca como parcial una respuesta que es completa (por ejemplo, el significado de
  "ESI"): solo añade un aviso de más y una entrada al registro.
- La cuota gratuita de Gemini limita cuántas preguntas por minuto puede atender.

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
| 9 | Interfaz y despliegue | App en Streamlit, empaquetada con Docker y publicada en Azure Container Apps; registro anónimo de preguntas sin respuesta y valoraciones | `app.py`, `deploy/` | ✅ |
| 10 | Cierre de la v1 | Documentación y evaluación con un conjunto de prueba de preguntas reales de los usuarios | `README.md`, `eval/test.json` (privado) | ✅ |
| 11 | v1.1 | Responder la parte que sí está en vez de abstenerse y distinguir respuesta completa, parcial o ninguna; conjunto de desarrollo informal | `src/generate.py`, `app.py`, `eval/dev_informal.json` | ✅ |
| 12 | v2 | Añadir la normativa que piden los usuarios: calendario de TFG/M de la ESI, evaluación, acceso a máster, reconocimiento de créditos y cotización de las prácticas | `data/sources.csv`, `data/manual/` | ✅ |
| 13 | v2.1 | Entender las preguntas de seguimiento (✅) y enrutar las preguntas mixtas a los dos temas (⏳) | `src/seguimiento.py`, `app.py`, `src/retrieve.py` | ⏳ |

## Datos

Los documentos son normativa pública de la Universidad de Cádiz y de la Escuela Superior de
Ingeniería. Los PDF y el texto extraído no se incluyen en este repositorio:
[`data/sources.csv`](data/sources.csv) recoge el título, el organismo, la fecha y la URL oficial
de cada uno, y las citas de la app enlazan siempre a esa URL. La imagen Docker de la app sí
lleva el índice (con el texto de los artículos), porque lo necesita para responder.

## Estructura del código

`src/` contiene el *pipeline* (cada script lee la salida del anterior); `scripts/`, las
herramientas de análisis y comprobación; `deploy/`, las plantillas de la imagen Docker.

```
data/raw/*.pdf
  │ src/ingest.py        texto limpio de cada PDF             → data/processed/<id>.txt
  │ src/articulos.py     división en artículos y disposiciones → data/processed/articulos/
  │ src/consolidar.py    aplica data/parches.json (2014, 2015)  → data/processed/consolidado/
  │ src/chunks.py        chunks con encabezado de contexto     → data/processed/chunks.json
  │ src/index.py         embeddings (bge-m3) en Chroma          → data/index/
  ▼
src/retrieve.py          pregunta → chunks más parecidos y tema de la pregunta
src/generate.py          pregunta → reglamentos del tema → LLM → respuesta con citas
src/evaluate.py          métricas de recuperación con eval/questions.json → eval/resultados/
src/evaluate_generation.py  calidad de las respuestas (código + LLM como juez) → eval/resultados/
app.py                   interfaz web (Streamlit) sobre src/generate.py
src/registro.py          registro anónimo: preguntas sin respuesta y valoraciones (dataset privado)
src/protecciones.py      filtro de saludos y límite de preguntas por minuto de la app
src/seguimiento.py       detecta y reescribe las preguntas de seguimiento ("¿y en marzo?")
```

| Script | Qué hace |
|---|---|
| `scripts/explorar_pdfs.py` | Análisis exploratorio: caracteres por página, tablas, encabezados repetidos, caracteres raros |
| `scripts/validar_extraccion.py` | Comprueba palabra a palabra que la extracción no inventa ni pierde texto |
| `scripts/borrador_parches.py` | Borrador de los parches de una modificación nueva, para revisarlo a mano |
| `scripts/validar_preguntas.py` | Comprueba el formato y las fuentes del conjunto de evaluación |
| `scripts/revisar_preguntas.py` | Muestra cada pregunta junto al texto de sus fuentes, para revisarla |
| `scripts/probar_seguimiento.py` | Mide la detección de preguntas de seguimiento y revisa las reescrituras de `eval/seguimiento.json` |
| `scripts/preparar_space.py` | Reúne en `space/` lo que lleva la imagen Docker de la app (código, índice y plantillas de `deploy/`) |

## Uso

Con el entorno virtual activado (la generación necesita `GEMINI_API_KEY` en `.env`):

```bash
pip install -r requirements.txt

# Pipeline de datos
python scripts/explorar_pdfs.py        # análisis exploratorio de los PDFs
python src/ingest.py                   # extrae y limpia el texto -> data/processed/
python scripts/validar_extraccion.py   # comprueba que no se pierde ni se inventa texto
python src/articulos.py                # divide cada reglamento en artículos -> data/processed/articulos/
python src/consolidar.py               # aplica data/parches.json -> data/processed/consolidado/ (versión vigente)
python src/chunks.py                   # trocea la versión vigente -> data/processed/chunks.json
python src/index.py                    # embeddings de los chunks -> base vectorial en data/index/

# Preguntar
python src/retrieve.py "¿Las prácticas se cobran?"   # chunks más parecidos a una pregunta
python src/generate.py "¿Las prácticas se cobran?"   # respuesta con citas
python src/generate.py "¿Las prácticas se cobran?" --fragmentos   # igual, con solo los 5 fragmentos más parecidos
streamlit run app.py                   # la app web en local (http://localhost:8501)

# Evaluar
python scripts/validar_preguntas.py    # comprueba el conjunto de evaluación (eval/questions.json)
python scripts/revisar_preguntas.py    # muestra cada pregunta con el texto de sus fuentes
python src/evaluate.py                 # mide el buscador por fragmentos (con la reserva del marco) -> eval/resultados/
python src/evaluate_generation.py --por-tema   # evalúa las respuestas como las da la app, con un LLM como juez -> eval/resultados/
python src/evaluate_generation.py      # igual, con la búsqueda por fragmentos (B1+) en vez de los reglamentos del tema
python src/evaluate_generation.py --calibracion   # muestra para corregir a mano -> eval/calibracion.csv
python src/evaluate_generation.py --acuerdo       # acuerdo entre el juez y la corrección humana
python src/evaluate_generation.py --etiqueta X --rejuzgar   # vuelve a juzgar las respuestas guardadas de X tras cambiar la rúbrica
# Conjunto de desarrollo informal (v1.1)
python src/evaluate_generation.py --por-tema --preguntas eval/dev_informal.json --etiqueta dev_informal
# Conjunto de prueba (preguntas reales, solo en local: no se publica): solo para medir, nunca para ajustar
python src/evaluate_generation.py --por-tema --preguntas eval/test.json --etiqueta test_v11

# Experimentos del paso 8 (cada uno se guarda con su etiqueta en eval/resultados/)
python src/evaluate.py --reserva-marco 1 --etiqueta B1_reserva1           # recuperación con búsqueda diversificada
python src/evaluate_generation.py --por-tema --etiqueta G_por_tema        # generación con los reglamentos del tema
python src/evaluate_generation.py --contexto-completo --etiqueta E_contexto_completo   # con toda la normativa
python src/evaluate_generation.py --etiqueta G_por_tema --calibracion --n-calibracion 10 --cuotas "ambigua=4,multi=3"

# Publicar una versión nueva (N) de la app
python scripts/preparar_space.py       # carpeta space/ con lo que lleva la imagen
docker build -t ghcr.io/gallardojosemanuel/normativa-uca:N space
docker push ghcr.io/gallardojosemanuel/normativa-uca:N
az containerapp update -n normativa-uca -g rg-normativa-uca --image ghcr.io/gallardojosemanuel/normativa-uca:N

# Solo si se añade una modificación nueva de la normativa
python scripts/borrador_parches.py     # borrador de los parches (revisarlo y pasarlo a data/parches.json)
```

## Licencia

El código se distribuye bajo licencia [MIT](LICENSE). El proyecto usa
[PyMuPDF](https://pymupdf.readthedocs.io/), distribuido bajo AGPL-3.0.
