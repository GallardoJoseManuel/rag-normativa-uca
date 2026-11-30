---
title: Normativa UCA TFG y prácticas
emoji: 📘
colorFrom: blue
colorTo: indigo
sdk: docker
app_port: 8501
pinned: false
license: mit
short_description: Dudas sobre TFG/TFM y prácticas de la UCA, con citas
---

# Dudas sobre TFG/TFM y prácticas en la UCA

Asistente que responde dudas sobre la normativa de Trabajos Fin de Grado/Máster y de
prácticas externas de la Universidad de Cádiz y de la Escuela Superior de Ingeniería,
citando el artículo de donde saca cada dato. Si algo no está en los reglamentos, lo dice en
lugar de inventarlo.

Las respuestas son orientativas: comprueba siempre el artículo citado en el reglamento
oficial (cada cita enlaza a su PDF).

Es un sistema RAG (búsqueda con `BAAI/bge-m3` y respuesta con Gemini). El código, la
evaluación y el diario de desarrollo están en el repositorio del proyecto.

**Privacidad:** si la herramienta no encuentra la respuesta, la pregunta se guarda de forma
anónima (solo el texto y la fecha) para saber qué normativa falta añadir.
