# Alerta de tormentas · investigación (2026-12-11)

Origen: idea de Germán Fernández y Axel (Slack, 2026-12-11) tras el temporal de Paraguay del 8-dic.

## Conclusión

Se puede hacer. Empezar por avisar a cada finca cuando entra en un aviso oficial; después, avisar de que la tormenta se acerca con rayos detectados por satélite. No basar la alerta en el pronóstico de un modelo.

## Prueba con el temporal del 8-dic (Asunción)

DMH midió rachas de 101 km/h (estación Silvio Pettirossi).

| Fuente | Qué habría dicho |
|---|---|
| Aviso oficial DMH (CAP), emitido el 7-dic a las 15:25 | Tormentas desde el 8-dic a las 15:00, ráfagas en torno a 90 km/h; uno de los polígonos del 7-dic cubre Asunción |
| Rayos GOES-19 | Actividad fuerte a menos de 100 km desde las 15:40, a menos de 50 km desde las 17:20, máximo a menos de 20 km entre las 18:20 y las 19:00 |
| Modelos (Open-Meteo: ECMWF, ICON, GFS), 8-dic 12:00 a 9-dic 06:00 | Ráfaga máxima de 24, 28 y 44 km/h: no lo vieron |

Límites de la prueba: es un solo caso, no mide falsas alarmas. No he confirmado la hora de las rachas máximas (la prensa habla de la noche). Los rayos se muestrearon 1 de cada 3 ficheros. El aviso especial de DMH del 8-dic a las 13:09, citado por la prensa, no aparece en el feed CAP.

## Fuentes

| Fuente | Cubre | Uso comercial | Probado |
|---|---|---|---|
| [DMH Paraguay, CAP](https://cap-sources.s3.amazonaws.com/py-dmh-es/rss.xml) | PY, polígonos | Sin licencia explícita (política WMO «core»); confirmar | Sí, 2 avisos vigentes |
| [SMN Argentina, CAP](https://ssl.smn.gob.ar/CAP/AR.php) y [corto plazo](https://ssl.smn.gob.ar/feeds/CAP/avisocortoplazo/rss_acpCAP.xml) | AR | CC BY 4.0 | Responde; sin avisos vigentes, falta probar con uno real |
| [INMET Brasil](https://apiprevmet3.inmet.gov.br/avisos/rss) | BR | Citando la fuente | Responde |
| Uruguay, Chile, Venezuela | | | Sin mirar |
| Rayos GOES-19 GLM (`noaa-goes19` en AWS) | América | Datos públicos de NOAA; confirmar en el registro de AWS | Sí |
| [Open-Meteo](https://open-meteo.com/en/pricing) | Global | El plan gratuito no lo permite | Sí |
| [RainViewer (radar)](https://www.rainviewer.com/api.html) | Donde hay radar | Solo personal y educativo según sus condiciones | No |

## Fincas (snapshot LATAM exportado, 28 fincas: AR 17, PY 5, UY 4, CL 1, VE 1)

A 2026-12-11, 4 de las 5 fincas de Paraguay están dentro de un aviso vigente de DMH.

## Plan propuesto

1. **Aviso oficial por finca.** Leer los CAP, cruzar polígono con finca y notificar. Reutiliza el snapshot y la geometría de la app de incendios.
2. **«Tormenta acercándose».** Rayos a menos de X km. El umbral se decide midiendo aciertos y falsas alarmas en al menos un mes de datos.
3. **Con posiciones GPS (más adelante).** Decir al ganadero qué animales están en la zona afectada.

Las fases 1 y 2 necesitan un proceso que corra cada pocos minutos y envíe avisos; Streamlit Community Cloud no sirve para eso.

## Pendiente de decidir

- Canal del aviso: notificación en la App CowPro, Telegram, correo o panel.
- Qué países primero (propuesta: Paraguay y Argentina).

## Aparte

La app de incendios usa el Open-Meteo gratuito. Si se ofrece a clientes, sus condiciones piden plan de pago.
