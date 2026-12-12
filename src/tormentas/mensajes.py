"""Mensajes cortos de cada aviso, al estilo de la alerta de incendios: que pasa, donde esta, hacia
donde va y cuando llega. Sin recomendaciones."""
import pandas as pd

from ..config import CARDINAL_ES
from ..geo_utils import bearing_deg, bearing_to_cardinal, haversine_km
from ..mercado import formatear_local
from . import cap

MIN_DESTELLOS = 3


def _card(grados) -> str:
    return CARDINAL_ES[bearing_to_cardinal(grados)] if grados is not None and pd.notna(grados) else "—"


def _frase_aviso(av_f: pd.DataFrame, zona: str) -> str | None:
    if av_f is None or av_f.empty:
        return None
    a = av_f.sort_values("nivel_oficial", ascending=False).iloc[0]
    sev = cap.SEVERIDAD_ES.get(a["severidad"], "").lower()
    cuando = (f"hasta las {formatear_local(a['fin'], zona, '%H:%M')}" if a["activo"]
              else f"desde las {formatear_local(a['inicio'], zona, '%d/%m %H:%M')}")
    return f"Aviso oficial de {a['fuente']}: {str(a['evento']).capitalize()} ({sev}), {cuando} (hora local)."


def mensaje_tormenta(f, ev, av_f: pd.DataFrame, zona: str) -> str:
    partes = []
    if ev["sobre_finca"]:
        partes.append(f"Tormenta sobre la finca ahora mismo: {ev['destellos_25km']} rayos a menos de 25 km en la última media hora.")
    elif pd.notna(ev["eta_min"]) and pd.notna(ev["celda_lat"]):
        dist = haversine_km(float(f["lat"]), float(f["lon"]), ev["celda_lat"], ev["celda_lon"])
        desde = _card(bearing_deg(float(f["lat"]), float(f["lon"]), ev["celda_lat"], ev["celda_lon"]))
        partes.append(f"Tormenta aproximándose desde el {desde} (a unos {dist:.0f} km), avanzando hacia el {_card(ev['rumbo_celda'])} "
                      f"a ~{ev['vel_celda_kmh']:.0f} km/h. Llegada estimada en ~{int(ev['eta_min'])} min (orientativo).")
    elif ev["destellos_100km"] >= MIN_DESTELLOS:
        partes.append(f"Actividad eléctrica a menos de 100 km hacia el {_card_txt(ev['rumbo_actividad'])} "
                      f"({ev['destellos_100km']} rayos en 30 min), sin trayectoria clara hacia la finca.")
    frase = _frase_aviso(av_f, zona)
    if frase:
        partes.append(frase)
    return " ".join(partes) or "Sin actividad relevante."


def _card_txt(sigla) -> str:
    return CARDINAL_ES.get(sigla, sigla) if sigla else "—"


def mensaje_inundacion(ev, av_f: pd.DataFrame, zona: str) -> str:
    partes = []
    if ev.get("lluvia_disponible"):
        if ev["ll_pasada_72"] >= 30:
            partes.append(f"Han caído {ev['ll_pasada_72']:.0f} mm en las últimas 72 h.")
        if ev["ll_prevista_24"] >= 10:
            partes.append(f"Se prevén {ev['ll_prevista_24']:.0f} mm en las próximas 24 h ({ev['ll_prevista_72']:.0f} mm en 72 h).")
    if ev.get("caudal_disponible") and pd.notna(ev.get("ratio_caudal")) and ev["q_mediana"] >= 5 and ev["ratio_caudal"] >= 1.5:
        partes.append(f"El caudal del río más cercano podría llegar a {ev['ratio_caudal']:.1f} veces lo normal hacia el {ev['dia_pico']:%d/%m}.")
    frase = _frase_aviso(av_f, zona)
    if frase:
        partes.append(frase)
    return " ".join(partes) or "Sin riesgo relevante de inundación."
