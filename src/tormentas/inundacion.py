"""Riesgo de inundacion por finca: lluvia ya caida y prevista (Open-Meteo), caudal del rio mas
cercano frente a lo normal (GloFAS via Open-Meteo Flood API, malla de 5 km) y avisos oficiales de
lluvia o inundacion. Orientativo: ni el modelo de lluvia ni la malla de caudal ven el detalle de
una finca concreta, y el plan gratuito de Open-Meteo no permite uso comercial.

Reglas (primera propuesta, por validar):
- Lluvia ya caida en 72 h: >= 50 mm 1/3, >= 100 mm 2/3, >= 150 mm 3/3.
- Lluvia prevista en 24 h: >= 30 mm 1/3, >= 60 mm 2/3, >= 100 mm 3/3.
- Ya caida 72 h + prevista 24 h (suelo saturado): >= 70 mm 1/3, >= 120 mm 2/3, >= 200 mm 3/3.
- Caudal previsto (7 dias) frente a la mediana de los ultimos 30 dias, solo si es un rio de verdad
  (mediana >= 5 m3/s; en arroyos pequenos la malla de 5 km exagera las proporciones):
  >= 2 veces 1/3, >= 3 veces 2/3, >= 5 veces 3/3.
- Aviso oficial de lluvia o inundacion que cubre la finca: Extrema 3/3, Severa 2/3, resto 1/3.
La finca toma el nivel mas alto."""
import json
import time
import urllib.parse
import urllib.request

import pandas as pd

from .cap import SEVERIDAD_ES  # noqa: F401 (se reexporta para la app)
from .riesgo import NIVEL_TXT, avisos_de_finca

UA = {"User-Agent": "cowpro-alerta-tormentas/0.1"}
PELIGROS_INUNDACION = ("Inundación", "Lluvia")


def _get(url: str, timeout: int = 40) -> bytes:
    return urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=timeout).read()


def caudales_fincas(puntos: list[tuple[float, float]]) -> list[dict]:
    """Por punto: caudal actual, mediana de 30 dias, maximo previsto y serie diaria (m3/s)."""
    salida: list[dict] = [{"disponible": False} for _ in puntos]
    for ini in range(0, len(puntos), 50):
        trozo = puntos[ini:ini + 50]
        url = ("https://flood-api.open-meteo.com/v1/flood?" + urllib.parse.urlencode({
            "latitude": ",".join(f"{la:.3f}" for la, _ in trozo), "longitude": ",".join(f"{lo:.3f}" for _, lo in trozo),
            "daily": "river_discharge", "past_days": 30, "forecast_days": 7}))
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
            try:
                d = pd.DataFrame({"dia": pd.to_datetime(r["daily"]["time"]), "q": r["daily"]["river_discharge"]}).dropna()
                hoy = pd.Timestamp.now().normalize()
                pasado, futuro = d[d["dia"] <= hoy], d[d["dia"] > hoy]
                if len(pasado) < 10 or futuro.empty:
                    continue
                mediana = float(pasado["q"].median())
                pico = futuro.loc[futuro["q"].idxmax()]
                salida[ini + i] = {
                    "disponible": True, "q_actual": float(pasado["q"].iloc[-1]), "q_mediana": mediana,
                    "q_pico": float(pico["q"]), "dia_pico": pico["dia"],
                    "ratio": float(pico["q"]) / mediana if mediana > 0 else None, "serie": d}
            except Exception:
                continue
    return salida


def lluvia_acumulada(df: pd.DataFrame | None) -> dict:
    if df is None or df.empty:
        return {"lluvia_disponible": False}
    ahora = pd.Timestamp.now(tz="UTC").floor("h")
    ll = df.set_index("hora")["lluvia_mm"].fillna(0)
    pas = lambda h: float(ll[(ll.index > ahora - pd.Timedelta(hours=h)) & (ll.index <= ahora)].sum())
    fut = lambda h: float(ll[(ll.index > ahora) & (ll.index <= ahora + pd.Timedelta(hours=h))].sum())
    return {"lluvia_disponible": True, "ll_pasada_24": pas(24), "ll_pasada_72": pas(72),
            "ll_prevista_24": fut(24), "ll_prevista_48": fut(48), "ll_prevista_72": fut(72)}


def _escala(v, cortes) -> int:
    return sum(v >= c for c in cortes)


def evaluar(ranchos, avisos: pd.DataFrame, pronosticos: list, caudales: list) -> pd.DataFrame:
    filas = []
    for i, (_, f) in enumerate(ranchos.iterrows()):
        av = avisos_de_finca(f, avisos)
        if len(av):
            av = av[av["peligro"].isin(PELIGROS_INUNDACION)]
        n_of = int(av["nivel_oficial"].max()) if len(av) else -1
        nivel_oficial = 0 if n_of < 0 else {3: 3, 2: 2}.get(n_of, 1)
        ll = lluvia_acumulada(pronosticos[i] if i < len(pronosticos) else None)
        n_lluvia = 0
        if ll["lluvia_disponible"]:
            n_lluvia = max(_escala(ll["ll_pasada_72"], (50, 100, 150)), _escala(ll["ll_prevista_24"], (30, 60, 100)),
                           _escala(ll["ll_pasada_72"] + ll["ll_prevista_24"], (70, 120, 200)))
        c = caudales[i] if i < len(caudales) else {"disponible": False}
        n_caudal = 0
        if c.get("disponible") and c["ratio"] and c["q_mediana"] >= 5 and c["q_pico"] >= 10:
            n_caudal = _escala(c["ratio"], (2, 3, 5))
        nivel = max(nivel_oficial, n_lluvia, n_caudal)
        motivos = [t for t, n in (("aviso oficial", nivel_oficial), ("lluvia", n_lluvia), ("caudal del río", n_caudal)) if n]
        filas.append({
            "ranch_id": f["ranch_id"], "risk_level_inund": NIVEL_TXT[nivel], "nivel_inund": nivel,
            "nivel_oficial_inund": nivel_oficial, "n_avisos_inund": len(av),
            "avisos_inund_idx": list(av.index) if len(av) else [], "motivos_inund": ", ".join(motivos),
            "q_actual": c.get("q_actual"), "q_mediana": c.get("q_mediana"), "q_pico": c.get("q_pico"),
            "ratio_caudal": c.get("ratio"), "dia_pico": c.get("dia_pico"), "caudal_disponible": bool(c.get("disponible")), **ll})
    return pd.DataFrame(filas)
