import math
import time

import pandas as pd
import requests

# reintentos ante fallos transitorios de red/API - un informe para cliente no deberia quedarse
# sin datos meteorologicos por un timeout puntual de Open-Meteo, que en la practica ocurre de vez
# en cuando (servicio gratuito, sin SLA). Backoff exponencial (2s, 4s) en vez de una espera fija:
# un 429 (limite de peticiones) es mas frecuente de lo que parece en Streamlit Community Cloud,
# porque las IPs de salida se comparten entre TODAS las apps gratuitas del servicio - el limite lo
# puede agotar otra app ajena a esta, no necesariamente un uso excesivo propio.
_INTENTOS = 3
_ESPERA_INICIAL_S = 2.0

# cache en memoria del proceso (no Streamlit) para no volver a pedir el mismo punto (o uno casi
# identico) a Open-Meteo si se generan varios informes seguidos para la misma zona - reduce
# justo el escenario que mas fácilmente dispara un 429. Clave a 2 decimales (~1 km de radio, de
# sobra para meteorologia) y TTL corto: el dato en si ya es "reciente hasta la ultima hora
# completa", no tiene sentido cachearlo mas alla de eso.
_CACHE_TTL_S = 600
_cache = {}


def obtener_meteo_reciente(lat: float, lon: float, horas: int = 6,
                           zona_horaria: str = "Europe/Madrid") -> pd.DataFrame:
    """Viento (direccion/velocidad/rafaga) + temperatura/humedad de las ultimas `horas` horas
    completas, via la API forecast de Open-Meteo (sin API key) con `past_days` - mismo patron
    que thi_ganaderias/src/weather.py:obtener_temp_humedad_horaria_reciente, sin depender de BD
    ni credenciales, por lo que funciona igual en el despliegue publico que en local. Humedad
    baja + viento fuerte es el combo que mas favorece la propagacion de un incendio, de ahi
    pedir ambos datos en la misma llamada para el informe.

    `direccion_grados` es de donde viene el viento (convencion meteorologica estandar: 0=N,
    90=E...) - para saber hacia donde SOPLA (y por tanto hacia donde empuja el fuego) hay que
    sumarle 180 grados.
    """
    clave_cache = (round(lat, 2), round(lon, 2), horas, zona_horaria)
    ahora = time.monotonic()
    en_cache = _cache.get(clave_cache)
    if en_cache is not None and ahora - en_cache[0] < _CACHE_TTL_S:
        return en_cache[1]

    error = None
    espera = _ESPERA_INICIAL_S
    r = None
    for intento in range(_INTENTOS):
        try:
            r = requests.get(
                "https://api.open-meteo.com/v1/forecast",
                params={
                    "latitude": lat,
                    "longitude": lon,
                    "hourly": "winddirection_10m,windspeed_10m,wind_gusts_10m,temperature_2m,relative_humidity_2m,precipitation",
                    # escalado con `horas` (redondeado a dias enteros, minimo 1) - con past_days
                    # fijo en 1, pedir horas=72 solo podia devolver como mucho ~24-48h reales
                    # (desde la medianoche de "ayer" hasta ahora), nunca 72h completas
                    "past_days": min(max(math.ceil(horas / 24), 1), 92),
                    "forecast_days": 1,
                    "timezone": zona_horaria,
                },
                timeout=20,
            )
            if r.status_code == 429 and intento < _INTENTOS - 1:
                # Open-Meteo a veces indica cuanto esperar en la propia respuesta; si no,
                # backoff exponencial (2s, 4s) en vez de la espera fija de antes
                time.sleep(float(r.headers.get("Retry-After", espera)))
                espera *= 2
                continue
            r.raise_for_status()
            break
        except requests.exceptions.RequestException as e:
            error = e
            if intento < _INTENTOS - 1:
                time.sleep(espera)
                espera *= 2
    else:
        raise error

    cuerpo = r.json()
    if "hourly" not in cuerpo:
        # Open-Meteo puede responder 200 OK con un error de negocio en el cuerpo (parametros
        # invalidos, limite de peticiones superado...) en vez de un status HTTP de error - eso
        # no lo detecta raise_for_status() y sin esto se propagaria como un KeyError generico,
        # dificil de distinguir de un fallo de red real al mirar los logs
        raise ValueError(f"Open-Meteo respondio sin datos horarios: {cuerpo.get('reason', cuerpo)}")
    hourly = cuerpo["hourly"]
    df = pd.DataFrame(hourly).rename(columns={
        "time": "fecha_hora",
        "winddirection_10m": "direccion_grados",
        "windspeed_10m": "velocidad_kmh",
        "wind_gusts_10m": "rafaga_kmh",
        "temperature_2m": "temp_c",
        "relative_humidity_2m": "humedad_pct",
        "precipitation": "precipitacion_mm",
    })
    df["fecha_hora"] = pd.to_datetime(df["fecha_hora"])
    # "ahora" en hora LOCAL DE MADRID explicitamente (no en la zona horaria del sistema donde
    # corre el proceso) - Open-Meteo devuelve fecha_hora como hora local de Madrid sin tz
    # adjunta (se pidio timezone=Europe/Madrid), y un servidor desplegado (Streamlit Cloud,
    # normalmente en UTC) tiene una hora de sistema distinta a la de Madrid: comparar
    # directamente contra pd.Timestamp.now() sin fijar la zona desalineaba el filtro y podia
    # devolver un DataFrame vacio (o con las horas mas recientes de menos) segun la zona horaria
    # del servidor, no de la ubicacion real de la finca.
    ahora_madrid = pd.Timestamp.now(tz=zona_horaria).tz_localize(None).floor("h")
    df = df[df["fecha_hora"] <= ahora_madrid].tail(horas).reset_index(drop=True)
    _cache[clave_cache] = (ahora, df)
    return df
