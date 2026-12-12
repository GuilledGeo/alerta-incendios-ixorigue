"""Entrada de la webapp de LATAM: `streamlit run app_latam.py`. Una sola app con dos visores:
Incendios (app.py en modo MERCADO=LATAM, ver src/mercado.py) y Tormentas e inundaciones
(app_tormentas.py). Cada visor muestra arriba un selector para pasar al otro."""
import os

os.environ["MERCADO"] = "LATAM"
os.environ.setdefault("RANCHOS_DATA_SOURCE", "snapshot")
os.environ["APP_UNIFICADA"] = "1"

import streamlit as st

st.set_page_config(page_title="Alertas LATAM — CowPro", layout="wide", initial_sidebar_state="collapsed")
st.navigation(
    [st.Page("app.py", title="Incendios", default=True, url_path="incendios"),
     st.Page("app_tormentas.py", title="Tormentas e inundaciones", url_path="tormentas")],
    position="hidden",
).run()
