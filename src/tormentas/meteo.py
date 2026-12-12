"""Meteorologia de apoyo: pronostico por finca (Open-Meteo, una sola llamada para todas) y
observaciones reales de las estaciones automaticas de Paraguay (DMH).

OJO: el plan gratuito de Open-Meteo no permite uso comercial. Vale para este prototipo; para
ofrecerlo a clientes hace falta su plan de pago. Y los modelos NO vieron el temporal del 8-dic-2026
en Asuncion (ver docs/investigacion_tormentas.md): el pronostico solo sirve de contexto, nunca
como unica fuente de una alerta."""
import json
import math
import time
import urllib.parse
import urllib.request

import numpy as np
import pandas as pd

UA = {"User-Agent": "cowpro-alerta-tormentas/0.1"}
VARIABLES = "precipitation,precipitation_probability,weather_code,cape,wind_gusts_10m,temperature_2m"


def _get(url: str, timeout: int = 30) -> bytes:
    return urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=timeout).read()


def pronostico_fincas(puntos: list[tuple[float, float]]) -> list[pd.DataFrame | None]:
    """Una tabla horaria (UTC, 3 dias atras y 4 adelante) por punto, o None si falla."""
    if not puntos:
        return []
    salida: list[pd.DataFrame | None] = [None] * len(puntos)
    for ini in range(0, len(puntos), 50):
        trozo = puntos[ini:ini + 50]
        url = ("https://api.open-meteo.com/v1/forecast?"
               + urllib.parse.urlencode({
                   "latitude": ",".join(f"{la:.3f}" for la, _ in trozo),
                   "longitude": ",".join(f"{lo:.3f}" for _, lo in trozo),
                   "hourly": VARIABLES, "past_days": 3, "forecast_days": 4, "timezone": "UTC"}))
        cuerpo, espera = None, 2.0
        for _ in range(3):
            try:
                cuerpo = json.loads(_get(url))
                break
            except Exception:
                time.sleep(espera)
                espera *= 2
        if cuerpo is None:
            continue
        for i, r in enumerate(cuerpo if isinstance(cuerpo, list) else [cuerpo]):
            if "hourly" not in r:
                continue
            df = pd.DataFrame(r["hourly"]).rename(columns={
                "time": "hora", "precipitation": "lluvia_mm", "precipitation_probability": "prob_lluvia",
                "weather_code": "codigo", "cape": "cape", "wind_gusts_10m": "racha_kmh", "temperature_2m": "temp_c"})
            df["hora"] = pd.to_datetime(df["hora"], utc=True)
            salida[ini + i] = df
    return salida


def resumen_pronostico(df: pd.DataFrame | None, horas: int = 24) -> dict:
    if df is None or df.empty:
        return {"disponible": False}
    ahora = pd.Timestamp.now(tz="UTC")
    f = df[(df["hora"] >= ahora.floor("h")) & (df["hora"] < ahora.floor("h") + pd.Timedelta(hours=horas))]
    if f.empty:
        return {"disponible": False}
    i_racha = f["racha_kmh"].idxmax()
    return {
        "disponible": True,
        "racha_max": float(f["racha_kmh"].max()), "hora_racha": f.loc[i_racha, "hora"],
        "lluvia_total": float(f["lluvia_mm"].sum()), "lluvia_max_h": float(f["lluvia_mm"].max()),
        "cape_max": float(f["cape"].max()), "prob_max": float(f["prob_lluvia"].max()),
        "tormenta_modelo": bool((f["codigo"] >= 95).any()),
    }


def nivel_pronostico(r: dict) -> int:
    """0 o 1: el pronostico solo puede poner 'vigilancia' (los modelos fallan con la convectiva)."""
    if not r.get("disponible"):
        return 0
    if r["racha_max"] >= 70 or r["lluvia_max_h"] >= 20:
        return 1
    if r["tormenta_modelo"] and r["cape_max"] >= 2500 and r["prob_max"] >= 70:
        return 1
    return 0


def estaciones_paraguay() -> pd.DataFrame:
    """Observaciones de las estaciones automaticas de la DMH (se actualizan cada ~10 min). Solo las
    de la ultima hora."""
    try:
        d = json.loads(_get("https://www.meteorologia.gov.py/emas/data.json"))
    except Exception:
        return pd.DataFrame()
    filas, ahora = [], pd.Timestamp.now(tz="UTC")
    for cod, v in d.get("estaciones", {}).items():
        o, m = v.get("ultima_observacion") or {}, v.get("metadatos") or {}
        try:
            hora = pd.Timestamp(o["fecha"]["utc"])
        except Exception:
            continue
        if (ahora - hora) > pd.Timedelta(hours=1) or m.get("latitud") is None:
            continue
        g = lambda k: (o.get(k) or {}).get("valor")
        viento = g("velocidad_viento")
        filas.append({"estacion": m.get("nombre") or cod, "ciudad": m.get("ciudad"), "lat": m["latitud"], "lon": m["longitud"],
                      "hora": hora, "temp_c": g("temperatura_aire"), "lluvia_mm": g("precipitacion"),
                      "viento_kmh": None if viento is None else viento * 3.6})
    return pd.DataFrame(filas)


def estacion_cercana(est: pd.DataFrame, lat: float, lon: float, max_km: float = 60):
    if est is None or est.empty:
        return None
    d = 111.2 * np.hypot(est["lat"] - lat, (est["lon"] - lon) * math.cos(math.radians(lat)))
    i = d.idxmin()
    return None if d[i] > max_km else {**est.loc[i].to_dict(), "dist_km": float(d[i])}
