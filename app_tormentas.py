"""Alerta de tormentas LATAM (prototipo): `streamlit run app_tormentas.py`.
Misma dinamica que la alerta de incendios (mapa + ranking de fincas + informe), con avisos
oficiales de los servicios meteorologicos, rayos de GOES-19 casi en tiempo real, trayectoria de las
celdas de tormenta, imagen de nubes y pronostico. Ver docs/investigacion_tormentas.md."""
import os
import sys
from datetime import datetime, timezone
from pathlib import Path

os.environ.setdefault("MERCADO", "LATAM")
os.environ.setdefault("RANCHOS_DATA_SOURCE", "snapshot")
sys.path.insert(0, str(Path(__file__).resolve().parent))

try:  # misma correccion que app.py: la PROJ de PostgreSQL choca con la de rasterio/geopandas
    import importlib.util
    _spec = importlib.util.find_spec("rasterio")
    _proj = Path(_spec.origin).resolve().parent / "proj_data" if _spec else None
    if _proj and _proj.exists():
        os.environ["PROJ_LIB"] = str(_proj)
        os.environ["PROJ_DATA"] = str(_proj)
except ImportError:
    pass

import base64
import math

import folium
import pandas as pd
import plotly.graph_objects as go
import streamlit as st
import streamlit.components.v1 as components
from plotly.subplots import make_subplots
from shapely.geometry import MultiPoint
from shapely.ops import unary_union
from streamlit_folium import st_folium

import cowpro_marca

cowpro_marca.aplicar()

from src.mercado import formatear_local, zona_de
from src.ranches import obtener_ranchos_es
from src.tormentas import cap, inundacion, meteo, rayos as ray, riesgo, satelite
from src.tormentas.informe import generar_pdf_inundacion, generar_pdf_tormenta
from src.tormentas.mensajes import mensaje_inundacion, mensaje_tormenta

UNIFICADA = bool(os.environ.get("APP_UNIFICADA"))  # app_latam.py reúne incendios y tormentas e inundaciones
if not UNIFICADA:
    st.set_page_config(page_title="Alerta de tormentas e inundaciones LATAM — CowPro", layout="wide", initial_sidebar_state="collapsed")
cowpro_marca.streamlit()

_LOGO = Path(__file__).resolve().parent / "logo_cowpro.png"
LOGO_B64 = base64.b64encode(_LOGO.read_bytes()).decode("ascii") if _LOGO.exists() else None

RISK_BADGE = {"3/3": ("#D20707", "#FFFFFF", "RIESGO MÁXIMO"), "2/3": ("#F4C210", "#303030", "RIESGO ALTO"),
              "1/3": ("#2C8DED", "#FFFFFF", "VIGILANCIA")}
ORDEN = {"3/3": 0, "2/3": 1, "1/3": 2}
COLOR_NIVEL_OFICIAL = {3: "#D20707", 2: "#F4C210", 1: "#2C8DED", 0: "#2C8DED"}
COLOR_EDAD = [(10, "#D20707", "≤10 min"), (30, "#F4C210", "10-30 min"), (60, "#2C8DED", "30-60 min")]
MAP_HEIGHT = 640

st.markdown("""
<style>
    #MainMenu, footer, header[data-testid="stHeader"] {visibility: hidden; height: 0;}
    .block-container {padding-top: 0.6rem; padding-bottom: 0.6rem; max-width: 1600px;}
    section[data-testid="stSidebar"] {display: none;}
    .ix-hero {background-color:#375218; border-radius: 12px; padding: 12px 24px; color: #fff; display: flex;
        align-items: baseline; gap: 16px; flex-wrap: wrap;}
    .ix-hero h1 {margin: 0; font-size: 1.5rem; font-weight: 700; letter-spacing: -0.01em; color:#fff; padding:0;}
    .ix-hero h1 span {color:#E3FF7E;}
    .ix-hero p {margin: 0; opacity: 0.9; font-size: .875rem; color:#fff;}
    .ix-hero-logo {margin-left: auto; align-self: center; background: #fff; border-radius: 8px; padding: 4px 8px; line-height: 0;}
    .ix-hero-logo img {height: 32px; display: block;}
    .ix-toolbar {background-color: #F8F8F8; border: 1px solid #D2D4D4; border-radius: 8px; padding: 8px 16px 0 16px; margin: 8px 0;}
    div[data-testid="stMetric"] {background-color: #F8F8F8; border: 1px solid #D2D4D4; border-radius: 8px; padding: 8px 16px;}
    div[data-testid="stMetric"] label {font-size: .875rem; color:#606060;}
    div[data-testid="stMetricValue"] {font-size: 1.25rem; font-variant-numeric: tabular-nums;}
    .ix-section-title {font-size: 1.25rem; font-weight: 600; margin: 8px 0;}
    .ix-badge {display: inline-block; padding: 2px 8px; border-radius: 999px; font-size: .75rem; font-weight: 600; letter-spacing: 0.02em;}
    div[data-testid="stExpander"] {border: 1px solid #D2D4D4; border-radius: 8px;}
    div[data-testid="stExpander"] summary {font-size: .875rem; padding: 8px 16px;}
    .ix-legend {color:#606060; font-size: .75rem; margin-bottom: 8px;}
    div[data-testid="stColumn"]:has(> div .ix-map-sticky-anchor) {position: sticky; top: 0.6rem; align-self: flex-start;}
</style>
""", unsafe_allow_html=True)

# ============================== DATOS ==============================


@st.cache_data(ttl=1800, show_spinner="Cargando fincas...")
def _fincas():
    return obtener_ranchos_es()


@st.cache_data(ttl=300, show_spinner="Leyendo los avisos oficiales de los servicios meteorológicos...")
def _avisos():
    return cap.cargar_avisos()


@st.cache_data(ttl=120, show_spinner="Descargando rayos de GOES-19...")
def _rayos(cajas, minutos):
    return ray.cargar_rayos(list(cajas), minutos)


@st.cache_data(ttl=900, show_spinner="Pidiendo el pronóstico de cada finca...")
def _pronosticos(puntos):
    return meteo.pronostico_fincas(list(puntos))


@st.cache_data(ttl=300)
def _estaciones_py():
    return meteo.estaciones_paraguay()


@st.cache_data(ttl=600)
def _imagen_ir():
    return satelite.ultima_imagen_ir()


@st.cache_data(ttl=3600, show_spinner="Leyendo el caudal de los ríos (GloFAS)...")
def _caudales(puntos):
    return inundacion.caudales_fincas(list(puntos))


@st.cache_data(ttl=1800)
def _imagen_lluvia():
    return satelite.ultima_imagen_lluvia()


def _nivel_txt(nivel_oficial: int) -> str:
    return {3: "Extrema", 2: "Severa", 1: "Moderada", 0: "Menor"}.get(nivel_oficial, "—")


def _badge(nivel) -> str:
    if nivel not in RISK_BADGE:
        return ""
    fondo, texto, etiqueta = RISK_BADGE[nivel]
    return f'<span class="ix-badge" style="background:{fondo};color:{texto}">{etiqueta}</span>'


def _caja_mensaje(texto: str, nivel) -> None:
    """Mensaje de la finca en una caja gris suave con borde del color del nivel de riesgo."""
    borde = RISK_BADGE.get(nivel, ("#D2D4D4",))[0]
    st.markdown(f'<div style="background:#F8F8F8;border:1px solid {borde};border-radius:8px;padding:16px;color:#303030;font-size:16px">{texto}</div>',
                unsafe_allow_html=True)


# ============================== CARGA ==============================

with st.spinner("Conectando con todas las fuentes..."):
    ranchos = _fincas()
    avisos, estado_cap = _avisos()
    cajas = tuple(tuple(float(x) for x in c) for c in ray.cajas_rayos(ranchos))
    rayos, estado_rayos = _rayos(cajas, 90)
    pron = _pronosticos(tuple(zip(ranchos["lat"].round(3), ranchos["lon"].round(3))))
    estaciones = _estaciones_py()
    t_ir = _imagen_ir()
    celdas = ray.celdas_con_movimiento(rayos)
    evaluacion = riesgo.evaluar(ranchos, avisos, rayos, celdas, pron).set_index("ranch_id")
    caudales = _caudales(tuple(zip(ranchos["lat"].round(3), ranchos["lon"].round(3))))
    t_lluvia = _imagen_lluvia()
    eval_inund = inundacion.evaluar(ranchos, avisos, pron, caudales).set_index("ranch_id")

ahora_utc = datetime.now(timezone.utc)

# ============================== CABECERA Y FILTROS ==============================

if UNIFICADA:
    _n1, _n2, _ = st.columns([1, 1.6, 6])
    _n1.page_link("app.py", label="Incendios")
    _n2.page_link("app_tormentas.py", label="Tormentas e inundaciones")

logo_html = f'<div class="ix-hero-logo"><img src="data:image/png;base64,{LOGO_B64}"></div>' if LOGO_B64 else ""
st.markdown(
    f'<div class="ix-hero"><h1>Alerta de <span>tormentas e inundaciones</span> LATAM</h1>'
    f'<p>Avisos oficiales, rayos de GOES-19, lluvia y caudal de los ríos sobre tus fincas · prototipo</p>{logo_html}</div>',
    unsafe_allow_html=True,
)

if "foco_ranch_id" not in st.session_state:
    st.session_state["foco_ranch_id"] = None

modo = st.segmented_control("Visor", ["Tormentas", "Inundaciones"], default="Tormentas", key="modo_visor", label_visibility="collapsed") or "Tormentas"
INUND = modo == "Inundaciones"
COL_NIVEL = "risk_level_inund" if INUND else "risk_level"
EVAL = eval_inund if INUND else evaluacion

st.markdown('<div class="ix-toolbar">', unsafe_allow_html=True)
f1, f2, f3, f4, f5 = st.columns([1.4, 1.4, 1.4, 1.2, 1.2])
with f1:
    paises_sel = st.multiselect("País", sorted(ranchos["pais"].unique()), default=[])
with f2:
    texto = st.text_input("Buscar finca o cliente", "")
with f3:
    niveles = st.multiselect("Nivel de riesgo", ["3/3", "2/3", "1/3"], default=["3/3", "2/3", "1/3"])
with f4:
    ver_ir = ver_est = ver_lluvia = False
    if INUND:
        ver_lluvia = st.checkbox("Lluvia (satélite NASA IMERG)", value=True)
    else:
        ver_ir = st.checkbox("Nubes (infrarrojo GOES-19)", value=True)
        ver_est = st.checkbox("Estaciones DMH Paraguay", value=False)
with f5:
    if st.button("Actualizar ahora", width="stretch"):
        st.cache_data.clear()
        st.rerun()
    auto = st.checkbox("Recargar cada 5 min", value=False)
st.markdown("</div>", unsafe_allow_html=True)
if auto:
    components.html("<script>setTimeout(function(){window.parent.location.reload()},300000)</script>", height=0)

ranchos_pais = ranchos[ranchos["pais"].isin(paises_sel)] if paises_sel else ranchos
filtrados = ranchos_pais
if texto:
    t = texto.strip().lower()
    filtrados = filtrados[filtrados["ranch_name"].str.lower().str.contains(t, na=False)
                          | filtrados["customer_name"].str.lower().str.contains(t, na=False)]
codigos_pais = set(ranchos_pais["pais_codigo"])
avisos_pais = avisos[avisos["pais"].isin(codigos_pais)] if len(avisos) else avisos
if INUND and len(avisos_pais):
    avisos_pais = avisos_pais[avisos_pais["peligro"].isin(inundacion.PELIGROS_INUNDACION)]

# ============================== MAPA ==============================


def _capa_destellos(m, rayos_df, minutos=60):
    if rayos_df.empty:
        return
    r = rayos_df[rayos_df["hora"] > pd.Timestamp.now(tz="UTC") - pd.Timedelta(minutes=minutos)].copy()
    if r.empty:
        return
    edad = (pd.Timestamp.now(tz="UTC") - r["hora"]).dt.total_seconds() / 60
    r["color"] = pd.cut(edad, [-1, 10, 30, 61], labels=[c for _, c, _ in COLOR_EDAD]).astype(str)
    r["la"], r["lo"] = r["lat"].round(2), r["lon"].round(2)  # ~1 km: un punto por celdilla y color
    r = r.drop_duplicates(["la", "lo", "color"]).tail(6000)
    feats = [{"type": "Feature", "geometry": {"type": "Point", "coordinates": [float(a.lon), float(a.lat)]},
              "properties": {"c": a.color}} for a in r.itertuples()]
    folium.GeoJson({"type": "FeatureCollection", "features": feats}, name="Rayos (última hora)",
                   marker=folium.CircleMarker(radius=2.5, weight=0, fill=True, fill_opacity=0.9),
                   style_function=lambda f: {"fillColor": f["properties"]["c"], "color": f["properties"]["c"]}).add_to(m)


def _capa_celdas(m, celdas_):
    g = folium.FeatureGroup(name="Células y trayectoria")
    for c in celdas_:
        pts = MultiPoint([(lon, lat) for lat, lon in c["puntos"]]).convex_hull.buffer(0.05)
        info = f"Célula con {c['n']} destellos (30 min)"
        if c["vel_kmh"]:
            info += f" · va hacia el {_rumbo_txt(c['rumbo'])} a ~{c['vel_kmh']:.0f} km/h"
        folium.GeoJson(pts.__geo_interface__, tooltip=info,
                       style_function=lambda f: {"color": "#303030", "weight": 1.5, "fillColor": "#D20707", "fillOpacity": 0.12}).add_to(g)
        if c["vel_kmh"]:
            fin = (c["lat"] + c["vy"] / 111.2, c["lon"] + c["vx"] / (111.2 * max(math.cos(math.radians(c["lat"])), 0.2)))
            folium.PolyLine([[c["lat"], c["lon"]], list(fin)], color="#303030", weight=2, dash_array="6 6",
                            tooltip="Posición estimada dentro de 1 h (orientativa)").add_to(g)
            folium.CircleMarker(fin, radius=4, color="#303030", fill=True, fill_color="#303030").add_to(g)
    g.add_to(m)


def _rumbo_txt(rumbo) -> str:
    from src.geo_utils import bearing_to_cardinal
    from src.config import CARDINAL_ES
    return CARDINAL_ES[bearing_to_cardinal(rumbo)] if rumbo is not None else "—"


def _capa_avisos(m, avisos_df):
    if avisos_df is None or avisos_df.empty:
        return
    g = folium.FeatureGroup(name="Avisos oficiales")
    sub = avisos_df[avisos_df["geometry"].notna()]
    for (pais, nivel), grupo in sub.groupby(["pais", "nivel_oficial"]):
        geom = unary_union(list(grupo["geometry"]))
        color = COLOR_NIVEL_OFICIAL[int(nivel)]
        peligros = ", ".join(sorted(grupo["peligro"].unique()))
        folium.GeoJson(geom.__geo_interface__,
                       tooltip=f"{len(grupo)} aviso(s) · {_nivel_txt(int(nivel))} · {peligros} · {grupo['fuente'].iloc[0]}",
                       style_function=lambda f, c=color: {"color": c, "weight": 1.5, "fillColor": c, "fillOpacity": 0.18}).add_to(g)
    g.add_to(m)


def _capas_base(m, mini=False):
    folium.TileLayer("Esri.WorldImagery", name="Satélite").add_to(m)
    if INUND:
        if (ver_lluvia or mini) and t_lluvia:
            folium.TileLayer(satelite.url_tiles_lluvia(t_lluvia), attr="NASA GIBS · IMERG", name=f"Lluvia {t_lluvia:%H:%M} UTC",
                             overlay=True, opacity=0.7, max_native_zoom=6, max_zoom=14).add_to(m)
    elif (ver_ir or mini) and t_ir:
        folium.TileLayer(satelite.url_tiles(t_ir), attr="NASA GIBS · NOAA GOES-19", name=f"Nubes IR {t_ir:%H:%M} UTC",
                         overlay=True, opacity=0.55, max_native_zoom=6, max_zoom=14).add_to(m)


def _color_tip(r):
    """Color y texto del punto de una finca segun el visor activo."""
    ev = EVAL.loc[r["ranch_id"]]
    nivel = ev[COL_NIVEL]
    color = RISK_BADGE[nivel][0] if nivel in RISK_BADGE else "#8E8E8E"
    tip = f"{r['ranch_name']} — {r['customer_name']}<br>{r['pais']} · " + (RISK_BADGE[nivel][2] if nivel in RISK_BADGE else "sin riesgo")
    if INUND:
        if ev["motivos_inund"]:
            tip += f"<br>{ev['motivos_inund']}"
        if ev.get("lluvia_disponible"):
            tip += f"<br>Lluvia 72 h: {ev['ll_pasada_72']:.0f} mm · prevista 24 h: {ev['ll_prevista_24']:.0f} mm"
    else:
        eta = "encima" if ev["sobre_finca"] else (f"llega en ~{int(ev['eta_min'])} min" if pd.notna(ev["eta_min"]) else None)
        if ev["motivos"]:
            tip += f"<br>{ev['motivos']}" + (f" · {eta}" if eta else "")
    return color, tip


def _mapa(ranchos_df, resaltar=None, centro=None, zoom=5):
    m = folium.Map(location=centro, zoom_start=zoom, tiles="CartoDB positron")
    _capas_base(m)
    _capa_avisos(m, avisos_pais)
    if not INUND:
        _capa_destellos(m, rayos)
        _capa_celdas(m, celdas)
        if ver_est and not estaciones.empty:
            g = folium.FeatureGroup(name="Estaciones DMH")
            for e in estaciones.itertuples():
                folium.CircleMarker([e.lat, e.lon], radius=4, color="#606060", fill=True, fill_color="#FFFFFF", fill_opacity=1,
                                    tooltip=f"{e.estacion}: viento {e.viento_kmh or 0:.0f} km/h · lluvia {e.lluvia_mm or 0} mm · {e.temp_c}°C").add_to(g)
            g.add_to(m)
    gf = folium.FeatureGroup(name="Fincas")
    for _, r in ranchos_df.iterrows():
        color, tip = _color_tip(r)
        sel = resaltar and r["ranch_id"] in resaltar
        folium.GeoJson(r["geometry"].__geo_interface__,
                       style_function=lambda f, c=color: {"color": c, "weight": 2, "fillColor": c, "fillOpacity": 0.3}).add_to(gf)
        folium.CircleMarker([r["lat"], r["lon"]], radius=9 if sel else 7, color="#FFFFFF" if not sel else "#303030", weight=2,
                            fill=True, fill_color=color, fill_opacity=1, tooltip=tip).add_to(gf)
    gf.add_to(m)
    folium.LayerControl(collapsed=True).add_to(m)
    return m


ph_kpis = st.container()
col_mapa, col_panel = st.columns([1.1, 1])

with col_mapa:
    st.markdown('<div class="ix-map-sticky-anchor"></div>', unsafe_allow_html=True)
    foco_id = st.session_state["foco_ranch_id"]
    c_t, c_q = st.columns([5, 1.3])
    with c_t:
        sub = f"Mapa de fincas — {len(filtrados)} / {len(ranchos)}"
        st.markdown(f'<div class="ix-section-title">{sub}</div>', unsafe_allow_html=True)
    with c_q:
        if foco_id is not None and st.button("Quitar foco", width="stretch"):
            st.session_state["foco_ranch_id"] = None
            st.rerun()
    if INUND:
        st.markdown('<p class="ix-legend">Recuadros: avisos oficiales de lluvia e inundación (rojo extrema, amarillo severa, azul moderada) &nbsp;·&nbsp; '
                    'Capa de lluvia: NASA IMERG, cada 30 min con unas 5 h de retraso &nbsp;·&nbsp; Puntos: nivel de riesgo de cada finca</p>', unsafe_allow_html=True)
    else:
        leyenda = " &nbsp;·&nbsp; ".join(f'<span style="color:{c}">●</span> {t}' for _, c, t in COLOR_EDAD)
        st.markdown(f'<p class="ix-legend">Rayos por antigüedad: {leyenda} &nbsp;·&nbsp; Recuadros: avisos oficiales (rojo extrema, amarillo severa, azul moderada) '
                    f'&nbsp;·&nbsp; Línea discontinua: dónde estará la célula en 1 h (orientativo)</p>', unsafe_allow_html=True)
    if foco_id is not None and foco_id in set(ranchos["ranch_id"]):
        f = ranchos[ranchos["ranch_id"] == foco_id].iloc[0]
        m = _mapa(ranchos, resaltar={foco_id}, centro=[f["lat"], f["lon"]], zoom=9)
    elif filtrados.empty:
        st.warning("Ninguna finca coincide con los filtros.")
        m = None
    else:
        m = _mapa(ranchos_pais, centro=[filtrados["lat"].mean(), filtrados["lon"].mean()], zoom=5)
        minx, miny, maxx, maxy = filtrados.total_bounds
        m.fit_bounds([[miny, minx], [maxy, maxx]], padding=(40, 40))
    if m is not None:
        st_folium(m, width=None, height=MAP_HEIGHT, returned_objects=[], key="mapa_general")

# ============================== KPIs ==============================

with ph_kpis:
    ev_pais = EVAL.loc[EVAL.index.isin(ranchos_pais["ranch_id"])]
    n_max, n_alto, n_vig = (int((ev_pais[COL_NIVEL] == n).sum()) for n in ("3/3", "2/3", "1/3"))
    retraso = estado_rayos.get("retraso_s")
    _snap = f" · fincas: snapshot del {pd.to_datetime(ranchos['snapshot_exportado_en'].iloc[0]):%Y-%m-%d %H:%M}" if "snapshot_exportado_en" in ranchos.columns else ""
    if INUND:
        st.caption(f"Lluvia satélite de las {t_lluvia:%H:%M} UTC · {len(ranchos_pais)} fincas, {ranchos_pais['customer_name'].nunique()} clientes{_snap}" if t_lluvia
                   else f"{len(ranchos_pais)} fincas{_snap}")
    else:
        st.caption(f"Rayos hasta hace {retraso if retraso is not None else '—'} s · {len(ranchos_pais)} fincas, "
                   f"{ranchos_pais['customer_name'].nunique()} clientes{_snap}")
    k1, k2, k3, k4 = st.columns(4)
    k1.metric("Clientes activos", ranchos_pais["customer_name"].nunique())
    k2.metric("Fincas activas", len(ranchos_pais))
    k3.metric("Avisos oficiales vigentes", len(avisos_pais),
              help="Avisos vigentes en los países seleccionados (CAP de cada servicio meteorológico)." + (" Solo de lluvia o inundación." if INUND else ""))
    k4.metric("Fincas dentro de un aviso", int((ev_pais["n_avisos_inund" if INUND else "n_avisos"] > 0).sum()))
    k5, k6, k7, k8 = st.columns(4)
    if INUND:
        ll = ev_pais[ev_pais["lluvia_disponible"].fillna(False).astype(bool)] if "lluvia_disponible" in ev_pais else ev_pais.iloc[0:0]
        k5.metric("Lluvia 72 h (máx.)", f"{ll['ll_pasada_72'].max():.0f} mm" if len(ll) else "—", help="Máximo entre las fincas seleccionadas.")
        k6.metric("Prevista 24 h (máx.)", f"{ll['ll_prevista_24'].max():.0f} mm" if len(ll) else "—", help="Máximo entre las fincas seleccionadas.")
    else:
        rayos_60 = rayos[(rayos["hora"] > pd.Timestamp.now(tz="UTC") - pd.Timedelta(minutes=60))] if len(rayos) else rayos
        celdas_pais = [c for c in celdas if any(
            (ranchos_pais["lat"] - c["lat"]).abs().lt(3) & (ranchos_pais["lon"] - c["lon"]).abs().lt(3))]
        k5.metric("Rayos última hora", f"{len(rayos_60):,}".replace(",", "."), help="Destellos GOES-19 en las zonas de las fincas (no todo el país).")
        k6.metric("Células de tormenta", len(celdas_pais))
    k7.metric("Riesgo máximo / alto", f"{n_max} / {n_alto}")
    k8.metric("Vigilancia", n_vig)


# ============================== PANEL DERECHO ==============================


def _mini_mapa(f, ev, av_f):
    m = folium.Map(location=[f["lat"], f["lon"]], zoom_start=8, tiles="CartoDB positron")
    folium.TileLayer("Esri.WorldImagery", name="Satélite").add_to(m)
    if t_ir:
        folium.TileLayer(satelite.url_tiles(t_ir), attr="NASA GIBS · NOAA GOES-19", name="Nubes IR", overlay=True, opacity=0.5,
                         max_native_zoom=6, max_zoom=14).add_to(m)
    for km, color in ((25, "#D20707"), (50, "#F4C210"), (100, "#2C8DED")):
        folium.Circle([f["lat"], f["lon"]], radius=km * 1000, color=color, weight=2, fill=False, tooltip=f"{km} km").add_to(m)
    _capa_avisos(m, av_f if len(av_f) else None)
    _capa_destellos(m, rayos)
    _capa_celdas(m, celdas)
    folium.GeoJson(f["geometry"].__geo_interface__, style_function=lambda x: {"color": "#375218", "weight": 3, "fillColor": "#82A046", "fillOpacity": 0.4}).add_to(m)
    m.fit_bounds([[f["lat"] - 1.0, f["lon"] - 1.0], [f["lat"] + 1.0, f["lon"] + 1.0]])
    return m


def _graficos(f, ev, df_pron):
    zona = zona_de(f)
    fig = make_subplots(rows=2, cols=1, shared_xaxes=False, vertical_spacing=0.18,
                        subplot_titles=("Rayos a menos de 50 y 100 km (cada 10 min)", "Pronóstico: ráfagas, lluvia y CAPE (próximas 48 h)"),
                        specs=[[{}], [{"secondary_y": True}]])
    r = ray.destellos_cerca(rayos, f["lat"], f["lon"], 90, 100)
    if len(r):
        r = r.assign(bloque=r["hora"].dt.floor("10min").dt.tz_convert(zona).dt.tz_localize(None))
        for lim, color, nombre in ((100, "#8E8E8E", "≤100 km"), (50, "#D20707", "≤50 km")):
            c = r[r["dist_km"] <= lim].groupby("bloque").size()
            fig.add_trace(go.Bar(x=c.index, y=c.values, name=nombre, marker_color=color), row=1, col=1)
    fig.update_layout(barmode="overlay")
    if df_pron is not None and not df_pron.empty:
        d = df_pron.assign(h=df_pron["hora"].dt.tz_convert(zona).dt.tz_localize(None))
        d = d[d["hora"] >= pd.Timestamp.now(tz="UTC") - pd.Timedelta(hours=3)].head(48 + 3)
        fig.add_trace(go.Bar(x=d["h"], y=d["lluvia_mm"], name="Lluvia (mm)", marker_color="#2C8DED"), row=2, col=1, secondary_y=False)
        fig.add_trace(go.Scatter(x=d["h"], y=d["racha_kmh"], name="Ráfaga (km/h)", line=dict(color="#375218", width=2)), row=2, col=1, secondary_y=True)
        fig.add_trace(go.Scatter(x=d["h"], y=d["cape"] / 50, name="CAPE (J/kg ÷ 50)", line=dict(color="#82A046", width=2, dash="dot"),
                                 hovertext=[f"CAPE {v:.0f} J/kg" for v in d["cape"]]), row=2, col=1, secondary_y=True)
    fig.update_layout(height=520, margin=dict(l=8, r=8, t=40, b=8), legend=dict(orientation="h", y=-0.12),
                      paper_bgcolor="#FFFFFF", plot_bgcolor="#FFFFFF", font=dict(family="Figtree, sans-serif", size=12, color="#303030"))
    fig.update_xaxes(gridcolor="#E8EAEA")
    fig.update_yaxes(gridcolor="#E8EAEA")
    return fig


def _cardinal(c) -> str:
    from src.config import CARDINAL_ES
    return CARDINAL_ES.get(c, c) if c else "—"


def _mini_mapa_inund(f, av_f):
    m = folium.Map(location=[f["lat"], f["lon"]], zoom_start=8, tiles="CartoDB positron")
    _capas_base(m, mini=True)
    _capa_avisos(m, av_f if len(av_f) else None)
    for km, color in ((25, "#F4C210"), (50, "#2C8DED")):
        folium.Circle([f["lat"], f["lon"]], radius=km * 1000, color=color, weight=2, fill=False, tooltip=f"{km} km").add_to(m)
    folium.GeoJson(f["geometry"].__geo_interface__, style_function=lambda x: {"color": "#375218", "weight": 3, "fillColor": "#82A046", "fillOpacity": 0.4}).add_to(m)
    m.fit_bounds([[f["lat"] - 0.8, f["lon"] - 0.8], [f["lat"] + 0.8, f["lon"] + 0.8]])
    return m


def _graficos_inund(f, ev, df_pron, caudal):
    zona = zona_de(f)
    ahora = pd.Timestamp.now(tz="UTC").floor("h").tz_convert(zona).tz_localize(None)
    fig = make_subplots(rows=2, cols=1, vertical_spacing=0.2, specs=[[{"secondary_y": True}], [{}]],
                        subplot_titles=("Lluvia de los últimos 3 días y de los próximos 4", "Caudal del río más cercano (30 días atrás, 7 adelante)"))
    if df_pron is not None and not df_pron.empty:
        d = df_pron.assign(h=df_pron["hora"].dt.tz_convert(zona).dt.tz_localize(None))
        fig.add_trace(go.Bar(x=d["h"], y=d["lluvia_mm"], name="Lluvia por hora (mm)", marker_color="#2C8DED"), row=1, col=1, secondary_y=False)
        fig.add_trace(go.Scatter(x=d["h"], y=d["lluvia_mm"].fillna(0).cumsum(), name="Acumulada (mm)", line=dict(color="#375218", width=2)),
                      row=1, col=1, secondary_y=True)
        fig.add_shape(type="line", x0=ahora, x1=ahora, y0=0, y1=1, yref="y domain", xref="x", line=dict(color="#303030", dash="dash", width=1.5))
    if caudal and caudal.get("disponible"):
        sr = caudal["serie"]
        fig.add_trace(go.Scatter(x=sr["dia"], y=sr["q"], name="Caudal (m³/s)", line=dict(color="#375218", width=2)), row=2, col=1)
        fig.add_hline(y=caudal["q_mediana"], line=dict(color="#8E8E8E", dash="dash"), row=2, col=1)
    fig.update_layout(height=520, margin=dict(l=8, r=8, t=40, b=8), legend=dict(orientation="h", y=-0.12),
                      paper_bgcolor="#FFFFFF", plot_bgcolor="#FFFFFF", font=dict(family="Figtree, sans-serif", size=12, color="#303030"))
    fig.update_xaxes(gridcolor="#E8EAEA")
    fig.update_yaxes(gridcolor="#E8EAEA")
    return fig


def _ranking_inundaciones():
    rk = ranchos_pais.merge(eval_inund.reset_index(), on="ranch_id")
    rk = rk[rk["risk_level_inund"].isin(niveles)]
    if texto:
        rk = rk[rk["ranch_id"].isin(filtrados["ranch_id"])]
    if rk.empty:
        st.success("Ninguna finca con riesgo de inundación en este momento con los filtros actuales.")
        return
    rk["_o"] = rk["risk_level_inund"].map(ORDEN)
    rk["_ll"] = rk["ll_pasada_72"].fillna(0) + rk["ll_prevista_24"].fillna(0)
    rk = rk.sort_values(["_o", "_ll"], ascending=[True, False]).reset_index(drop=True)
    st.caption(f"{len(rk)} / {len(ranchos_pais)} ganaderías con riesgo de inundación, de más a menos grave y, dentro de cada nivel, con más lluvia (caída + prevista en 24 h) primero.")
    for i, ev in rk.iterrows():
        f = ranchos.loc[ranchos["ranch_id"] == ev["ranch_id"]].iloc[0]
        zona = zona_de(f)
        idx = list(ranchos["ranch_id"]).index(ev["ranch_id"])
        av_f = riesgo.avisos_de_finca(f, avisos) if len(avisos) else avisos.iloc[0:0].assign(cobertura=[])
        if len(av_f):
            av_f = av_f[av_f["peligro"].isin(inundacion.PELIGROS_INUNDACION)]
        etiqueta = f"#{i + 1} · {ev['pais']} · {ev['risk_level_inund']} · {ev['ranch_name']} — {ev['customer_name']}"
        abierto = f"abierto_inund_{ev['ranch_id']}"
        if abierto not in st.session_state:
            st.session_state[abierto] = (i == 0)
        with st.expander(etiqueta, expanded=st.session_state[abierto], key=f"expi_{ev['ranch_id']}"):
            ct, cb = st.columns([4, 1.4])
            with ct:
                tel = ev.get("customer_phone")
                st.markdown(f'{_badge(ev["risk_level_inund"])} &nbsp; <b>{ev["ranch_name"]}</b> &nbsp;·&nbsp; {ev["customer_name"]}'
                            + (f" &nbsp;·&nbsp; {tel}" if pd.notna(tel) and tel else ""), unsafe_allow_html=True)
            with cb:
                if st.button("Centrar mapa general", key=f"focoi_{ev['ranch_id']}", width="stretch"):
                    st.session_state["foco_ranch_id"] = ev["ranch_id"]
                    st.session_state[abierto] = True
                    st.rerun()
            st.write("")
            c1, c2, c3, c4, c5 = st.columns(5)
            c1.metric("Aviso", _nivel_txt(int(ev["nivel_oficial_inund"])) if ev["n_avisos_inund"] else "Sin aviso",
                      help=f"{ev['n_avisos_inund']} aviso(s) de lluvia o inundación que cubren la finca.")
            c2.metric("Lluvia 72 h", f"{ev['ll_pasada_72']:.0f} mm" if ev["lluvia_disponible"] else "—", help="Lluvia caída en las últimas 72 h (modelo Open-Meteo).")
            c3.metric("Prevista 24 h", f"{ev['ll_prevista_24']:.0f} mm" if ev["lluvia_disponible"] else "—", help="Lluvia prevista en las próximas 24 h.")
            c4.metric("Prevista 72 h", f"{ev['ll_prevista_72']:.0f} mm" if ev["lluvia_disponible"] else "—", help="Lluvia prevista en las próximas 72 h.")
            rio = ev["caudal_disponible"] and pd.notna(ev["ratio_caudal"]) and ev["q_mediana"] >= 5
            c5.metric("Caudal río", f"{ev['ratio_caudal']:.1f}×" if rio else "—",
                      help="Caudal máximo previsto en 7 días frente a la mediana de los últimos 30 (GloFAS, malla de 5 km). Solo cuenta en ríos de al menos 5 m³/s de caudal normal.")
            st.markdown(f"**Zona:** {ev.get('zona_nombre') or '—'} &nbsp;·&nbsp; **Tipo de ganadería:** {ev.get('tipo_ganaderia') or '—'} "
                        f"&nbsp;·&nbsp; **País:** {ev['pais']} &nbsp;·&nbsp; **Región:** {ev.get('region') or '—'}", unsafe_allow_html=True)
            _caja_mensaje(mensaje_inundacion(ev, av_f, zona), ev['risk_level_inund'])
            st.caption(f"Motivos del nivel: {ev['motivos_inund'] or '—'}.")
            if len(av_f):
                tabla = pd.DataFrame({
                    "Fuente": av_f["fuente"], "Peligro": av_f["peligro"], "Severidad": av_f["severidad"].map(cap.SEVERIDAD_ES),
                    "Desde": [formatear_local(t, zona, "%d/%m %H:%M") if pd.notna(t) else "—" for t in av_f["inicio"]],
                    "Hasta": [formatear_local(t, zona, "%d/%m %H:%M") for t in av_f["fin"]],
                    "Cobertura": av_f["cobertura"], "Aviso": av_f["url"]})
                st.dataframe(tabla, hide_index=True, width="stretch", column_config={"Aviso": st.column_config.LinkColumn("Aviso", display_text="CAP")})
            b1, b2, b3, b4 = st.columns(4)
            with b1:
                if st.button("Centrar mapa general", key=f"ceni_{ev['ranch_id']}", width="stretch"):
                    st.session_state["foco_ranch_id"] = ev["ranch_id"]
                    st.session_state[abierto] = True
                    st.rerun()
            ks = {k: f"{k}i_{ev['ranch_id']}" for k in ("mapa", "graf")}
            with b2:
                if st.button("Mini-mapa de lluvia", key=f"bmi_{ev['ranch_id']}", width="stretch"):
                    st.session_state[ks["mapa"]] = True
                    st.session_state[abierto] = True
            with b3:
                if st.button("Lluvia y caudal", key=f"bgi_{ev['ranch_id']}", width="stretch"):
                    st.session_state[ks["graf"]] = True
                    st.session_state[abierto] = True
            with b4:
                if st.button("Preparar informe PDF", key=f"bpi_{ev['ranch_id']}", width="stretch"):
                    with st.spinner("Generando informe..."):
                        try:
                            c = caudales[idx]
                            st.session_state[f"pdfi_{ev['ranch_id']}"] = generar_pdf_inundacion(
                                f, ev, av_f, pron[idx], c.get("serie") if c.get("disponible") else None, t_lluvia)
                        except Exception as e:
                            st.error(f"No se pudo generar el informe: {type(e).__name__}: {e}")
                    st.session_state[abierto] = True
            if st.session_state.get(ks["mapa"]):
                st_folium(_mini_mapa_inund(f, av_f), width=None, height=420, returned_objects=[], key=f"mmi_{ev['ranch_id']}")
            if st.session_state.get(ks["graf"]):
                st.plotly_chart(_graficos_inund(f, ev, pron[idx], caudales[idx]), width="stretch", key=f"gri_{ev['ranch_id']}")
            pdf = st.session_state.get(f"pdfi_{ev['ranch_id']}")
            if pdf:
                st.download_button("Descargar informe PDF", pdf, file_name=f"inundacion_{ev['ranch_name']}_{ahora_utc:%Y%m%d_%H%M}.pdf".replace(" ", "_"),
                                   mime="application/pdf", key=f"dli_{ev['ranch_id']}")


with col_panel:
    tab_rank, tab_avisos, tab_fuentes, tab_lista = st.tabs(["Ranking de riesgo", "Avisos oficiales", "Fuentes conectadas", "Lista de ganaderías"])

    with tab_rank:
        if INUND:
            _ranking_inundaciones()
        else:
            rk = ranchos_pais.merge(evaluacion.reset_index(), on="ranch_id")
            rk = rk[rk["risk_level"].isin(niveles)]
            if texto:
                rk = rk[rk["ranch_id"].isin(filtrados["ranch_id"])]
            if rk.empty:
                st.success("Ninguna finca con riesgo de tormenta en este momento con los filtros actuales.")
            else:
                rk["_o"] = rk["risk_level"].map(ORDEN)
                rk["_eta"] = rk["eta_min"].fillna(999)
                rk = rk.sort_values(["_o", "_eta", "destellos_25km"], ascending=[True, True, False]).reset_index(drop=True)
                st.caption(f"{len(rk)} / {len(ranchos_pais)} ganaderías con riesgo, de más a menos grave y, dentro de cada nivel, las que tienen la tormenta más cerca en el tiempo primero.")
                for i, ev in rk.iterrows():
                    f = ranchos.loc[ranchos["ranch_id"] == ev["ranch_id"]].iloc[0]
                    av_f = riesgo.avisos_de_finca(f, avisos) if ev["n_avisos"] and len(avisos) else avisos.iloc[0:0].assign(cobertura=[])
                    eta_txt = "encima" if ev["sobre_finca"] else (f"llega en ~{int(ev['eta_min'])} min" if pd.notna(ev["eta_min"]) else "")
                    etiqueta = f"#{i + 1} · {ev['pais']} · {ev['risk_level']}" + (f" · {eta_txt}" if eta_txt else "") + f" · {ev['ranch_name']} — {ev['customer_name']}"
                    abierto = f"abierto_{ev['ranch_id']}"
                    if abierto not in st.session_state:
                        st.session_state[abierto] = (i == 0)
                    with st.expander(etiqueta, expanded=st.session_state[abierto], key=f"exp_{ev['ranch_id']}"):
                        ct, cb = st.columns([4, 1.4])
                        with ct:
                            tel = ev.get("customer_phone")
                            st.markdown(f'{_badge(ev["risk_level"])} &nbsp; <b>{ev["ranch_name"]}</b> &nbsp;·&nbsp; {ev["customer_name"]}'
                                        + (f" &nbsp;·&nbsp; {tel}" if pd.notna(tel) and tel else ""), unsafe_allow_html=True)
                        with cb:
                            if st.button("Centrar mapa general", key=f"foco_{ev['ranch_id']}", width="stretch"):
                                st.session_state["foco_ranch_id"] = ev["ranch_id"]
                                st.session_state[abierto] = True
                                st.rerun()
                        st.write("")
                        c1, c2, c3, c4, c5 = st.columns(5)
                        c1.metric("Aviso", _nivel_txt(int(ev["nivel_oficial"])) if ev["n_avisos"] else "Sin aviso",
                                  help=f"{ev['n_avisos']} aviso(s) vigentes que cubren la finca.")
                        c2.metric("Rayos", ev["destellos_25km"], help="Destellos GOES-19 a menos de 25 km en los últimos 30 min.")
                        c3.metric("Más cerca", f"{ev['rayo_mas_cercano_km']:.0f} km" if pd.notna(ev["rayo_mas_cercano_km"]) else "—", help="Distancia al rayo más cercano en los últimos 30 min.")
                        c4.metric("Célula", "Encima" if ev["sobre_finca"] else (f"~{int(ev['eta_min'])} min" if pd.notna(ev["eta_min"]) else "—"),
                                  help="Tiempo estimado hasta que la célula de tormenta llegue a la finca, según su movimiento en la última hora (orientativo).")
                        c5.metric("Ráfaga", f"{ev['pron_racha_max']:.0f} km/h" if ev["pron_disponible"] else "—",
                                  help="Ráfaga máxima prevista en 24 h (modelo Open-Meteo). Solo es contexto: los modelos no vieron el temporal del 8-dic en Asunción.")
                        if pd.notna(ev["vel_celda_kmh"]):
                            st.markdown(f"**Avance de la tormenta:** hacia el {_rumbo_txt(ev['rumbo_celda'])} a ~{ev['vel_celda_kmh']:.0f} km/h "
                                        "(orientativo, a partir del movimiento de los rayos de los últimos 60 min).")
                        st.markdown(f"**Zona:** {ev.get('zona_nombre') or '—'} &nbsp;·&nbsp; **Tipo de ganadería:** {ev.get('tipo_ganaderia') or '—'} "
                                    f"&nbsp;·&nbsp; **País:** {ev['pais']} &nbsp;·&nbsp; **Región:** {ev.get('region') or '—'}", unsafe_allow_html=True)
                        _caja_mensaje(mensaje_tormenta(f, ev, av_f, zona_de(f)), ev['risk_level'])
                        st.caption(f"Motivos del nivel: {ev['motivos'] or '—'}.")
                        if len(av_f):
                            zona = zona_de(f)
                            tabla = pd.DataFrame({
                                "Fuente": av_f["fuente"], "Peligro": av_f["peligro"], "Severidad": av_f["severidad"].map(cap.SEVERIDAD_ES),
                                "Desde": [formatear_local(t, zona, "%d/%m %H:%M") if pd.notna(t) else "—" for t in av_f["inicio"]],
                                "Hasta": [formatear_local(t, zona, "%d/%m %H:%M") for t in av_f["fin"]],
                                "Cobertura": av_f["cobertura"], "Aviso": av_f["url"]})
                            st.dataframe(tabla, hide_index=True, width="stretch", column_config={"Aviso": st.column_config.LinkColumn("Aviso", display_text="CAP")})
                        b1, b2, b3, b4 = st.columns(4)
                        with b1:
                            if st.button("Centrar mapa general", key=f"cen_{ev['ranch_id']}", width="stretch"):
                                st.session_state["foco_ranch_id"] = ev["ranch_id"]
                                st.session_state[abierto] = True
                                st.rerun()
                        ks = {k: f"{k}_{ev['ranch_id']}" for k in ("mapa", "graf")}
                        with b2:
                            if st.button("Mini-mapa de la tormenta", key=f"bm_{ev['ranch_id']}", width="stretch"):
                                st.session_state[ks["mapa"]] = True
                                st.session_state[abierto] = True
                        with b3:
                            if st.button("Rayos y pronóstico", key=f"bg_{ev['ranch_id']}", width="stretch"):
                                st.session_state[ks["graf"]] = True
                                st.session_state[abierto] = True
                        with b4:
                            if st.button("Preparar informe PDF", key=f"bp_{ev['ranch_id']}", width="stretch"):
                                with st.spinner("Generando informe..."):
                                    try:
                                        idx = list(ranchos["ranch_id"]).index(ev["ranch_id"])
                                        st.session_state[f"pdf_{ev['ranch_id']}"] = generar_pdf_tormenta(
                                            f, ev, av_f, rayos, celdas, pron[idx], estado_rayos, t_ir)
                                    except Exception as e:
                                        st.error(f"No se pudo generar el informe: {type(e).__name__}: {e}")
                                st.session_state[abierto] = True
                        if st.session_state.get(ks["mapa"]):
                            st_folium(_mini_mapa(f, ev, av_f), width=None, height=420, returned_objects=[], key=f"mm_{ev['ranch_id']}")
                        if st.session_state.get(ks["graf"]):
                            idx = list(ranchos["ranch_id"]).index(ev["ranch_id"])
                            st.plotly_chart(_graficos(f, ev, pron[idx]), width="stretch", key=f"gr_{ev['ranch_id']}")
                        pdf = st.session_state.get(f"pdf_{ev['ranch_id']}")
                        if pdf:
                            st.download_button("Descargar informe PDF", pdf, file_name=f"tormenta_{ev['ranch_name']}_{ahora_utc:%Y%m%d_%H%M}.pdf".replace(" ", "_"),
                                               mime="application/pdf", key=f"dl_{ev['ranch_id']}")

    with tab_avisos:
        if avisos_pais.empty:
            st.info("Ningún servicio meteorológico tiene ahora un aviso de tormenta vigente en los países seleccionados.")
        else:
            t = avisos_pais.sort_values(["nivel_oficial", "inicio"], ascending=[False, True])
            st.caption(f"{len(t)} avisos vigentes (incluye los que empiezan en las próximas horas). Horas en UTC.")
            st.dataframe(pd.DataFrame({
                "País": t["pais"], "Fuente": t["fuente"], "Peligro": t["peligro"], "Severidad": t["severidad"].map(cap.SEVERIDAD_ES),
                "Desde": t["inicio"].dt.strftime("%d/%m %H:%M"), "Hasta": t["fin"].dt.strftime("%d/%m %H:%M"),
                "Zona": t["areas"].str.slice(0, 110), "Mapa": t["con_geometria"].map({True: "Sí", False: "No"}), "Aviso": t["url"]}),
                hide_index=True, width="stretch", height=MAP_HEIGHT - 60,
                column_config={"Aviso": st.column_config.LinkColumn("Aviso", display_text="CAP")})

    with tab_fuentes:
        st.markdown("**Avisos oficiales (CAP)**")
        e = estado_cap.copy()
        st.dataframe(pd.DataFrame({"País": e["pais"], "Fuente": e["fuente"], "Responde": e["indice_ok"].map({True: "Sí", False: "No"}),
                                   "Avisos en el feed": e["entradas"], "Vigentes de tormenta": e["vigentes_tormenta"],
                                   "Vigentes de otro tipo": e["vigentes_otros"], "Error": e["error"].fillna("")}), hide_index=True, width="stretch")
        st.markdown("**Datos en tiempo casi real**")
        ult = estado_rayos.get("ultimo")
        filas = [
            ("Rayos GOES-19 GLM (NOAA)", "Sí" if estado_rayos["ok"] else "No",
             f"{estado_rayos['ficheros']} ficheros de 20 s en 90 min; último hace {estado_rayos.get('retraso_s', '—')} s; {estado_rayos['fallidos']} fallidos"),
            ("Nubes IR GOES-19 (NASA GIBS)", "Sí" if t_ir else "No", f"imagen de las {t_ir:%H:%M} UTC" if t_ir else "sin imagen reciente"),
            ("Pronóstico Open-Meteo", "Sí" if any(p is not None for p in pron) else "No", f"{sum(p is not None for p in pron)} de {len(pron)} fincas · plan gratuito, no comercial"),
            ("Estaciones DMH Paraguay", "Sí" if not estaciones.empty else "No", f"{len(estaciones)} estaciones con dato de la última hora"),
            ("Caudal de ríos GloFAS (Open-Meteo)", "Sí" if any(c.get("disponible") for c in caudales) else "No",
             f"{sum(bool(c.get('disponible')) for c in caudales)} de {len(caudales)} fincas · plan gratuito, no comercial"),
            ("Lluvia satélite NASA IMERG (GIBS)", "Sí" if t_lluvia else "No", f"imagen de las {t_lluvia:%H:%M} UTC" if t_lluvia else "sin imagen reciente"),
        ]
        st.dataframe(pd.DataFrame(filas, columns=["Fuente", "Responde", "Detalle"]), hide_index=True, width="stretch")
        st.markdown("**Fuera, y por qué**")
        st.markdown(
            "- Bolivia, Perú y Venezuela (Alert Hub de la OMM): el feed solo trae avisos de ejemplo de 2015.\n"
            "- Radar RainViewer: sus condiciones solo permiten uso personal y educativo.\n"
            "- Rayos de Blitzortung: licencia no comercial.\n"
            "- Imagen GeoColor de GOES: sin imagen reciente en GIBS en las pruebas.")
        st.caption("Límites: el rayo mide actividad eléctrica, no granizo ni viento; la trayectoria es una extrapolación de 1 h; el pronóstico no vio el temporal del 8-dic; "
                   "el caudal viene de una malla de 5 km y solo vale en ríos de cierto tamaño. "
                   "Es una alerta temprana orientativa y no sustituye a los avisos oficiales de emergencia.")

    with tab_lista:
        if INUND:
            lista = ranchos_pais.merge(eval_inund.reset_index(), on="ranch_id")
            st.dataframe(pd.DataFrame({
                "País": lista["pais"], "Región": lista["region"], "Finca": lista["ranch_name"], "Cliente": lista["customer_name"],
                "Riesgo": lista["risk_level_inund"].fillna("—"), "Motivos": lista["motivos_inund"], "Avisos": lista["n_avisos_inund"],
                "Lluvia 72 h (mm)": lista["ll_pasada_72"].round(0), "Prevista 24 h (mm)": lista["ll_prevista_24"].round(0)}).sort_values("Riesgo"),
                hide_index=True, width="stretch", height=MAP_HEIGHT - 60)
        else:
            lista = ranchos_pais.merge(evaluacion.reset_index()[["ranch_id", "risk_level", "motivos", "n_avisos", "destellos_25km", "destellos_100km"]], on="ranch_id")
            st.dataframe(pd.DataFrame({
                "País": lista["pais"], "Región": lista["region"], "Finca": lista["ranch_name"], "Cliente": lista["customer_name"],
                "Riesgo": lista["risk_level"].fillna("—"), "Motivos": lista["motivos"], "Avisos": lista["n_avisos"],
                "Rayos ≤25 km": lista["destellos_25km"], "Rayos ≤100 km": lista["destellos_100km"]}).sort_values("Riesgo"),
                hide_index=True, width="stretch", height=MAP_HEIGHT - 60)
