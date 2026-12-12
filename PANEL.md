# PANEL · alerta-incendios-ixorigue

<!-- Ficha viva de esta carpeta. La lee Datawork cada día. Formato: biblioteca_ixorigue/panel_data/PLANTILLA_PANEL.md -->

## Proyecto: producto

- nombre: Alerta de incendios, recomendaciones IA y panel Limousin
- vertical: producto
- fase: produccion
- salud: ok
- version: Apps Streamlit y servicios externos
- epico: AI-Driven Summaries & Recommendations (exploratorio, oficial)
- actualizado: 2026-12-12

### Resumen
Productos de datos fuera del backend: alerta de incendios en producción como app externa (PDF con mapa y meteo), panel de recomendaciones con IA (Gemini) y panel regional de Limousin. Mantenimiento bajo; el desarrollo de incendios vive en ixo-geospacial/side_projects.

### Hito actual
17-ago · Incendios: mapa del PDF y bugs críticos de ranking y distancias corregidos.

### KPIs
- gemini-3.6-flash | Modelo IA por defecto desde 18-ago
- 28 | Producción · fincas LATAM con zonas y collares comunicando en 48 h (AR 17, PY 5, UY 4, CL 1, VE 1), 2026-12-10

### Hitos
- 2026-12-12 | Unificada app_latam.py con visor de incendios y visor de tormentas/inundaciones; informes PDF de tormenta e inundación reescritos con la estructura del de incendios y sin recomendaciones
- 2026-12-12 | Creado el prototipo de alerta de tormentas LATAM (app_tormentas.py): 8 servicios oficiales, rayos GOES-19, nubes, pronóstico e informe PDF; probado en local con datos reales
- 2026-12-11 | Investigada una alerta de tormentas para Paraguay y Argentina: viable con avisos oficiales y rayos por satélite (docs/investigacion_tormentas.md)
- 2026-12-11 | Aplicado el diseño CowPro a todo el código del proyecto (Figtree, colores, tamaños, sin sombras, degradados ni emojis) y retirados los logos antiguos
- 2026-12-11 | Adoptada la marca CowPro: nombre y logo sustituidos en los textos visibles del código (sin ejecutar los informes)
- 2026-12-10 | Reducido el snapshot LATAM de los secrets de 1.800 a 229 KB sin cambios en lo que muestra la app
- 2026-12-10 | Creada la app de incendios para LATAM (app_latam.py) con filtro por país; probada en local y subida a GitHub, pendiente de crear la app en Streamlit
- 2026-11-12 | Creado el PANEL.md de la carpeta: ficha viva que lee Datawork cada día (reglas de actualización incluidas)
- 2026-08-18 | Gemini como proveedor de IA por defecto
- 2026-08-17 | Alerta de incendios: mapa del PDF y bugs críticos corregidos
- 2026-07-15 | Ixorigue Panel IA (Streamlit) con recomendaciones sobre datos reales

### Próximos pasos
- Tormentas: validar umbrales con varios meses de datos, decidir canal de aviso y dónde correr el proceso (Streamlit Cloud no sirve para avisar)
- Alerta de tormentas: decidir canal del aviso y probar el cruce de avisos oficiales (DMH, SMN) con las fincas
- Comprobar que la app de España sigue bien tras la subida del 10-dic
- Desplegar app_latam.py (ya con los dos visores) en Streamlit Community Cloud con sus secrets y refrescar el snapshot LATAM periódicamente
- Corregir en la BD las fincas de Paraguay marcadas como PR y revisar la finca «Chile prueba»
- Sincronizar los dos repos de incendios (no hay sincronización automática)
- Mantener o archivar el panel regional de Limousin (datos congelados en el código)

### Riesgos
- El plan gratuito de Open-Meteo, usado por la app de incendios, no permite uso comercial
- Dos repos de incendios sin sincronización automática

### Figuras

### Valores clave
<!-- clave | valor | fuente. Si la misma clave tiene valores distintos en dos PANEL.md, Datawork lo avisa. -->

## Reglas de actualización (obligatorias para quien trabaje en este proyecto, incluido Claude)

1. Cada día que se trabaje aquí, añadir una entrada fechada (AAAA-MM-DD) al log del proyecto (`log_proyecto.md` o `log_diario.md`): qué se hizo, por qué y con qué resultado.
2. El mismo día, reflejarlo en este `PANEL.md`: nueva línea en «Hitos» (`fecha | texto` en pasado, una línea), KPIs si han cambiado (`valor | etiqueta` con su fecha), «Próximos pasos» y `actualizado`.
3. Una cifra, un sitio: si cambia un umbral, una versión o un KPI, actualizarlo en todos los lugares donde aparezca (código, docs, log y este PANEL.md) y anotarlo en «Valores clave». Antes de escribir una cifra, comprobarla contra el código o los datos.
4. Figuras o informes nuevos (PNG, gráficos): añadirlos a «Figuras» con título y ruta relativa a esta carpeta.
5. No borrar historia: lo corregido se anota como «corregido» con su fecha.
6. Al abrir una sesión en este proyecto, leer primero este `PANEL.md` y la última entrada del log.
7. Todo cambio o novedad, por pequeño que sea (código, versión, umbral, análisis, informe, decisión, visita, reunión), se registra el mismo día en el log y en «Hitos». Nada queda sin trackear.
8. Los KPIs de producción (datos reales) y los de backtest o experimento son cosas distintas: se etiquetan siempre `Producción · …` o `Backtest · …` y nunca se mezclan en la misma cifra.

Datawork (`biblioteca_ixorigue/panel_data`) lee este archivo cada día a las 10:00 y avisa de lo que esté desactualizado.
