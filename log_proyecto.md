# LOG · alerta-incendios-ixorigue

## 2026-12-11
- **Cambio de marca a CowPro** (sin «Ixorigue»): reglas añadidas en `CLAUDE.md`; guía en `biblioteca_ixorigue/marca/`. Ficheros: app.py, logo_cowpro.png, src/pdf_report.py. Verificado: el Python compila; los informes no se han ejecutado (colores y tipografía se adaptan al retocar cada generador).

## 2026-12-11 (diseño CowPro en todo el código)
- Convertidos HTML, CSS, JS, Python y cuadernos a la guía de marca con `biblioteca_ixorigue/marca/aplicar_marca.py` (7 ficheros cambiados): a petición de Guillermo, para que no quede ninguna versión antigua. Las rampas de datos (NDVI, mapas de calor, usos del suelo) se mantienen. Verificado: el Python compila y no hay errores de JavaScript nuevos; no se han ejecutado los informes que necesitan base de datos.

## 2026-12-11 (investigación: alerta de tormentas)
- A raíz de la propuesta de Germán Fernández y Axel (temporal de Paraguay del 8-dic) se investigaron fuentes para una alerta de tormentas. Resultado en `docs/investigacion_tormentas.md`: viable con avisos oficiales CAP (DMH, SMN) y rayos GOES-19; los modelos de Open-Meteo no vieron el temporal del 8-dic; el Open-Meteo gratuito no permite uso comercial (afecta también a incendios). Sin cambios en el código.

## 2026-12-12 (alerta de tormentas: prototipo local)
- A petición de Guillermo se construyó un prototipo de alerta de tormentas con la misma dinámica que incendios (`app_tormentas.py` + `src/tormentas/`): avisos oficiales CAP de 8 servicios meteorológicos (PY, AR, UY, CL, BR, MX, CO, EC), rayos GOES-19 en casi tiempo real con seguimiento de células, nubes IR (NASA GIBS), pronóstico Open-Meteo, estaciones DMH e informe PDF por finca. Probado con datos reales del 2026-12-12: 4 fincas en riesgo máximo, 46 células activas, rayos con ~45 s de retraso.
- Descartados: feeds de Bolivia, Perú y Venezuela del Alert Hub (solo avisos de ejemplo de 2015), RainViewer (licencia personal) y Blitzortung (no comercial).
- Incidencia: el SMN de Argentina respondió 429 por exceso de peticiones; se añadió pausa automática y caché en disco del índice. Añadido `.streamlit/config.toml` con tema claro de marca (afecta también a la app de incendios).
- Los umbrales de riesgo (rayos 25/50/100 km con 3+ destellos, pronóstico máximo 1/3) son una primera propuesta sin validar con varios meses de datos.
- Verificado en local (2026-12-12): ambas apps arrancan (incendios con `RANCHOS_DATA_SOURCE=snapshot`, puerto 8501; tormentas, 8502); botones de mini-mapa, gráficos e informe PDF sin errores. Con el SMN de Argentina ya recuperado: 157 avisos vigentes, 13 fincas dentro de un aviso, 3 en riesgo máximo y 4 en alto.

## 2026-12-12 (una sola app LATAM con visor de incendios y de tormentas/inundaciones)
- A petición de Guillermo, `app_latam.py` pasa a ser una única app con dos visores (Incendios y Tormentas e inundaciones) con selector arriba (`st.navigation` oculta + enlaces de página). `app.py` y `app_tormentas.py` siguen funcionando solos (la variable `APP_UNIFICADA` evita repetir `set_page_config`).
- Nuevo modo Inundaciones en el visor de tormentas (lluvia 72 h, prevista 24 h, caudal GloFAS solo en ríos ≥5 m³/s, avisos oficiales) con su informe PDF.
- Mensajes cortos al estilo incendios («Tormenta aproximándose desde el X… llegada estimada ~N min») y sin recomendaciones; los informes PDF de tormenta e inundación se reescribieron con la estructura del de incendios (banner, resumen, mapas, qué está pasando, condiciones, aviso importante), también sin recomendaciones.
- Verificado en local: la app unificada arranca (puerto 8503), ambos visores sin errores en AppTest, botones de inundación (mini-mapa, gráficos, PDF) sin errores; PDF de tormenta (3 páginas) y de inundación (2) generados con datos reales y revisados como imagen.
- Despliegue: código subido a GitHub; crear/redeplegar la app en Streamlit Community Cloud (archivo principal `app_latam.py`) es un paso manual en share.streamlit.io. Riesgos: el SMN de Argentina puede responder 429 desde las IP compartidas de Streamlit Cloud; Open-Meteo gratuito es no comercial.

