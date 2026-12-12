"""Rayos en casi tiempo real: GLM (Geostationary Lightning Mapper) del satelite GOES-19, datos
abiertos de NOAA en AWS (bucket noaa-goes19, sin clave). Un fichero cada 20 s, unos 20-60 s de
retraso. Cada fichero se baja una vez y se guarda recortado a las zonas de las fincas.

Tambien agrupa los destellos en celdas de tormenta, estima su movimiento comparando los ultimos 30
minutos con los 30 anteriores y calcula si una finca queda en su trayectoria."""
import io
import math
import re
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path

import numpy as np
import pandas as pd

from ..geo_utils import RADIO_TIERRA_KM, bearing_deg, bearing_to_cardinal

CACHE_DIR = Path(__file__).resolve().parents[2] / "data" / "cache_tormentas" / "glm"
BUCKET = "https://noaa-goes19.s3.amazonaws.com/"
UA = {"User-Agent": "cowpro-alerta-tormentas/0.1"}
MARGEN_GRADOS = 2.5  # ~280 km alrededor de cada grupo de fincas


def _get(url: str, timeout: int = 40) -> bytes:
    return urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=timeout).read()


def cajas_rayos(ranchos) -> list[tuple]:
    """Una caja (oeste, sur, este, norte) por pais de fincas, con margen."""
    cajas = []
    for _, g in ranchos.groupby("pais_codigo"):
        b = g.total_bounds
        cajas.append((b[0] - MARGEN_GRADOS, b[1] - MARGEN_GRADOS, b[2] + MARGEN_GRADOS, b[3] + MARGEN_GRADOS))
    return cajas


def _hora_de(key: str) -> datetime:
    m = re.search(r"_s(\d{4})(\d{3})(\d{2})(\d{2})(\d{2})", key)
    anio, dia, h, mi, s = map(int, m.groups())
    return datetime(anio, 1, 1, h, mi, s, tzinfo=timezone.utc) + timedelta(days=dia - 1)


def _listar(inicio: datetime, fin: datetime) -> list[str]:
    claves, t = [], inicio.replace(minute=0, second=0, microsecond=0)
    while t <= fin:
        prefijo = f"GLM-L2-LCFA/{t:%Y}/{t.timetuple().tm_yday:03d}/{t:%H}/"
        token = None
        while True:
            url = f"{BUCKET}?list-type=2&prefix={prefijo}&max-keys=1000" + (f"&continuation-token={urllib.parse.quote(token)}" if token else "")
            x = _get(url).decode("utf8", "replace")
            claves += re.findall(r"<Key>([^<]+)</Key>", x)
            m = re.search(r"<NextContinuationToken>([^<]+)</NextContinuationToken>", x)
            token = m.group(1) if m else None
            if not token:
                break
        t += timedelta(hours=1)
    return [k for k in claves if inicio <= _hora_de(k) <= fin]


def _extraer(raw: bytes, cajas) -> np.ndarray:
    import h5py
    with h5py.File(io.BytesIO(raw), "r") as f:
        def v(nombre):
            d = f[nombre]
            a = d[()]
            if d.attrs.get("_Unsigned", b"") in (b"true", "true"):
                a = a.astype(a.dtype.str.replace("i", "u"))
            return a * float(np.ravel(d.attrs.get("scale_factor", 1))[0]) + float(np.ravel(d.attrs.get("add_offset", 0))[0])
        lat, lon = v("flash_lat"), v("flash_lon")
        calidad = f["flash_quality_flag"][()] if "flash_quality_flag" in f else np.zeros_like(lat)
    ok = (calidad == 0) & np.isfinite(lat) & np.isfinite(lon)
    dentro = np.zeros_like(ok)
    for o, s, e, n in cajas:
        dentro |= (lon >= o) & (lon <= e) & (lat >= s) & (lat <= n)
    ok &= dentro
    return np.column_stack([lat[ok], lon[ok]]).astype("float32")


def _fichero(key: str, cajas) -> tuple[str, np.ndarray | None]:
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    f = CACHE_DIR / (Path(key).stem + ".npy")
    if f.exists():
        return key, np.load(f)
    for _ in range(2):
        try:
            a = _extraer(_get(BUCKET + key), cajas)
            np.save(f, a)
            return key, a
        except Exception:
            continue
    return key, None


def cargar_rayos(cajas, minutos: int = 120) -> tuple[pd.DataFrame, dict]:
    """(destellos de los ultimos `minutos` en las cajas, estado). Columnas: hora (UTC), lat, lon.
    Los ficheros GLM tienen huecos de vez en cuando: un hueco es 'sin dato', no 'sin rayos'."""
    ahora = datetime.now(timezone.utc)
    inicio = ahora - timedelta(minutes=minutos)
    estado = {"ok": False, "error": None, "ficheros": 0, "fallidos": 0, "ultimo": None, "retraso_s": None}
    try:
        claves = _listar(inicio, ahora)
    except Exception as e:
        estado["error"] = f"{type(e).__name__}: {str(e)[:80]}"
        return pd.DataFrame(columns=["hora", "lat", "lon"]), estado
    filas = []
    with ThreadPoolExecutor(12) as ex:
        for key, a in ex.map(lambda k: _fichero(k, cajas), claves):
            if a is None:
                estado["fallidos"] += 1
                continue
            if len(a):
                filas.append(pd.DataFrame({"hora": _hora_de(key), "lat": a[:, 0], "lon": a[:, 1]}))
    estado["ficheros"] = len(claves) - estado["fallidos"]
    if claves:
        ultimo = max(_hora_de(k) for k in claves)
        estado["ultimo"] = ultimo
        estado["retraso_s"] = int((ahora - ultimo).total_seconds())
    estado["ok"] = estado["ficheros"] > 0
    # limpieza de cache antigua (>6 h)
    limite = ahora - timedelta(hours=6)
    for f in CACHE_DIR.glob("*.npy"):
        try:
            if _hora_de(f.name) < limite:
                f.unlink()
        except Exception:
            pass
    df = pd.concat(filas, ignore_index=True) if filas else pd.DataFrame(columns=["hora", "lat", "lon"])
    df["hora"] = pd.to_datetime(df["hora"], utc=True)
    return df, estado


# ------------------------------- celdas de tormenta -------------------------------

def _km_este_norte(lat0, lon0, lat, lon):
    return ((lon - lon0) * 111.2 * math.cos(math.radians(lat0)), (lat - lat0) * 111.2)


def _agrupar(df: pd.DataFrame, eps_km: float = 15.0, min_destellos: int = 8) -> list[dict]:
    from sklearn.cluster import DBSCAN
    if len(df) < min_destellos:
        return []
    X = np.radians(df[["lat", "lon"]].to_numpy())
    etiquetas = DBSCAN(eps=eps_km / RADIO_TIERRA_KM, min_samples=min_destellos, metric="haversine").fit_predict(X)
    celdas = []
    for e in sorted(set(etiquetas) - {-1}):
        p = df[etiquetas == e]
        lat0, lon0 = float(p["lat"].mean()), float(p["lon"].mean())
        xs, ys = _km_este_norte(lat0, lon0, p["lat"].to_numpy(), p["lon"].to_numpy())
        radio = float(np.percentile(np.hypot(xs, ys), 90))
        celdas.append({"lat": lat0, "lon": lon0, "n": int(len(p)), "radio_km": max(radio, 5.0),
                       "puntos": p[["lat", "lon"]].to_numpy()})
    return celdas


def celdas_con_movimiento(rayos: pd.DataFrame) -> list[dict]:
    """Celdas de los ultimos 30 min; si hay una celda de los 30 min anteriores a menos de 60 km se
    estima velocidad y rumbo (orientativo: los rayos siguen a la tormenta, no son la tormenta)."""
    if rayos.empty:
        return []
    ahora = pd.Timestamp.now(tz="UTC")
    actual = rayos[rayos["hora"] > ahora - pd.Timedelta(minutes=30)]
    previo = rayos[(rayos["hora"] <= ahora - pd.Timedelta(minutes=30)) & (rayos["hora"] > ahora - pd.Timedelta(minutes=60))]
    celdas, antes = _agrupar(actual), _agrupar(previo)
    for c in celdas:
        c.update({"vel_kmh": None, "rumbo": None, "vx": None, "vy": None})
        if not antes:
            continue
        dist = [(math.hypot(*_km_este_norte(c["lat"], c["lon"], a["lat"], a["lon"])), a) for a in antes]
        d, a = min(dist, key=lambda t: t[0])
        if d <= 60:
            dx, dy = _km_este_norte(a["lat"], a["lon"], c["lat"], c["lon"])
            c["vx"], c["vy"] = dx / 0.5, dy / 0.5  # km/h, 30 min entre ventanas
            c["vel_kmh"] = math.hypot(c["vx"], c["vy"])
            c["rumbo"] = (math.degrees(math.atan2(dx, dy)) + 360) % 360
            if c["vel_kmh"] > 90:  # emparejamiento dudoso (las tormentas rara vez superan 90 km/h)
                c.update({"vel_kmh": None, "rumbo": None, "vx": None, "vy": None})
    return celdas


def llegada_a(celdas: list[dict], lat: float, lon: float) -> dict | None:
    """La celda que mas pronto alcanzara la finca (o ya esta encima), o None."""
    mejor = None
    for c in celdas:
        rx, ry = _km_este_norte(c["lat"], c["lon"], lat, lon)
        dist = math.hypot(rx, ry)
        if dist <= c["radio_km"] + 10:
            return {"minutos": 0, "dist_km": dist, "celda": c, "sobre": True}
        if c["vel_kmh"] is None or c["vel_kmh"] < 5:
            continue
        v2 = c["vx"] ** 2 + c["vy"] ** 2
        t = (rx * c["vx"] + ry * c["vy"]) / v2  # horas hasta el punto mas cercano
        if t <= 0 or t > 3:
            continue
        fallo = math.hypot(rx - c["vx"] * t, ry - c["vy"] * t)
        if fallo <= c["radio_km"] + 15:
            cand = {"minutos": max(int(round(t * 60 - c["radio_km"] / c["vel_kmh"] * 60)), 1), "dist_km": dist,
                    "celda": c, "sobre": False}
            if mejor is None or cand["minutos"] < mejor["minutos"]:
                mejor = cand
    return mejor


def destellos_cerca(rayos: pd.DataFrame, lat: float, lon: float, minutos: int, radio_km: float) -> pd.DataFrame:
    if rayos.empty:
        return rayos
    ahora = pd.Timestamp.now(tz="UTC")
    r = rayos[rayos["hora"] > ahora - pd.Timedelta(minutes=minutos)]
    if r.empty:
        return r
    d = 111.2 * np.hypot(r["lat"] - lat, (r["lon"] - lon) * math.cos(math.radians(lat)))
    return r[d <= radio_km].assign(dist_km=d[d <= radio_km])
