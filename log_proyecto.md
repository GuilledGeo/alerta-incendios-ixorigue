# LOG · alerta-incendios-ixorigue

## 2026-12-11
- **Cambio de marca a CowPro** (sin «Ixorigue»): reglas añadidas en `CLAUDE.md`; guía en `biblioteca_ixorigue/marca/`. Ficheros: app.py, logo_cowpro.png, src/pdf_report.py. Verificado: el Python compila; los informes no se han ejecutado (colores y tipografía se adaptan al retocar cada generador).

## 2026-12-11 (diseño CowPro en todo el código)
- Convertidos HTML, CSS, JS, Python y cuadernos a la guía de marca con `biblioteca_ixorigue/marca/aplicar_marca.py` (7 ficheros cambiados): a petición de Guillermo, para que no quede ninguna versión antigua. Las rampas de datos (NDVI, mapas de calor, usos del suelo) se mantienen. Verificado: el Python compila y no hay errores de JavaScript nuevos; no se han ejecutado los informes que necesitan base de datos.

## 2026-12-11 (investigación: alerta de tormentas)
- A raíz de la propuesta de Germán Fernández y Axel (temporal de Paraguay del 8-dic) se investigaron fuentes para una alerta de tormentas. Resultado en `docs/investigacion_tormentas.md`: viable con avisos oficiales CAP (DMH, SMN) y rayos GOES-19; los modelos de Open-Meteo no vieron el temporal del 8-dic; el Open-Meteo gratuito no permite uso comercial (afecta también a incendios). Sin cambios en el código.
