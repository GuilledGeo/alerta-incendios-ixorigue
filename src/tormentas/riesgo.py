"""Cruza fincas, avisos oficiales, rayos, trayectoria de celdas y pronostico en un nivel de riesgo
por finca, con los mismos tres niveles que la alerta de incendios (3/3, 2/3, 1/3).

Reglas (orientativas, por afinar con datos de varios meses):
- Aviso oficial que cubre la finca: Extrema = 3/3, Severa = 2/3, Moderada o menor = 1/3.
- Rayos (>= 3 destellos en 30 min): a <= 25 km = 3/3, a <= 50 km = 2/3, a <= 100 km = 1/3.
- Celda de tormenta que llegara a la finca en <= 60 min: 2/3 (3/3 si ya esta encima).
- Pronostico (solo contexto): 1/3 si da rachas >= 70 km/h o >= 20 mm/h en 24 h, o tormenta con CAPE >= 2500 y probabilidad >= 70 %.
- Aviso oficial ya en vigor + rayos a <= 50 km: sube un nivel (confirmacion cruzada).
La finca toma el nivel mas alto."""
import unicodedata

import pandas as pd
from shapely.geometry import Point

from ..geo_utils import bearing_deg, bearing_to_cardinal
from .meteo import nivel_pronostico, resumen_pronostico
from .rayos import destellos_cerca, llegada_a

MIN_DESTELLOS = 3
NIVEL_TXT = {3: "3/3", 2: "2/3", 1: "1/3", 0: None}


def _sin_acentos(t) -> str:
    return "".join(c for c in unicodedata.normalize("NFD", str(t or "").lower()) if unicodedata.category(c) != "Mn")


def avisos_de_finca(finca, avisos: pd.DataFrame) -> pd.DataFrame:
    """Avisos que cubren la finca: por poligono; si el aviso no trae geometria, por el nombre de la
    region de la finca dentro del texto del area (marcado como 'por texto', menos fiable)."""
    if avisos is None or avisos.empty:
        return avisos if avisos is not None else pd.DataFrame()
    geom = finca.geometry
    punto = Point(finca["lon"], finca["lat"])
    sub = avisos[avisos["pais"] == finca["pais_codigo"]]
    if sub.empty:
        return sub.assign(cobertura=[])
    con_geo = sub["geometry"].notna()
    ok_geo = sub.loc[con_geo, "geometry"].apply(lambda g: g.intersects(geom) or g.contains(punto))
    out = [sub.loc[con_geo][ok_geo.to_numpy()].assign(cobertura="polígono")]
    region = _sin_acentos(finca.get("region"))
    if region and len(region) > 3:
        sin_geo = sub[~con_geo]
        if not sin_geo.empty:
            ok = sin_geo["areas"].apply(lambda a: region in _sin_acentos(a))
            out.append(sin_geo[ok.to_numpy()].assign(cobertura="por texto"))
    return pd.concat(out) if out else sub.iloc[0:0]


def evaluar(ranchos, avisos: pd.DataFrame, rayos: pd.DataFrame, celdas: list[dict],
            pronosticos: list, estaciones=None) -> pd.DataFrame:
    filas = []
    for i, (_, f) in enumerate(ranchos.iterrows()):
        lat, lon = float(f["lat"]), float(f["lon"])
        av = avisos_de_finca(f, avisos)
        n_oficial = int(av["nivel_oficial"].max()) if len(av) else -1
        nivel_oficial = 0 if n_oficial < 0 else {3: 3, 2: 2}.get(n_oficial, 1)
        activo = bool(len(av) and av["activo"].any())

        c30 = destellos_cerca(rayos, lat, lon, 30, 100)
        radios = {r: int((c30["dist_km"] <= r).sum()) if len(c30) else 0 for r in (10, 25, 50, 100)}
        nivel_rayos = 3 if radios[25] >= MIN_DESTELLOS else 2 if radios[50] >= MIN_DESTELLOS else 1 if radios[100] >= MIN_DESTELLOS else 0
        c60 = destellos_cerca(rayos, lat, lon, 60, 100)
        mas_cercano = float(c30["dist_km"].min()) if len(c30) else None
        # rumbo hacia donde esta la actividad (media de destellos a <=100 km de los ultimos 30 min)
        rumbo_txt = None
        if len(c30) >= MIN_DESTELLOS:
            rumbo_txt = bearing_to_cardinal(bearing_deg(lat, lon, float(c30["lat"].mean()), float(c30["lon"].mean())))

        llegada = llegada_a(celdas, lat, lon)
        nivel_celda = 0
        if llegada:
            nivel_celda = 3 if llegada["sobre"] else 2 if llegada["minutos"] <= 60 else 1

        pron = resumen_pronostico(pronosticos[i] if i < len(pronosticos) else None)
        nivel_pron = nivel_pronostico(pron)

        nivel = max(nivel_oficial, nivel_rayos, nivel_celda, nivel_pron)
        if activo and nivel_oficial >= 1 and radios[50] >= MIN_DESTELLOS:
            nivel = min(max(nivel, nivel_oficial + 1), 3)

        motivos = []
        if nivel_oficial:
            motivos.append("aviso oficial")
        if nivel_rayos:
            motivos.append("rayos")
        if nivel_celda:
            motivos.append("célula en camino" if not (llegada and llegada["sobre"]) else "tormenta encima")
        if nivel_pron:
            motivos.append("pronóstico")

        filas.append({
            "ranch_id": f["ranch_id"], "risk_level": NIVEL_TXT[nivel], "nivel": nivel,
            "nivel_oficial": nivel_oficial, "n_avisos": len(av), "avisos_idx": list(av.index) if len(av) else [],
            "aviso_activo": activo, "destellos_10km": radios[10], "destellos_25km": radios[25],
            "destellos_50km": radios[50], "destellos_100km": radios[100], "destellos_60min_100km": int(len(c60)),
            "rayo_mas_cercano_km": mas_cercano, "rumbo_actividad": rumbo_txt,
            "eta_min": llegada["minutos"] if llegada else None, "sobre_finca": bool(llegada and llegada["sobre"]),
            "vel_celda_kmh": llegada["celda"]["vel_kmh"] if llegada else None,
            "rumbo_celda": llegada["celda"]["rumbo"] if llegada else None,
            "celda_lat": llegada["celda"]["lat"] if llegada else None, "celda_lon": llegada["celda"]["lon"] if llegada else None,
            "motivos": ", ".join(motivos), **{f"pron_{k}": v for k, v in pron.items()},
        })
    res = pd.DataFrame(filas)
    return res
