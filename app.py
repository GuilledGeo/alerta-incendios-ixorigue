import math
import os
import sys
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

# fijar PROJ_LIB/PROJ_DATA ANTES de importar geopandas/pyproj (aqui, no en src/pdf_report.py:
# el contexto PROJ de pyproj se inicializa la primera vez que se usa, y cambiar la variable de
# entorno DESPUES no tiene efecto) - evita que otra instalacion de PROJ en el sistema (p.ej.
# PostgreSQL/PostGIS local, habitual en equipos de desarrollo) con un proj.db incompatible rompa
# silenciosamente las reproyecciones (el mapa estatico del informe PDF se quedaba sin imagen de
# satelite de fondo). Es un no-op inofensivo si no hay ningun conflicto que resolver.
try:
    import importlib.util
    # find_spec() localiza el modulo SIN ejecutarlo - un `import rasterio` normal ya dispara el
    # registro interno de GDAL/PROJ en ese mismo instante, demasiado pronto para poder corregir
    # la variable de entorno antes de que quede fijada
    _spec = importlib.util.find_spec("rasterio")
    _rasterio_proj_dir = Path(_spec.origin).resolve().parent / "proj_data" if _spec else None
    if _rasterio_proj_dir and _rasterio_proj_dir.exists():
        os.environ["PROJ_LIB"] = str(_rasterio_proj_dir)
        os.environ["PROJ_DATA"] = str(_rasterio_proj_dir)
except ImportError:
    pass

import folium
import geopandas as gpd
import pandas as pd
import plotly.graph_objects as go
# Marca CowPro (Figtree y colores): kit en cowpro_marca/
import sys as _cp_sys, pathlib as _cp_path
for _cp in _cp_path.Path(__file__).resolve().parents:
    if (_cp / "cowpro_marca").is_dir():
        _cp_sys.path.append(str(_cp))
        import cowpro_marca
        cowpro_marca.aplicar()
        break
import streamlit as st
from folium.plugins import MeasureControl
from shapely.geometry import Point
from shapely.ops import nearest_points
from streamlit_folium import st_folium

# puente secrets.toml -> variables de entorno, ANTES de importar src.config/src.ranches (que
# leen esas variables al importarse). En local, sin .streamlit/secrets.toml, st.secrets lanza
# StreamlitSecretNotFoundError con solo mirarlo (no hay archivo que parsear) - se ignora, las
# credenciales personales (.env, `earthengine authenticate`) siguen funcionando igual.
try:
    for _clave in (
        "GEE_SERVICE_ACCOUNT_EMAIL", "GEE_SERVICE_ACCOUNT_KEY_JSON",
        "RANCHOS_DATA_SOURCE", "RANCHOS_SNAPSHOT_PATH", "RANCHOS_SNAPSHOT_LATAM_PATH", "FIRMS_MAP_KEY",
        "RANK_HISTORY_SHEET_ID",
    ):
        if _clave in st.secrets:
            os.environ[_clave] = str(st.secrets[_clave])
except Exception:
    pass

from src.mercado import ES_LATAM, cajas_de_consulta, dentro_de_cajas, zona_de
from src.config import (
    COLORS_RING, HOTSPOT_AGE_BINS_H, HOTSPOT_AGE_COLORS,
    RANCHOS_DATA_SOURCE, RANCHOS_SNAPSHOT_PATH, RING_RISK, RING_THRESHOLDS_KM, WINDOW_HOURS_DEFAULT,
)

# el snapshot de ranchos (contiene datos de cliente) nunca va en este repo publico - si llega
# como secret en base64 (RANCHOS_SNAPSHOT_B64), se escribe aqui en disco antes de leerlo. Es el
# mecanismo pensado para Streamlit Community Cloud, que no tiene almacenamiento persistente
# propio ni acceso a la BD de produccion - ver .streamlit/secrets.toml.example
_CLAVE_SNAPSHOT = "RANCHOS_SNAPSHOT_LATAM_B64" if ES_LATAM else "RANCHOS_SNAPSHOT_B64"
try:
    if _CLAVE_SNAPSHOT in st.secrets:
        import base64
        RANCHOS_SNAPSHOT_PATH.parent.mkdir(parents=True, exist_ok=True)
        RANCHOS_SNAPSHOT_PATH.write_bytes(base64.b64decode(st.secrets[_CLAVE_SNAPSHOT]))
except Exception:
    pass
from src.fires import calcular_avance, excluir_paises, formatear_duracion, geocodificar_incendios, identificar_incendios
from src.firms_api import obtener_hotspots_firms_api
from src.gee_hotspots import obtener_hotspots_gee
from src.geo_utils import bearing_deg
from src.interpretacion import interpretar_viento
from src.pdf_report import generar_pdf_aviso
from src.ranches import obtener_ranchos_es, obtener_zonas_es
from src.rank_history import calcular_cambios_ranking
from src.risk import anillos_riesgo, bbox_vista_general, estado_foco, evaluar_riesgo
from src.weather import obtener_meteo_reciente

UNIFICADA = bool(os.environ.get("APP_UNIFICADA"))  # app_latam.py: un solo despliegue con visor de incendios y de tormentas
if not UNIFICADA:
    st.set_page_config(page_title="Alerta de incendios LATAM — CowPro" if ES_LATAM else "Alerta de incendios — CowPro", layout="wide", initial_sidebar_state="collapsed")
else:
    _n1, _n2, _ = st.columns([1, 1.6, 6])
    _n1.page_link("app.py", label="Incendios")
    _n2.page_link("app_tormentas.py", label="Tormentas e inundaciones")
cowpro_marca.streamlit()

# logo en base64 para incrustarlo directamente en el HTML de la cabecera (ix-hero) - un simple
# st.image() al lado quedaria fuera del degradado de la cabecera y desalineado con el titulo
_LOGO_PATH = Path(__file__).resolve().parent / "logo_cowpro.png"
if _LOGO_PATH.exists():
    import base64
    LOGO_B64 = base64.b64encode(_LOGO_PATH.read_bytes()).decode("ascii")
else:
    LOGO_B64 = None

COLOR_FUENTE = {
    "perimetro_dibujado": "#2C8DED",
    "union_de_zonas": "#82A046",
}
DASH_FUENTE = {
    "perimetro_dibujado": None,
    "union_de_zonas": None,
}
RISK_BADGE = {
    "3/3": ("#D20707", "RIESGO MÁXIMO"),
    "2/3": ("#f97316", "RIESGO ALTO"),
    "1/3": ("#2C8DED", "VIGILANCIA"),
}
ORDEN_RIESGO = {"3/3": 0, "2/3": 1, "1/3": 2}
# desempate por urgencia temporal dentro de cada nivel de riesgo: con datos frescos (FIRMS API
# directa, <3h de latencia - ver src/firms_api.py) ya se puede distinguir de verdad un foco
# "Activo" ahora mismo de uno "Controlado" (ver umbrales en src/risk.py), asi que dentro del
# mismo nivel de riesgo interesa ver antes el que sigue activo, no solo el mas cercano
ORDEN_URGENCIA = {"Reciente": 0, "Activo": 1, "En seguimiento": 2, "Controlado": 3}


def _orden_urgencia(ultima_deteccion) -> int:
    _, _, estado_texto = estado_foco(ultima_deteccion)
    return ORDEN_URGENCIA.get(estado_texto, 4)

# ============================== ESTILO ==============================

MAP_HEIGHT = 640

st.markdown(f"""
<style>
    #MainMenu, footer, header[data-testid="stHeader"] {{visibility: hidden; height: 0;}}
    .block-container {{padding-top: 0.6rem; padding-bottom: 0.6rem; max-width: 1600px;}}
    section[data-testid="stSidebar"] {{display: none;}}

    .ix-hero {{
        background-color:#D20707;
        border-radius: 12px;
        padding: 12px 20px;
        color: #fff;
        
        display: flex;
        align-items: baseline;
        gap: 14px;
        flex-wrap: wrap;
    }}
    .ix-hero h1 {{margin: 0; font-size: 1.3rem; font-weight: 700; letter-spacing: -0.01em; white-space: nowrap;}}
    .ix-hero p {{margin: 0; opacity: 0.9; font-size: .875rem;}}
    .ix-hero-logo {{
        margin-left: auto;
        align-self: center;
        background: #fff;
        border-radius: 8px;
        padding: 4px 10px;
        line-height: 0;
    }}
    .ix-hero-logo img {{height: 28px; display: block;}}

    .ix-toolbar {{
        background-color: rgba(127,127,127,0.06);
        border: 1px solid rgba(127,127,127,0.15);
        border-radius: 8px;
        padding: 8px 16px 0px 16px;
        margin: 8px 0 8px 0;
    }}
    .ix-toolbar div[data-testid="stTextInput"] label,
    .ix-toolbar div[data-testid="stMultiSelect"] label,
    .ix-toolbar div[data-testid="stSlider"] label {{font-size: .75rem;}}

    div[data-testid="stMetric"] {{
        background-color: rgba(127,127,127,0.06);
        border: 1px solid rgba(127,127,127,0.12);
        border-radius: 8px;
        padding: 6px 10px;
    }}
    div[data-testid="stMetric"] label {{font-size: .75rem; opacity: 0.75;}}
    div[data-testid="stMetricValue"] {{font-size: 1.1rem;}}

    .ix-section-title {{
        font-size: 0.92rem;
        font-weight: 700;
        margin: 2px 0 6px 0;
        display: flex;
        align-items: center;
        gap: 6px;
    }}

    .ix-badge {{
        display: inline-block;
        padding: 2px 9px;
        border-radius: 999px;
        font-size: .75rem;
        font-weight: 700;
        color: #fff;
        letter-spacing: 0.02em;
    }}

    div[data-testid="stExpander"] {{
        border: 1px solid rgba(127,127,127,0.15);
        border-radius: 8px;
    }}
    div[data-testid="stExpander"] summary {{font-size: .875rem; padding: 6px 10px;}}

    .ix-legend {{opacity: 0.7; font-size: .75rem; margin-bottom: 4px;}}

    /* paneles con scroll interno, para que la pagina entera no haga scroll */
    div[data-testid="stVerticalBlockBorderWrapper"] > div > div[data-testid="stVerticalBlock"] {{
        gap: 0.4rem;
    }}

    /* mapa de España (columna izquierda) fijo en pantalla al hacer scroll - el panel derecho
    (ranking/lista, que puede crecer mucho con los avisos desplegados) hace scroll normal de
    pagina, pero el mapa se queda anclado en vista en vez de desaparecer hacia arriba. El ancla
    invisible .ix-map-sticky-anchor (primer elemento dentro de la columna del mapa) permite
    seleccionar SOLO esa columna con :has(), sin afectar a las demas columnas de la pagina */
    div[data-testid="stColumn"]:has(> div .ix-map-sticky-anchor) {{
        position: sticky;
        top: 0.6rem;
        align-self: flex-start;
    }}
</style>
""", unsafe_allow_html=True)


@st.cache_data(ttl=1800, show_spinner="Cargando ranchos de clientes desde BD...")
def _cargar_ranchos():
    return obtener_ranchos_es()


@st.cache_data(ttl=1800, show_spinner="Cargando zonas de clientes desde BD...")
def _cargar_zonas():
    return obtener_zonas_es()


def _consultar_cajas(consulta, cajas) -> pd.DataFrame:
    """Une los hotspots de todas las areas de consulta (una sola en España, varias en LATAM)."""
    with ThreadPoolExecutor(max_workers=4) as pool:
        partes = list(pool.map(consulta, cajas))
    con_datos = [p for p in partes if not p.empty]
    return pd.concat(con_datos, ignore_index=True) if con_datos else partes[0]


@st.cache_data(ttl=900, show_spinner="Consultando hotspots en Google Earth Engine...")
def _cargar_hotspots_gee(cajas, window_hours):
    return _consultar_cajas(lambda c: obtener_hotspots_gee(c, window_hours), cajas), datetime.now(timezone.utc)


@st.cache_data(ttl=900, show_spinner="Consultando hotspots (FIRMS API directa)...")
def _cargar_hotspots_firms(cajas, dias):
    return _consultar_cajas(lambda c: obtener_hotspots_firms_api(c, dias=dias), cajas), datetime.now(timezone.utc)


def _cargar_hotspots(cajas, window_hours):
    """Preferencia FIRMS API directa (latencia <3h documentada por NASA, ver investigacion de
    2026-07-27) sobre el espejo de Earth Engine (latencia observada de 24-40h - GEE no reingesta
    las colecciones NRT de NASA LANCE con la misma frecuencia que la fuente original). Si no hay
    FIRMS_MAP_KEY configurada, o la consulta a FIRMS falla por cualquier motivo (limite de
    transacciones, MAP_KEY invalida, caida del servicio...), se cae a GEE sin romper la carga de
    la app - misma logica de "degradar, no romper" que ya se usa en el resto del pipeline."""
    if os.getenv("FIRMS_MAP_KEY"):
        dias = min(max(round(window_hours / 24), 1), 5)  # la Area API de FIRMS admite 1-5 dias
        try:
            hotspots, fetched_at = _cargar_hotspots_firms(cajas, dias)
            return hotspots, fetched_at, "FIRMS API directa"
        except Exception:
            pass
    hotspots, fetched_at = _cargar_hotspots_gee(cajas, window_hours)
    return hotspots, fetched_at, "Google Earth Engine"


@st.cache_data(ttl=900, show_spinner="Agrupando y geolocalizando incendios (Nominatim)...")
def _procesar_incendios(hotspots):
    hotspots_enriquecido, incendios = identificar_incendios(hotspots)
    incendios = geocodificar_incendios(incendios)
    # fuera de interes: incendios reales de paises vecinos (Marruecos, Argelia, Portugal...)
    # captados por el margen +20km del bbox de consulta. En LATAM no se descarta ninguno: las
    # areas son locales y un foco al otro lado de la frontera tambien amenaza a la finca
    if not ES_LATAM:
        hotspots_enriquecido, incendios = excluir_paises(hotspots_enriquecido, incendios)

    avance = calcular_avance(hotspots_enriquecido)
    incendios = incendios.merge(avance, on="fire_id", how="left")

    hotspots_enriquecido = hotspots_enriquecido.merge(
        incendios[["fire_id", "localidad", "municipio", "provincia", "primera_deteccion",
                   "ultima_deteccion", "duracion_horas", "n_detecciones",
                   "direccion_avance_es", "velocidad_kmh", "avance_confiable"]],
        on="fire_id", how="left",
    )
    return hotspots_enriquecido, incendios


def _filtrar_ranchos(df, texto, regiones):
    if texto:
        t = texto.strip().lower()
        df = df[df["ranch_name"].str.lower().str.contains(t, na=False)
                | df["customer_name"].str.lower().str.contains(t, na=False)]
    if regiones:
        df = df[df["region"].isin(regiones)]
    return df


def _badge_html(risk_level: str) -> str:
    color, label = RISK_BADGE.get(risk_level, ("#8E8E8E", risk_level))
    return f'<span class="ix-badge" style="background-color:{color}">{label} · {risk_level}</span>'


_estado_foco = estado_foco  # alias local, ver import de src.risk mas arriba


def _estado_foco_badge_html(ultima_deteccion) -> str:
    label, color, _ = _estado_foco(ultima_deteccion)
    if not label:
        return ""
    return f'<span class="ix-badge" style="background-color:{color}">{label}</span>'


def _texto_cambio_ranking(cambio) -> str:
    """Version en texto plano (sin HTML) del cambio de posicion en el ranking - para la etiqueta
    del st.expander, que no admite unsafe_allow_html (ni por tanto colorear el emoji ▲/▼ en si,
    que se renderiza en el color por defecto del emoji-set de cada plataforma) - se antepone un
    circulo de color rojo/verde (si renderizados en rojo/verde real en cualquier plataforma) para
    dar la misma lectura "sube=peligro/rojo, baja=alivio/verde" que la version con HTML de
    _badge_cambio_ranking_html(). `cambio` es None cuando todavia no hay resultado que mostrar
    (no deberia pasar, calcular_cambios_ranking() siempre devuelve algo para cada ganaderia del
    ranking actual). No hay caso "sin cambios": mientras una ganaderia no cambie de puesto
    respecto a su ultimo cambio real, se repite la misma flecha de siempre - ver
    src/rank_history.py."""
    if cambio is None:
        return ""
    tipo, delta = cambio
    if tipo == "nuevo":
        return "Nuevo"
    if tipo == "sube":
        # sube puestos en el ranking de RIESGO = mas peligro = rojo
        return f"▲{delta}"
    return f"▼{delta}"


def _badge_cambio_ranking_html(cambio) -> str:
    """Flecha de subida/bajada/nuevo junto a la posicion en el ranking, a partir del resultado de
    src.rank_history.calcular_cambios_ranking() para esa ganaderia. `cambio` es None cuando
    todavia no hay resultado que mostrar (no deberia pasar)."""
    if cambio is None:
        return ""
    tipo, delta = cambio
    if tipo == "nuevo":
        return '<span class="ix-badge"style="background-color:#7c3aed">Nuevo</span>'
    if tipo == "sube":
        # sube puestos en el ranking de RIESGO = mas peligro = rojo (no verde, aunque "subir"
        # suene a positivo en otros contextos) - y bajar puestos = menos peligro = verde
        return f'<span class="ix-badge"style="background-color:#D20707">{delta}</span>'
    return f'<span class="ix-badge"style="background-color:#82A046">{delta}</span>'


def _grafico_viento_interactivo(meteo_df: pd.DataFrame, bearing_foco_a_finca, bearing_finca_a_foco) -> go.Figure:
    """Version interactiva (Plotly, zoom/hover) del radar de viento "modo sonar" del informe PDF
    (src/pdf_report.py:_grafico_viento, que genera una imagen PNG estatica con matplotlib - no
    sirve aqui porque en la app se quiere poder pasar el raton sobre cada punto). Mismo diseño:
    un punto por hora reciente en la direccion hacia la que SOPLA el viento (no de donde viene),
    a una distancia del centro proporcional a la velocidad - mas oscuro y grande cuanto mas
    reciente. La linea roja marca el rumbo desde el foco hacia la finca (centro del grafico);
    la estrella naranja marca en que direccion esta el foco activo respecto a la finca."""
    n = len(meteo_df)
    direccion_sopla = (meteo_df["direccion_grados"] + 180) % 360
    intensidades = [0.3 + 0.6 * (i / max(n - 1, 1)) for i in range(n)]
    tamanos = [16 + 20 * (i / max(n - 1, 1)) for i in range(n)]
    horas_txt = meteo_df["fecha_hora"].dt.strftime("%H:%M")
    # vmax_datos = hasta donde llegan de verdad los puntos/la linea de rumbo; vmax_eje = rango
    # del propio eje, con margen extra por encima para que el texto "Su finca"/"Foco activo" no
    # quede pegado (y recortado) justo en el borde del grafico, como pasaba antes
    vmax_datos = max(meteo_df["velocidad_kmh"].max(), 1) * 1.25
    vmax_eje = vmax_datos * 1.22
    COLOR_TEXTO = "#E8EAEA"
    COLOR_REJILLA = "rgba(255,255,255,0.18)"

    fig = go.Figure()
    fig.add_trace(go.Scatterpolar(
        r=meteo_df["velocidad_kmh"], theta=direccion_sopla, mode="markers+text",
        marker=dict(size=tamanos, color=intensidades, colorscale="Blues", cmin=0, cmax=1,
                    line=dict(color="white", width=1.2)),
        text=horas_txt, textposition="top center", textfont=dict(size=10, color=COLOR_TEXTO),
        customdata=horas_txt,
        hovertemplate="%{customdata} · %{r:.0f} km/h<extra></extra>",
        name="Viento (hacia donde sopla)", showlegend=False,
    ))
    if bearing_foco_a_finca is not None:
        fig.add_trace(go.Scatterpolar(
            r=[0, vmax_datos], theta=[bearing_foco_a_finca, bearing_foco_a_finca], mode="lines",
            line=dict(color="#D20707", width=2.5, dash="dash"), name="Rumbo hacia su finca",
            hoverinfo="skip", showlegend=False,
        ))
        fig.add_annotation(
            text="Su finca", showarrow=False, font=dict(size=11, color="#D20707"),
            x=0.5 + 0.47 * math.sin(math.radians(bearing_foco_a_finca)),
            y=0.5 + 0.47 * math.cos(math.radians(bearing_foco_a_finca)),
            xref="paper", yref="paper",
        )
    if bearing_finca_a_foco is not None:
        fig.add_trace(go.Scatterpolar(
            r=[vmax_datos * 0.55], theta=[bearing_finca_a_foco], mode="markers",
            marker=dict(symbol="star", size=18, color="#f97316", line=dict(color="white", width=1)),
            name="Foco activo", hoverinfo="skip", showlegend=False,
        ))
        # etiqueta desplazada RADIALMENTE (misma direccion angular que la estrella, mas lejos
        # del centro) en vez de con un offset vertical fijo - un offset fijo quedaba bien en
        # algunos angulos pero se solapaba con la propia estrella en otros
        fig.add_annotation(
            text="Foco activo", showarrow=False, font=dict(size=11, color="#f97316"),
            x=0.5 + 0.46 * math.sin(math.radians(bearing_finca_a_foco)),
            y=0.5 + 0.46 * math.cos(math.radians(bearing_finca_a_foco)),
            xref="paper", yref="paper",
        )
    fig.update_layout(
        paper_bgcolor="rgba(0,0,0,0)", plot_bgcolor="rgba(0,0,0,0)",
        polar=dict(
            bgcolor="rgba(0,0,0,0)",
            radialaxis=dict(
                range=[0, vmax_eje], ticksuffix=" km/h", showline=False,
                gridcolor=COLOR_REJILLA, tickfont=dict(color=COLOR_TEXTO, size=9),
            ),
            angularaxis=dict(
                direction="clockwise", rotation=90,
                tickmode="array", tickvals=[0, 45, 90, 135, 180, 225, 270, 315],
                ticktext=["N", "NE", "E", "SE", "S", "SO", "O", "NO"],
                gridcolor=COLOR_REJILLA, linecolor=COLOR_REJILLA,
                tickfont=dict(color=COLOR_TEXTO, size=11),
            ),
        ),
        title=dict(text="Radar de viento — hacia dónde sopla", font=dict(size=13, color=COLOR_TEXTO)),
        margin=dict(t=60, b=10, l=20, r=20), height=340,
    )
    return fig


def _grafico_temp_humedad_interactivo(meteo_df: pd.DataFrame) -> go.Figure:
    """Temperatura y humedad relativa de las ultimas 24h en el MISMO grafico (dos ejes Y, uno
    por serie) - igual que src/pdf_report.py:_grafico_meteo_24h, version interactiva con Plotly
    en vez de imagen PNG estatica. Un solo grafico en vez de dos separados deja ver de un
    vistazo si ambas magnitudes suben/bajan juntas o en direcciones opuestas (lo habitual:
    humedad baja cuando sube la temperatura)."""
    horas_txt = meteo_df["fecha_hora"].dt.strftime("%H:%M")
    fig = go.Figure()
    fig.add_trace(go.Scatter(
        x=horas_txt, y=meteo_df["temp_c"], mode="lines+markers", name="Temperatura (°C)",
        line=dict(color="#D20707", width=2.2), marker=dict(size=5),
        hovertemplate="%{x} · %{y:.0f}°C<extra></extra>", yaxis="y1",
    ))
    fig.add_trace(go.Scatter(
        x=horas_txt, y=meteo_df["humedad_pct"], mode="lines+markers", name="Humedad (%)",
        line=dict(color="#2C8DED", width=2.2), marker=dict(size=5),
        hovertemplate="%{x} · %{y:.0f}%<extra></extra>", yaxis="y2",
    ))
    COLOR_TEXTO = "#E8EAEA"
    fig.update_layout(
        paper_bgcolor="rgba(0,0,0,0)", plot_bgcolor="rgba(0,0,0,0)",
        title=dict(text="Temperatura y humedad — últimas 24h", font=dict(size=13, color=COLOR_TEXTO)),
        showlegend=False,
        xaxis=dict(
            title=dict(text="Hora", font=dict(color=COLOR_TEXTO)),
            tickfont=dict(color=COLOR_TEXTO, size=9), gridcolor="rgba(255,255,255,0.1)",
        ),
        yaxis=dict(
            title=dict(text="Temperatura (°C)", font=dict(color="#D20707")), tickfont=dict(color="#D20707"),
            gridcolor="rgba(255,255,255,0.1)",
        ),
        yaxis2=dict(
            title=dict(text="Humedad relativa (%)", font=dict(color="#2C8DED")), tickfont=dict(color="#2C8DED"),
            overlaying="y", side="right", showgrid=False,
        ),
        margin=dict(t=60, b=10, l=10, r=10), height=340,
    )
    return fig


def _color_por_antiguedad(acq_datetime) -> tuple[str, str]:
    """Color del hotspot segun horas transcurridas desde su deteccion (label, color hex) -
    morado = recien detectado, va virando a rojo/naranja/amarillo/gris cuanto mas antiguo."""
    horas = (pd.Timestamp.now(tz="UTC") - acq_datetime).total_seconds() / 3600.0
    for i, umbral in enumerate(HOTSPOT_AGE_BINS_H):
        if horas <= umbral:
            label = f"≤{umbral}h" if i == 0 else f"{HOTSPOT_AGE_BINS_H[i - 1]}-{umbral}h"
            return label, HOTSPOT_AGE_COLORS[label]
    label = f">{HOTSPOT_AGE_BINS_H[-1]}h"
    return label, HOTSPOT_AGE_COLORS[label]


def _tooltip_zona(row, incluir_tipo: bool = False, zona_individual: str | None = None) -> str:
    # HTML: GeoJsonTooltip inserta el valor de cada campo via innerHTML, asi que las etiquetas
    # <b>/<i> se renderizan - nombre de la ganaderia en negrita + zona(s), para identificar la
    # finca (y, si se pasa zona_individual, la parcela concreta bajo el cursor) al hacer hover
    ranch_name = row["ranch_name"]
    customer_name = row["customer_name"]
    lineas = [f"<b>{ranch_name}</b>"]
    # autonomos: el nombre del cliente y el de la ganaderia suelen coincidir - mostrarlo una
    # sola vez en vez de repetido en dos lineas
    if customer_name and customer_name != ranch_name:
        lineas.append(customer_name)
    telefono = row.get("customer_phone")
    if pd.notna(telefono) and telefono:
        lineas.append(f"{telefono}")
    if incluir_tipo and row.get("tipo_ganaderia"):
        lineas.append(row["tipo_ganaderia"])
    if zona_individual:
        # se esta dibujando UNA parcela concreta (rancho con varias zonas dispersas fusionadas
        # para el calculo de distancia) - mostrar solo el nombre de ESA parcela, no la lista
        # entera, que es lo que impedia saber cual era cual al pasar el cursor
        lineas.append(f"<i>Zona: {zona_individual}</i>")
    else:
        zonas = row.get("zonas_nombres") or ""
        if zonas:
            lineas.append(f"<i>Zonas: {zonas}</i>")
    return "<br>".join(lineas)


def _mapa_principal(ranchos_df, hotspots_df, resaltar_ids=None, centro=None, zoom=6, zonas_df=None):
    resaltar_ids = resaltar_ids or set()
    m = folium.Map(location=centro, zoom_start=zoom, tiles="CartoDB positron")
    folium.TileLayer("Esri.WorldImagery", name="Satélite").add_to(m)

    # zonas individuales (sin fusionar), agrupadas por rancho, para dibujar cada parcela por
    # separado con su propio nombre en vez de la geometria fusionada de "union_de_zonas" - sin
    # esto (zonas_df is None: sin BD, o snapshot generado antes de incluir esta capa) se cae al
    # comportamiento anterior, una sola forma fusionada por rancho con tooltip generico
    zonas_por_rancho = (
        {rid: grupo for rid, grupo in zonas_df.groupby("ranch_id")} if zonas_df is not None else {}
    )

    # una sola capa GeoJson (FeatureCollection) para todos los ranchos/zonas, en vez de un
    # folium.GeoJson por fila - Leaflet monta 1 capa vectorial en vez de N, mucho mas rapido
    # de renderizar en el navegador cuando hay cientos de ranchos
    features = []
    for _, row in ranchos_df.iterrows():
        resaltado = row["ranch_id"] in resaltar_ids
        color = COLOR_FUENTE[row["fuente_geometria"]]
        dash = DASH_FUENTE[row["fuente_geometria"]]
        style_props = {
            "color": "#F4C210" if resaltado else color,
            "weight": 4 if resaltado else 1.5,
            "fillOpacity": 0.35 if resaltado else 0.12,
            "dashArray": dash if (dash and not resaltado) else "",
        }
        zonas_rancho = (
            zonas_por_rancho.get(row["ranch_id"]) if row["fuente_geometria"] == "union_de_zonas" else None
        )
        if zonas_rancho is not None and not zonas_rancho.empty:
            for _, zona in zonas_rancho.iterrows():
                features.append({
                    "type": "Feature",
                    "geometry": zona["geometry"].__geo_interface__,
                    "properties": {
                        **style_props,
                        "tooltip": _tooltip_zona(row, incluir_tipo=True, zona_individual=zona.get("zone_name") or "Sin nombre"),
                    },
                })
        else:
            features.append({
                "type": "Feature",
                "geometry": row["geometry"].__geo_interface__,
                "properties": {**style_props, "tooltip": _tooltip_zona(row, incluir_tipo=True)},
            })
    if features:
        def _style_rancho(feature):
            props = feature["properties"]
            style = {"color": props["color"], "weight": props["weight"], "fillOpacity": props["fillOpacity"]}
            if props["dashArray"]:
                style["dashArray"] = props["dashArray"]
            return style

        folium.GeoJson(
            {"type": "FeatureCollection", "features": features},
            style_function=_style_rancho,
            # al pasar el cursor sobre una zona, se resalta con borde grueso y color destacado
            # para saber de un vistazo cual es, independientemente de su estilo base
            highlight_function=lambda _f: {"weight": 5, "color": "#F4C210", "fillOpacity": 0.5},
            tooltip=folium.GeoJsonTooltip(fields=["tooltip"], aliases=[""], labels=False, sticky=True),
        ).add_to(m)

    if ES_LATAM:
        # a escala de continente los poligonos son invisibles: un punto por finca la localiza
        for _, row in ranchos_df.iterrows():
            folium.CircleMarker(
                location=[row["lat"], row["lon"]], radius=4, color="#2C8DED", weight=2,
                fill=True, fill_color="#fff", fill_opacity=0.9,
                tooltip=_tooltip_zona(row, incluir_tipo=True),
            ).add_to(m)

    if hotspots_df is not None and not hotspots_df.empty:
        # sin clustering (se quieren ver todos los puntos individuales, no agrupados en un
        # icono con contador) pero consolidados en UNA sola capa GeoJson en vez de un
        # folium.CircleMarker por fila - con miles de hotspots, montar miles de capas Leaflet
        # por separado es lo que hacia lenta la carga del mapa; una FeatureCollection con
        # marker=CircleMarker(...) da el mismo resultado visual mucho mas rapido
        features_hs = []
        for _, hs in hotspots_df.iterrows():
            lugar = ", ".join(p for p in [hs.get("localidad"), hs.get("provincia")] if p)
            edad_label, edad_color = _color_por_antiguedad(hs["acq_datetime"])
            features_hs.append({
                "type": "Feature",
                "geometry": {"type": "Point", "coordinates": [hs["longitude"], hs["latitude"]]},
                "properties": {
                    "color": edad_color,
                    "tooltip": f"Hotspot {hs['source']} · {edad_label}" + (f" · {lugar}" if lugar else "")
                               + f" · {hs['acq_datetime']:%Y-%m-%d %H:%M} UTC",
                },
            })

        def _style_hotspot(feature):
            color = feature["properties"]["color"]
            return {"color": color, "fillColor": color, "fillOpacity": 0.85, "weight": 1}

        folium.GeoJson(
            {"type": "FeatureCollection", "features": features_hs},
            name="Hotspots",
            marker=folium.CircleMarker(radius=5, fill=True),
            style_function=_style_hotspot,
            tooltip=folium.GeoJsonTooltip(fields=["tooltip"], aliases=[""], labels=False),
        ).add_to(m)

    # herramienta de regla (distancias/areas) en el mapa principal, para medir a ojo la
    # separacion entre un foco y una finca sin depender solo de los anillos de riesgo
    MeasureControl(
        position="topleft", primary_length_unit="kilometers", secondary_length_unit="meters",
        primary_area_unit="hectares",
    ).add_to(m)

    folium.LayerControl().add_to(m)
    return m


_anillos_riesgo = anillos_riesgo  # alias local, ver import de src.risk mas arriba


def _hotspots_cercanos_de(rancho_row, hotspots_df):
    # ojo: filtrar por Ranches.Location (rancho_row["lat"]/["lon"]) es un bug si la geometria
    # real (union de varias Zones, a veces dispersas) queda lejos de ese punto guardado - se usa
    # en su lugar el propio bbox del anillo de 10km (el mismo que se dibuja), que por
    # construccion siempre contiene cualquier hotspot a <=10km del poligono
    minx, miny, maxx, maxy = _anillos_riesgo(rancho_row["geometry"])[-1][1].bounds
    return hotspots_df[
        hotspots_df["longitude"].between(minx, maxx) & hotspots_df["latitude"].between(miny, maxy)
    ]


def _hotspots_mismo_fuego_de(aviso_row, hotspots_df):
    if pd.isna(aviso_row.get("fire_id")):
        return None
    return hotspots_df[hotspots_df["fire_id"] == aviso_row["fire_id"]]


def _hotspots_vista_general_de(rancho_row, hotspots_df):
    # mismo criterio que _hotspots_cercanos_de pero con el bbox mas ancho del mapa de vista
    # general del informe PDF (rectangulo alargado) - sin esto, ese mapa mostraria terreno sin
    # ningun hotspot en los bordes laterales aunque hubiera focos activos ahi
    minx, miny, maxx, maxy = bbox_vista_general(rancho_row["geometry"])
    return hotspots_df[
        hotspots_df["longitude"].between(minx, maxx) & hotspots_df["latitude"].between(miny, maxy)
    ]


def _mapa_mini_aviso(rancho_row, aviso_row, hotspots_cercanos, posiciones_animales=None):
    """Mapa individual de un aviso: perimetro del rancho, anillos de riesgo (zonas de seguridad),
    hotspot(s) cercanos, linea de distancia entre el PUNTO DEL PERIMETRO MAS CERCANO al foco (no
    el centroide) y el hotspot que disparo el aviso, y (si hay BD en vivo) la ultima posicion
    conocida de los animales del rancho - para ver de un vistazo si el ganado esta cerca del foco,
    no solo la finca."""
    centroid = rancho_row["geometry"].centroid
    m = folium.Map(location=[centroid.y, centroid.x], zoom_start=11, tiles="Esri.WorldImagery")

    # anillos de mayor a menor radio, para que el mas pequeño quede encima visualmente
    for label, anillo_geom in reversed(_anillos_riesgo(rancho_row["geometry"])):
        folium.GeoJson(
            anillo_geom.__geo_interface__,
            style_function=lambda _f, color=COLORS_RING[label]: {
                "color": color, "weight": 1.5, "fillColor": color, "fillOpacity": 0.08, "dashArray": "4,4",
            },
            tooltip=f"Zona {label} · riesgo {RING_RISK[label]}",
        ).add_to(m)

    folium.GeoJson(
        rancho_row["geometry"].__geo_interface__,
        style_function=lambda _f: {"color": "#F4C210", "weight": 3, "fillOpacity": 0.15},
        tooltip=_tooltip_zona(rancho_row),
    ).add_to(m)

    for _, hs in hotspots_cercanos.iterrows():
        edad_label, edad_color = _color_por_antiguedad(hs["acq_datetime"])
        folium.CircleMarker(
            location=[hs["latitude"], hs["longitude"]],
            radius=6, color=edad_color, fill=True, fill_color=edad_color, fill_opacity=0.9,
            tooltip=f"{hs['source']} · {edad_label} · {hs['acq_datetime']:%Y-%m-%d %H:%M} UTC",
        ).add_to(m)

    # el punto de partida de la linea es el punto del PERIMETRO mas cercano al foco (mismo punto
    # que usa el calculo real de "Distancia" en src/risk.py:evaluar_riesgo, un
    # Polygon.distance(Point) que mide al borde, no al centro) - antes la linea salia del
    # centroide, dando la falsa impresion de que la distancia se mide desde el centro de la finca
    foco_point = Point(aviso_row["hotspot_lon"], aviso_row["hotspot_lat"])
    punto_mas_cercano = nearest_points(rancho_row["geometry"], foco_point)[0]
    folium.PolyLine(
        locations=[[punto_mas_cercano.y, punto_mas_cercano.x], [aviso_row["hotspot_lat"], aviso_row["hotspot_lon"]]],
        color="#F4C210", weight=2, dash_array="6,6",
        tooltip=f"{aviso_row['distance_km']:.1f} km",
    ).add_to(m)

    if posiciones_animales is not None and not posiciones_animales.empty:
        ahora = pd.Timestamp.now(tz="UTC")
        for _, pos in posiciones_animales.iterrows():
            hace_h = (ahora - pos["ultima_posicion"]).total_seconds() / 3600.0
            folium.CircleMarker(
                location=[pos["lat"], pos["lon"]],
                radius=4, color="#2C8DED", fill=True, fill_color="#2C8DED", fill_opacity=0.9,
                tooltip=f"{pos.get('specie_es') or 'Animal'} · hace {formatear_duracion(hace_h)}",
            ).add_to(m)

    MeasureControl(
        position="topleft", primary_length_unit="kilometers", secondary_length_unit="meters",
        primary_area_unit="hectares",
    ).add_to(m)

    # encuadre que cubra la mayor zona de seguridad (10 km) ademas del hotspot, para que se
    # vean los anillos completos y no solo el segmento centroide-hotspot
    minx, miny, maxx, maxy = _anillos_riesgo(rancho_row["geometry"])[-1][1].bounds
    bounds = [[miny, minx], [maxy, maxx], [aviso_row["hotspot_lat"], aviso_row["hotspot_lon"]]]
    m.fit_bounds(bounds, padding=(20, 20))
    return m


# ============================== ESQUELETO DE LA PAGINA (orden visual) ==============================
# todo cabe en una sola pantalla: cabecera y filtros compactos arriba, debajo KPIs en una fila,
# y el bloque principal en dos columnas (mapa grande | panel con pestañas) de la misma altura,
# con scroll interno en el panel en vez de scroll de pagina.

ph_header = st.container()
ph_toolbar = st.container()
ph_kpis = st.container()
col_mapa, col_panel = st.columns([1, 1.15])

# ============================== CABECERA ==============================

with ph_header:
    col_titulo, col_info = st.columns([6, 1])
    with col_titulo:
        logo_html = f'<div class="ix-hero-logo"><img src="data:image/png;base64,{LOGO_B64}" alt="CowPro"></div>' if LOGO_B64 else ""
        st.markdown(f"""
        <div class="ix-hero">
            <h1>Panel de riesgo de incendio{"· LATAM"if ES_LATAM else ""}</h1>
            <p>CowPro — cruce automático de ranchos de clientes {"de Latinoamérica" if ES_LATAM else "ES"} contra hotspots de incendio en tiempo casi real</p>
            {logo_html}
        </div>
        """, unsafe_allow_html=True)
    with col_info:
        with st.popover("ℹ️ Cómo funciona", width="stretch"):
            st.markdown(f"""
**Ranchos y su geometría** — solo se incluyen ranchos con geometría real dibujada por el cliente,
en este orden de preferencia:
1.  **Perímetro real**: el límite que el cliente dibujó en la app (`Zones` marcada como perímetro).
2.  **Unión de zonas**: si no hay perímetro, se unen todas las parcelas de pasto activas del rancho.

Los ranchos sin ninguna zona dibujada (solo un punto de ubicación) no se muestran en este panel.

**Detección de incendios** — se consultan puntos calientes (hotspots) de los satélites VIIRS
(NOAA-20/SNPP) y MODIS, dentro de una ventana fija de {WINDOW_HOURS_DEFAULT}h hacia atrás
(ampliarla más solo añade hotspots ya extinguidos, ver aviso más abajo). Fuente de datos: la
**Area API directa de NASA FIRMS** (latencia &lt;3h) siempre que haya una `FIRMS_MAP_KEY`
configurada; si falta o falla, se cae automáticamente a un espejo de las mismas colecciones en
**Google Earth Engine** (latencia observada de 24-40h — mucho más lento, se usa solo como
respaldo). El caption bajo los KPIs indica de cuál de las dos viene el dato mostrado.
Los hotspots cercanos en espacio y tiempo se agrupan en "incendios" para no repetir el mismo
fuego muchas veces. {"Los focos se consultan en un margen de unos 20 km alrededor de cada grupo de fincas, sin descartar los del país vecino." if ES_LATAM else "Se descartan los incendios geocodificados fuera de España (el margen de +20 km del área de consulta capta a veces incendios reales de Marruecos, Argelia, Portugal o Francia)."}

Cada punto del mapa se colorea según su antigüedad (morado = recién detectado, virando a rojo,
naranja, amarillo, verde oliva y finalmente gris — probablemente ya extinguido — cuanto más
antigua es la detección dentro de la ventana consultada).

** No es monitorización continua** — estos satélites son de órbita polar y solo sobrevuelan cada
punto {"del territorio" if ES_LATAM else "de España"} unas pocas veces al día:
- VIIRS NOAA-20 y VIIRS SNPP: ~2 pasadas/día cada uno (una diurna, una nocturna).
- MODIS (Terra/Aqua): pasadas adicionales, ~2/día combinadas.

En total, un rancho puede recibir como mucho **6-8 actualizaciones de datos al día**, repartidas de
forma irregular — pero con FIRMS API directa, cada una de esas pasadas llega a la app en menos de
3h desde que el satélite la capta (con el respaldo de Earth Engine, ese mismo dato puede tardar
24-40h en aparecer). Además, como los hotspots pueden proceder de varias fuentes, un mismo foco
real puede aparecer duplicado con `source` distinto.

**Nivel de riesgo por rancho** — para cada hotspot se calcula la distancia al perímetro del rancho
más cercano y se asigna un anillo:
- **Dentro del rancho o a ≤3 km** → riesgo `{RING_RISK["0-3 km"]}` (máximo)
- **3–5 km** → riesgo `{RING_RISK["3-5 km"]}` (alto)
- **5–10 km** → riesgo `{RING_RISK["5-10 km"]}` (vigilancia)
- **Más de 10 km** → sin aviso

En el mapa de cada aviso (pestaña "Ranking de riesgo") se dibujan estos tres anillos como zonas
de seguridad alrededor del perímetro real del rancho, para visualizar de un vistazo cuánto margen
queda hasta el siguiente nivel de riesgo.

**Tendencia de avance del incendio** — cuando hay suficientes detecciones repartidas en el tiempo
(≥3 hotspots, ≥1h de ventana, con movimiento neto por encima del ruido de localización del sensor),
se estima una dirección y velocidad aproximadas comparando el centroide de las primeras detecciones
con el de las últimas. Es una aproximación orientativa a partir de datos satelitales, **no** un
modelo real de propagación de incendios (no tiene en cuenta viento, combustible ni pendiente).

Un rancho solo genera un aviso por el hotspot más grave. La **dirección** es el rumbo
(N/NE/E/SE/S/SO/O/NO) desde el centroide del rancho hacia el hotspot (bearing great-circle).
""")

# ============================== BARRA DE FILTROS (se calcula antes del mapa) ==============================

ranchos = _cargar_ranchos()
zonas = _cargar_zonas()
cajas = cajas_de_consulta(ranchos)

OPCION_SIN_GANADERIA = "(todas las ganaderías)"

with ph_toolbar:
    st.markdown('<div class="ix-toolbar">', unsafe_allow_html=True)
    if ES_LATAM:
        c_pais, c_busq, c_region, c_niveles, c_recargar = st.columns([1.6, 1.8, 1.8, 1.8, 1])
        with c_pais:
            fincas_por_pais = ranchos["pais"].value_counts()
            paises_sel = st.multiselect(
                "País", options=sorted(fincas_por_pais.index),
                format_func=lambda p: f"{p} ({fincas_por_pais[p]})", placeholder="Todos los países",
            )
    else:
        c_busq, c_region, c_niveles, c_recargar = st.columns([2, 2, 1.8, 1])
        paises_sel = []
    # fincas del pais elegido (todas si no hay ninguno): base del resto de filtros y de los KPIs
    ranchos_pais = ranchos[ranchos["pais"].isin(paises_sel)] if paises_sel else ranchos
    with c_busq:
        opciones_ganaderia = [OPCION_SIN_GANADERIA] + sorted(ranchos_pais["ranch_name"].dropna().unique())
        ganaderia_sel = st.selectbox("Buscar ganadería", options=opciones_ganaderia, index=0)
        busqueda = "" if ganaderia_sel == OPCION_SIN_GANADERIA else ganaderia_sel
    with c_region:
        regiones_sel = st.multiselect(
            "Provincia / departamento" if ES_LATAM else "Comunidad autónoma",
            options=sorted(ranchos_pais["region"].dropna().unique()),
        )
    with c_niveles:
        niveles = st.multiselect("Nivel de riesgo", options=["3/3", "2/3", "1/3"], default=["3/3", "2/3", "1/3"])
    with c_recargar:
        st.write("")
        if st.button("↻ Recargar hotspots", width="stretch"):
            _cargar_hotspots_firms.clear()
            _cargar_hotspots_gee.clear()
            _procesar_incendios.clear()
    st.markdown('</div>', unsafe_allow_html=True)

window_hours = WINDOW_HOURS_DEFAULT  # fijo: cuanto mas atras se mire, mas hotspots "fantasma" ya extinguidos aparecen
ranchos_filtrados = _filtrar_ranchos(ranchos_pais, busqueda, regiones_sel)
hay_filtro = bool(busqueda or regiones_sel)
# al cambiar de pais, no dejar el mapa anclado en una finca de otro
if st.session_state.get("foco_ranch_id") is not None and paises_sel:
    if st.session_state["foco_ranch_id"] not in set(ranchos_pais["ranch_id"]):
        st.session_state["foco_ranch_id"] = None

# ============================== CARGA DE DATOS (incendios/avisos) ==============================

try:
    hotspots_crudos, fetched_at, fuente_hotspots = _cargar_hotspots(cajas, window_hours)
    hotspots, incendios = _procesar_incendios(hotspots_crudos)
    error_gee = None
except Exception as e:
    hotspots, incendios, fetched_at, fuente_hotspots = None, None, None, None
    error_gee = str(e)

avisos = evaluar_riesgo(ranchos, hotspots) if hotspots is not None and not hotspots.empty else None
avisos_filtrados = avisos
if avisos is not None:
    ids_filtrados = set(ranchos_filtrados["ranch_id"])
    avisos_filtrados = avisos[avisos["ranch_id"].isin(ids_filtrados)]
    avisos_filtrados = avisos_filtrados[avisos_filtrados["risk_level"].isin(niveles)]

# ============================== MAPA (columna izquierda, mitad de la ventana) ==============================

if "foco_ranch_id" not in st.session_state:
    st.session_state["foco_ranch_id"] = None

with col_mapa:
    st.markdown('<div class="ix-map-sticky-anchor"></div>', unsafe_allow_html=True)
    foco_id = st.session_state["foco_ranch_id"]

    col_titulo_mapa, col_quitar_foco = st.columns([5, 1.3])
    with col_titulo_mapa:
        subtitulo = f"Mapa de ranchos — {len(ranchos_filtrados)} / {len(ranchos)}"
        if hay_filtro or paises_sel:
            subtitulo += "  ·  filtrado"
        if foco_id is not None:
            subtitulo += "  ·   zona seleccionada"
        st.markdown(f'<div class="ix-section-title">{subtitulo}</div>', unsafe_allow_html=True)
    with col_quitar_foco:
        if foco_id is not None and st.button("✖ Quitar foco", width="stretch"):
            st.session_state["foco_ranch_id"] = None
            st.rerun()

    leyenda_hotspots = " &nbsp;·&nbsp; ".join(
        f'<span style="color:{color}">●</span> {label}' for label, color in HOTSPOT_AGE_COLORS.items()
    )
    st.markdown(
        '<p class="ix-legend">Perímetro real &nbsp;·&nbsp;  Unión de zonas &nbsp;·&nbsp; '
        'Coincide con el filtro/foco &nbsp;·&nbsp; '
        f'Hotspots por antigüedad: {leyenda_hotspots}</p>',
        unsafe_allow_html=True,
    )
    if error_gee:
        st.error(f"No se pudieron consultar hotspots (ni FIRMS API ni Google Earth Engine): {error_gee}")

    if foco_id is not None and foco_id in set(ranchos["ranch_id"]):
        rancho_foco = ranchos.loc[ranchos["ranch_id"] == foco_id].iloc[0]
        centro = [rancho_foco["lat"], rancho_foco["lon"]]
        resaltar = {foco_id}
        m = _mapa_principal(ranchos, hotspots, resaltar_ids=resaltar, centro=centro, zoom=13, zonas_df=zonas)
        # encuadre a la extension REAL de la geometria del rancho (no solo su centro con un zoom
        # fijo) - una finca grande o alargada se ve completa, no solo recortada por el zoom 13
        minx, miny, maxx, maxy = rancho_foco["geometry"].bounds
        m.fit_bounds([[miny, minx], [maxy, maxx]], padding=(40, 40))
        st_folium(m, width=None, height=MAP_HEIGHT, returned_objects=[], key="mapa_general")
    elif ranchos_filtrados.empty:
        st.warning("Ningún rancho coincide con los filtros.")
    else:
        centro = [ranchos_filtrados["lat"].mean(), ranchos_filtrados["lon"].mean()]
        zoom = 6 if not hay_filtro else 9
        resaltar = set(ranchos_filtrados["ranch_id"]) if hay_filtro else None
        m = _mapa_principal(ranchos_pais, hotspots, resaltar_ids=resaltar, centro=centro, zoom=zoom, zonas_df=zonas)
        # en LATAM siempre se encuadra a las fincas (el pais elegido o todas)
        if hay_filtro or ES_LATAM:
            # encuadre exacto a la(s) zona(s) que coinciden con el filtro (busqueda, tipo o
            # region), esten o no en el ranking de riesgo - el zoom fijo de arriba es solo
            # el punto de partida antes de ajustar a los limites reales de la geometria
            minx, miny, maxx, maxy = ranchos_filtrados.total_bounds
            m.fit_bounds([[miny, minx], [maxy, maxx]], padding=(30, 30))
        st_folium(m, width=None, height=MAP_HEIGHT, returned_objects=[], key="mapa_general")

# ============================== KPIs ==============================

avisos_pais, hotspots_pais = avisos, hotspots
n_incendios = len(incendios) if incendios is not None else 0
if paises_sel:
    if avisos is not None:
        avisos_pais = avisos[avisos["ranch_id"].isin(set(ranchos_pais["ranch_id"]))]
    if hotspots is not None and not hotspots.empty:
        hotspots_pais = dentro_de_cajas(hotspots, cajas_de_consulta(ranchos_pais))
        n_incendios = hotspots_pais["fire_id"].nunique()
n_clientes = ranchos_pais["customer_name"].nunique()
n_riesgo_max = int((avisos_pais["risk_level"] == "3/3").sum()) if avisos_pais is not None else 0
n_riesgo_alto = int((avisos_pais["risk_level"] == "2/3").sum()) if avisos_pais is not None else 0
n_riesgo_vig = int((avisos_pais["risk_level"] == "1/3").sum()) if avisos_pais is not None else 0
n_perimetro_real = int((ranchos_pais["fuente_geometria"] == "perimetro_dibujado").sum())

with ph_kpis:
    if RANCHOS_DATA_SOURCE == "snapshot" and "snapshot_exportado_en" in ranchos.columns:
        exportado_en = pd.to_datetime(ranchos["snapshot_exportado_en"].iloc[0]).tz_convert("Europe/Madrid")
        st.caption(f"Ranchos/clientes: snapshot local del {exportado_en:%Y-%m-%d %H:%M} · los datos de incendio siguen en tiempo real.")
    if fetched_at:
        edad_min = int((datetime.now(timezone.utc) - fetched_at).total_seconds() / 60)
        st.caption(f"Última consulta ({fuente_hotspots}): hace {edad_min} min · ventana de {window_hours}h · {n_clientes} clientes activos, {len(ranchos_pais)} ranchos activos.")

    k1, k2, k3, k4 = st.columns(4)
    k1.metric(
        "Clientes activos", n_clientes,
        help="Clientes con al menos un rancho con zonas y/o perímetro dibujados en la app - los ranchos sin ninguna zona dibujada (solo un punto de ubicación) no se cuentan aquí.",
    )
    k2.metric(
        "Ranchos activos", len(ranchos_pais),
        help="Ranchos con zonas y/o perímetro dibujados en la app - se excluyen los ranchos sin ninguna zona dibujada (solo un punto de ubicación).",
    )
    k3.metric("Con perímetro dibujado", f"{n_perimetro_real} / {len(ranchos_pais)}", help="Ranchos con perímetro real dibujado por el cliente, frente al total (el resto usa unión de zonas de pasto)")
    k4.metric(
        "Incendios cerca de fincas"if ES_LATAM else "Incendios en España", n_incendios,
        help="Incendios detectados a unos 20 km de las fincas, no en todo el país." if ES_LATAM else None,
    )

    k5, k6, k7, k8 = st.columns(4)
    k5.metric("Hotspots", len(hotspots_pais) if hotspots_pais is not None else 0)
    k6.metric("Riesgo máximo", n_riesgo_max)
    k7.metric("Riesgo alto", n_riesgo_alto)
    k8.metric("Vigilancia", n_riesgo_vig)

# ============================== PANEL DERECHO CON PESTAÑAS (misma altura que el mapa) ==============================

PANEL_HEIGHT = MAP_HEIGHT - 42  # descuenta la fila de pestañas

with col_panel:
    tab_ranking, tab_lista = st.tabs(["Ranking de riesgo", "Lista de ganaderías"])

    # ---- RANKING DE GANADERIAS EN RIESGO ----
    with tab_ranking:
        # sin altura fija: al desplegar un aviso (con su mini-mapa, mas grande que antes) se
        # quiere ver toda la info sin que quede recortada/diminuta dentro de una caja con
        # scroll interno del tamaño del mapa principal - esta pestaña crece con su contenido
        # y la pagina hace scroll normal (la pestaña "Lista" si mantiene altura fija, es una
        # tabla y tiene sentido que se comporte como tal)
        with st.container(border=False):
            if error_gee:
                st.info("Sin datos de GEE — no se puede calcular el ranking.")
            elif hotspots is None or hotspots.empty:
                st.success(f"Sin hotspots en los últimos {window_hours}h.")
            elif avisos is None or avisos.empty:
                st.success(f"{len(hotspots)} hotspots detectados, ninguno a menos de 10 km de un rancho.")
            elif avisos_filtrados.empty:
                st.info("Ningún aviso coincide con los filtros actuales.")
            else:
                ranking = avisos_filtrados.copy()
                ranking["_orden"] = ranking["risk_level"].map(ORDEN_RIESGO)
                ranking["_urgencia"] = ranking["ultima_deteccion"].apply(_orden_urgencia)
                ranking = ranking.sort_values(["_orden", "_urgencia", "distance_km"]).reset_index(drop=True)
                st.caption(f"{len(ranking)} / {len(avisos)} ganaderías con foco a menos de 10 km, ordenadas de más a menos grave (y, dentro de cada nivel, focos activos antes que controlados).")
                ranking_historial = ranking
                if ES_LATAM:
                    # el historial se calcula sin filtros: elegir un pais no debe mover puestos
                    ranking_historial = avisos.assign(
                        _orden=avisos["risk_level"].map(ORDEN_RIESGO),
                        _urgencia=avisos["ultima_deteccion"].apply(_orden_urgencia),
                    ).sort_values(["_orden", "_urgencia", "distance_km"])
                cambios_ranking = calcular_cambios_ranking(ranking_historial, fetched_at)

                for i, aviso in ranking.iterrows():
                    telefono = aviso.get("customer_phone")
                    _, _, estado_corto = _estado_foco(aviso.get("ultima_deteccion"))
                    estado_sufijo = f" · {estado_corto}" if estado_corto else ""
                    cambio_ranking = cambios_ranking.get(str(aviso["ranch_id"]))
                    texto_cambio = _texto_cambio_ranking(cambio_ranking)
                    cambio_sufijo = f" · {texto_cambio}" if texto_cambio else ""
                    pais_sufijo = f"{aviso['pais']} · " if ES_LATAM else ""
                    etiqueta = (
                        f"#{i + 1} · {pais_sufijo}{aviso['risk_level']}{estado_sufijo}{cambio_sufijo} · "
                        f"{aviso['ranch_name']} — {aviso['customer_name']}"
                    )
                    titulo = (
                        f'{_badge_html(aviso["risk_level"])} '
                        f'{_estado_foco_badge_html(aviso.get("ultima_deteccion"))} '
                        f'{_badge_cambio_ranking_html(cambio_ranking)} '
                        f'&nbsp; <b>{aviso["ranch_name"]}</b> '
                        f'&nbsp;·&nbsp; {aviso["customer_name"]}'
                        + (f"&nbsp;·&nbsp;  {telefono}"if pd.notna(telefono) and telefono else "")
                    )
                    # el estado abierto/cerrado del expander se guarda aparte en session_state
                    # (en vez de fiarse del expanded=(i==0) fijo con el que arranca) porque la
                    # `etiqueta` de abajo lleva contenido que puede variar de un rerun a otro
                    # (estado del foco, flecha de ranking...) - sin una key ESTABLE (ranch_id, no
                    # el texto de la etiqueta) y sin este flag propio, Streamlit puede tratar el
                    # expander como un componente distinto tras el rerun que dispara cualquier
                    # boton de dentro (mapa/meteo/PDF) y volver a colapsarlo, obligando a
                    # reabrirlo a mano justo despues de pulsar el boton que se queria ver
                    key_expander_abierto = f"expander_abierto_{aviso['ranch_id']}"
                    if key_expander_abierto not in st.session_state:
                        st.session_state[key_expander_abierto] = (i == 0)
                    with st.expander(etiqueta, expanded=st.session_state[key_expander_abierto], key=f"exp_{aviso['ranch_id']}"):
                        col_titulo_aviso, col_boton_foco = st.columns([4, 1.4])
                        with col_titulo_aviso:
                            st.markdown(titulo, unsafe_allow_html=True)
                        with col_boton_foco:
                            if st.button(
                                "Centrar mapa general", key=f"foco_btn_{aviso['ranch_id']}", width="stretch",
                                help="Centra y hace zoom en el MAPA GRANDE de la izquierda sobre esta finca (no genera nada nuevo, solo mueve la vista).",
                            ):
                                st.session_state["foco_ranch_id"] = aviso["ranch_id"]
                                st.session_state[key_expander_abierto] = True
                                st.rerun()
                        st.write("")
                        c1, c2, c3, c4, c5 = st.columns(5)
                        c1.metric("Distancia", f"{aviso['distance_km']:.1f} km")
                        c2.metric("Anillo", aviso["ring"])
                        c3.metric("Dirección", aviso["direction_es"].capitalize())
                        duracion_h = aviso.get("duracion_horas")
                        c4.metric(
                            "Duración detectado", formatear_duracion(duracion_h) if pd.notna(duracion_h) else "—",
                            help="Tiempo entre la primera y la última detección satelital de este foco - no indica si sigue activo ahora mismo (para eso, ver el badge de estado junto al riesgo).",
                        )
                        ultima_det = aviso.get("ultima_deteccion")
                        c5.metric(
                            "Última act.",
                            ultima_det.tz_convert(zona_de(aviso)).strftime("%d/%m %H:%M") if pd.notna(ultima_det) else "—",
                            help="Hora local de la detección satelital más reciente de este incendio.",
                        )

                        if aviso.get("avance_confiable"):
                            st.markdown(
                                f"**Tendencia de avance estimada:** hacia el {aviso['direccion_avance_es']} "
                                f"&nbsp;·&nbsp; ~{aviso['velocidad_kmh']:.1f} km/h "
                                f"(orientativa, a partir de las detecciones satelitales — no un modelo de propagación real)"
                            )
                        else:
                            st.caption("Datos insuficientes para estimar la tendencia de avance de este incendio.")

                        st.markdown(
                            f"**Zona:** {aviso.get('zona_nombre') or '—'} &nbsp;·&nbsp; "
                            f"**Tipo de ganadería:** {aviso.get('tipo_ganaderia') or '—'} &nbsp;·&nbsp; "
                            + (f"**País:** {aviso.get('pais')} &nbsp;·&nbsp; "if ES_LATAM else "")
                            + f"**Región:** {aviso.get('region') or '—'} &nbsp;·&nbsp; "
                            f"**Localización del foco:** {aviso.get('lugar') or 'sin resolver'}"
                        )
                        st.info(aviso["mensaje_final"])
                        st.caption(f"Foco que dispara este aviso: {aviso['source']} · {aviso['acq_datetime']:%Y-%m-%d %H:%M} UTC")

                        # rancho_row/hs_cercanos son baratos (filtrado de dataframes ya en
                        # memoria) - se calculan siempre, a diferencia del mini-mapa y el PDF
                        # (las partes caras de este bloque), que solo se generan bajo peticion
                        # explicita de un boton
                        rancho_row = ranchos.loc[ranchos["ranch_id"] == aviso["ranch_id"]].iloc[0]
                        hs_cercanos = _hotspots_cercanos_de(rancho_row, hotspots)

                        col_centrar_btn, col_mapa_btn, col_meteo_btn, col_pdf_btn = st.columns(4)

                        # mismo mecanismo que el boton "Centrar mapa general"de la cabecera
                        # del aviso (session_state["foco_ranch_id"]) - se repite aqui, junto al
                        # resto de botones de abajo, para no tener que volver a subir al
                        # principio de la tarjeta tras haberla desplegado y leido. Texto/help
                        # deliberadamente distintos de los del mini-mapa de abajo (mismo icono
                        # de lupa pero "mapa GENERAL" vs "mapa del INCENDIO") - son dos mapas
                        # distintos y antes se llamaban de forma casi identica ("Ver en mapa" /
                        # "Centrar vista mapa" / "Mostrar mapa"), facil de confundir para alguien
                        # que no conoce ya la app
                        with col_centrar_btn:
                            if st.button(
                                "Centrar mapa general", key=f"centrar_btn_{aviso['ranch_id']}", width="stretch",
                                help="Centra y hace zoom en el MAPA GRANDE de la izquierda sobre esta finca (no genera nada nuevo, solo mueve la vista).",
                            ):
                                st.session_state["foco_ranch_id"] = aviso["ranch_id"]
                                st.session_state[key_expander_abierto] = True
                                st.rerun()

                        # el mini-mapa es lo mas caro de este bloque (construye un Folium
                        # completo) - solo se genera bajo peticion explicita de este boton, no
                        # automaticamente al desplegar el expander: st.expander no expone de
                        # forma fiable su estado abierto/cerrado via session_state (por eso antes
                        # solo el aviso #1 -el que viene expanded=True de fabrica- mostraba mapa)
                        key_mapa_visible = f"mapa_visible_{aviso['ranch_id']}"
                        if key_mapa_visible not in st.session_state:
                            st.session_state[key_mapa_visible] = (i == 0)
                        mostrar_mapa = st.session_state[key_mapa_visible]
                        with col_mapa_btn:
                            if st.button(
                                "Ocultar mapa del incendio"if mostrar_mapa else "Ver mapa del incendio",
                                key=f"toggle_mapa_{aviso['ranch_id']}", width="stretch",
                                help="Genera un mapa APARTE, de cerca, solo de este incendio: anillos de seguridad y focos cercanos a la finca. También centra el mapa grande de la izquierda sobre esta finca.",
                            ):
                                st.session_state[key_mapa_visible] = not mostrar_mapa
                                # centra tambien el mapa general de la izquierda, sin que haga
                                # falta pulsar aparte "Centrar mapa general" - pedido explicito
                                # del usuario, misma finca que se esta consultando de cerca
                                st.session_state["foco_ranch_id"] = aviso["ranch_id"]
                                st.session_state[key_expander_abierto] = True
                                st.rerun()

                        # meteo: mismos datos (Open-Meteo) que la seccion "Condiciones
                        # meteorologicas" del informe PDF, pero disponibles directamente en la
                        # app sin tener que generar el PDF entero - bajo peticion explicita de
                        # este boton (no automatico al desplegar), igual que el mapa/PDF, para no
                        # disparar una llamada de red por cada aviso en cada rerun. La llamada a
                        # Open-Meteo se hace UNA VEZ al pulsar el boton (con spinner, dentro del
                        # propio click) y el resultado se cachea en session_state - sin esto, un
                        # rerun cualquiera de la pagina (p.ej. otro boton de otra tarjeta) volvia
                        # a llamar a Open-Meteo cada vez que esta seccion estaba visible, dando
                        # la sensacion de que "tarda mucho" sin ningun aviso de carga entretanto.
                        key_meteo_visible = f"meteo_visible_{aviso['ranch_id']}"
                        key_meteo_datos = f"meteo_datos_{aviso['ranch_id']}"
                        if key_meteo_visible not in st.session_state:
                            st.session_state[key_meteo_visible] = False
                        mostrar_meteo = st.session_state[key_meteo_visible]
                        with col_meteo_btn:
                            if st.button(
                                "Ocultar meteorología"if mostrar_meteo else "Ver meteorología",
                                key=f"toggle_meteo_{aviso['ranch_id']}", width="stretch",
                                help="Viento, temperatura y humedad recientes en la finca (Open-Meteo) - los mismos datos que salen en el informe PDF.",
                            ):
                                nuevo_estado = not mostrar_meteo
                                if nuevo_estado and key_meteo_datos not in st.session_state:
                                    with st.spinner("Consultando meteorología..."):
                                        centroide = rancho_row["geometry"].centroid
                                        # 72h (no 24h): la precipitacion acumulada que se muestra
                                        # abajo es a 72h, hace falta pedir esa ventana entera -
                                        # las graficas de evolucion se quedan con las ultimas 24h
                                        # de este mismo dataframe, sin pedirlas aparte. Temperatura/
                                        # humedad/precipitacion SI tiene sentido pedirlas en la
                                        # finca (son las condiciones de fondo de la propia finca)
                                        try:
                                            meteo_72h = obtener_meteo_reciente(
                                                    centroide.y, centroide.x, horas=72, zona_horaria=zona_de(rancho_row),
                                                )
                                            motivo_sin_meteo = None
                                        except Exception as e:
                                            meteo_72h, motivo_sin_meteo = None, f"{type(e).__name__}: {e}"
                                        # el VIENTO, en cambio, se pide en la ubicacion del FOCO,
                                        # no de la finca: lo que importa para saber si el fuego
                                        # avanza hacia la finca es hacia donde sopla el viento
                                        # justo donde esta ardiendo, no en la finca - pueden ser
                                        # direcciones bastante distintas (terreno, microclima
                                        # local...) y el viento en la finca no dice nada sobre
                                        # hacia donde empuja el fuego
                                        try:
                                            meteo_foco_6h = obtener_meteo_reciente(
                                                aviso["hotspot_lat"], aviso["hotspot_lon"], horas=6, zona_horaria=zona_de(rancho_row),
                                            )
                                            motivo_sin_viento = None
                                        except Exception as e:
                                            meteo_foco_6h, motivo_sin_viento = None, f"{type(e).__name__}: {e}"
                                        st.session_state[key_meteo_datos] = (
                                            meteo_72h, motivo_sin_meteo, meteo_foco_6h, motivo_sin_viento,
                                        )
                                st.session_state[key_meteo_visible] = nuevo_estado
                                st.session_state[key_expander_abierto] = True
                                st.rerun()

                        # informe PDF: flujo en 2 pasos (generar -> descargar), igual que el
                        # mapa, para no reconstruirlo en cada rerun mientras el aviso esta
                        # desplegado - genera llamadas de red propias (Open-Meteo + teselas de
                        # satelite), mas lento que el mini-mapa, de ahi mantenerlo aparte
                        key_pdf = f"pdf_bytes_{aviso['ranch_id']}"
                        with col_pdf_btn:
                            if st.button("Generar informe PDF", key=f"gen_pdf_{aviso['ranch_id']}", width="stretch"):
                                with st.spinner("Generando informe PDF (mapas + meteo)..."):
                                    hs_mismo_fuego = _hotspots_mismo_fuego_de(aviso, hotspots)
                                    hs_vista_general = _hotspots_vista_general_de(rancho_row, hotspots)
                                    st.session_state[key_pdf] = generar_pdf_aviso(
                                        rancho_row, aviso, hs_cercanos, hs_mismo_fuego, hs_vista_general,
                                    )
                                st.session_state[key_expander_abierto] = True
                            if key_pdf in st.session_state:
                                st.download_button(
                                    "Descargar informe PDF", data=st.session_state[key_pdf],
                                    file_name=f"informe_incendio_{aviso['ranch_name']}.pdf".replace(" ", "_"),
                                    mime="application/pdf", key=f"dl_pdf_{aviso['ranch_id']}", width="stretch",
                                )

                        if st.session_state[key_mapa_visible]:
                            # nota: la ultima posicion de los animales (obtener_ultimas_posiciones,
                            # src/ranches.py) se quito de este repo publico - requiere BD en vivo,
                            # que este repo no tiene por diseno; se mantiene en la copia interna
                            # ixo-geospacial, con acceso a la BD de produccion
                            m_mini = _mapa_mini_aviso(rancho_row, aviso, hs_cercanos)
                            st_folium(m_mini, width=None, height=480, returned_objects=[], key=f"mapa_ranking_{aviso['ranch_id']}")

                        if st.session_state[key_meteo_visible] and key_meteo_datos in st.session_state:
                            # datos ya obtenidos (y cacheados en session_state) al pulsar el
                            # boton de arriba - no se vuelve a llamar a Open-Meteo en cada rerun.
                            # Temperatura/humedad/precipitacion en la finca (condiciones de
                            # fondo de la propia finca); el VIENTO en la ubicacion del FOCO, no
                            # de la finca - lo que importa para saber si el fuego avanza hacia la
                            # finca es hacia donde sopla el viento justo donde esta ardiendo, que
                            # puede ser una direccion bastante distinta a la de la finca (terreno,
                            # microclima local...). Mismo criterio que src/pdf_report.py.
                            meteo_72h, motivo_sin_meteo, meteo_foco_6h, motivo_sin_viento = st.session_state[key_meteo_datos]
                            centroide = rancho_row["geometry"].centroid
                            bearing_foco_a_finca = bearing_deg(
                                aviso["hotspot_lat"], aviso["hotspot_lon"], centroide.y, centroide.x,
                            )
                            # rumbo inverso (desde la finca hacia el foco) - para marcar con una
                            # estrella en el radar de viento donde esta el foco activo, igual
                            # que en el informe PDF
                            bearing_finca_a_foco = bearing_deg(
                                centroide.y, centroide.x, aviso["hotspot_lat"], aviso["hotspot_lon"],
                            )
                            hay_meteo = meteo_72h is not None and not meteo_72h.empty
                            hay_viento = meteo_foco_6h is not None and not meteo_foco_6h.empty
                            viento = interpretar_viento(meteo_foco_6h, bearing_foco_a_finca) if hay_viento else interpretar_viento(None, None)

                            st.markdown("** Condiciones meteorológicas**")
                            if viento["frase_velocidad"]:
                                st.markdown(f"**{viento['frase_velocidad']}**")
                            if viento["frase_direccion"]:
                                st.caption(viento["frase_direccion"])
                            if hay_viento:
                                st.caption(
                                    "Velocidad y dirección del viento medidas en la ubicación del foco "
                                    "más cercano, no en la finca — el viento puede soplar en otra dirección "
                                    "en la finca por el terreno o el microclima local."
                                )

                            if hay_meteo:
                                temp_ahora = meteo_72h["temp_c"].iloc[-1]
                                humedad_ahora = meteo_72h["humedad_pct"].iloc[-1]
                                racha_media_2h = meteo_foco_6h["rafaga_kmh"].tail(2).mean() if hay_viento else None
                                precip_72h = meteo_72h["precipitacion_mm"].sum()

                                cm1, cm2, cm3, cm4 = st.columns(4)
                                cm1.metric("Temp. ahora (finca)", f"{temp_ahora:.0f}°C")
                                cm2.metric("Humedad ahora (finca)", f"{humedad_ahora:.0f}%")
                                cm3.metric(
                                    "Racha viento (2h, en el foco)",
                                    f"{racha_media_2h:.0f} km/h" if racha_media_2h is not None else "—",
                                )
                                cm4.metric("Precipitación (72h, finca)", f"{precip_72h:.1f} mm")
                                if humedad_ahora < 30:
                                    st.caption("La humedad relativa es baja, lo que favorece la propagación del fuego.")

                                # graficas de evolucion de las ultimas 24h (subconjunto de las
                                # 72h ya pedidas para la precipitacion acumulada de arriba, no
                                # hace falta una llamada aparte) - viento (radar) y temperatura+
                                # humedad juntas en un solo grafico de dos ejes
                                st.caption("Evolución de las últimas 24h:")
                                grafico_24h = meteo_72h.tail(24)
                                gv1, gv2 = st.columns(2, gap="large")
                                with gv1:
                                    # radar/brujula de viento interactivo (Plotly, con zoom/hover
                                    # al pasar el raton) - a diferencia del informe PDF, que usa
                                    # una imagen PNG estatica (matplotlib), aqui se puede
                                    # interactuar igual que con las graficas de linea de al lado.
                                    # Datos del FOCO, no de la finca (ver comentario mas arriba)
                                    if hay_viento:
                                        fig_viento = _grafico_viento_interactivo(meteo_foco_6h, bearing_foco_a_finca, bearing_finca_a_foco)
                                        st.plotly_chart(fig_viento, width="stretch", key=f"viento_radar_{aviso['ranch_id']}")
                                    else:
                                        st.caption("No se han podido obtener datos de viento en el foco.")
                                        if motivo_sin_viento:
                                            st.caption(f"Motivo técnico: {motivo_sin_viento}")
                                with gv2:
                                    # temperatura y humedad en el MISMO grafico (dos ejes Y) -
                                    # igual que _grafico_meteo_24h del informe PDF, para poder
                                    # comparar de un vistazo si suben/bajan juntas o al reves
                                    fig_temp_hum = _grafico_temp_humedad_interactivo(grafico_24h)
                                    st.plotly_chart(fig_temp_hum, width="stretch", key=f"temp_hum_{aviso['ranch_id']}")
                            else:
                                st.warning("No se han podido obtener datos meteorológicos recientes para esta zona.")
                                if motivo_sin_meteo:
                                    st.caption(f"Motivo técnico: {motivo_sin_meteo}")

    # ---- LISTA DE GANADERIAS EN RIESGO (mismas que el ranking) ----
    with tab_lista:
        with st.container(height=PANEL_HEIGHT, border=False):
            if avisos_filtrados is None or avisos_filtrados.empty:
                st.info("Ninguna ganadería con foco activo dentro de los filtros actuales.")
            else:
                st.caption("Mismas ganaderías que el ranking de riesgo. Encabezados de columna: clic para ordenar.")

                tabla_lista = avisos_filtrados.copy()
                tabla_lista["estado_foco"] = tabla_lista["ultima_deteccion"].apply(
                    lambda ud: _estado_foco(ud)[2]
                )

                columnas_lista = ["ranch_name", "customer_name", "customer_phone", "zona_nombre",
                                   "tipo_ganaderia", "region", "distance_km", "direction_es",
                                   "risk_level", "ring", "estado_foco", "lugar", "acq_datetime"]
                if ES_LATAM:
                    columnas_lista.insert(5, "pais")
                tabla_lista = tabla_lista[columnas_lista].rename(columns={
                    "ranch_name": "Ganadería", "customer_name": "Cliente", "customer_phone": "Teléfono",
                    "zona_nombre": "Zona", "tipo_ganaderia": "Tipo", "pais": "País", "region": "Región",
                    "distance_km": "Distancia (km)", "direction_es": "Dirección", "risk_level": "Riesgo",
                    "ring": "Anillo", "estado_foco": "Estado", "lugar": "Localización del foco",
                    "acq_datetime": "Detección (UTC)",
                })
                tabla_lista["_orden"] = tabla_lista["Riesgo"].map(ORDEN_RIESGO)
                tabla_lista["_urgencia"] = tabla_lista["Estado"].map(ORDEN_URGENCIA).fillna(4)
                tabla_lista = tabla_lista.sort_values(
                    ["_orden", "_urgencia", "Distancia (km)"]
                ).drop(columns=["_orden", "_urgencia"])

                st.dataframe(tabla_lista, width="stretch", height=PANEL_HEIGHT - 90)

                st.download_button(
                    "Descargar (CSV)",
                    data=tabla_lista.to_csv(index=False).encode("utf-8-sig"),
                    file_name=f"avisos_incendios{'_latam' if ES_LATAM else ''}_{datetime.now(timezone.utc):%Y%m%d_%H%M}.csv",
                    mime="text/csv",
                )

                # st.dataframe no admite botones dentro de sus filas - se anade debajo una
                # lista compacta con un boton de informe PDF real por cada ganaderia, mismas
                # filas que la tabla de arriba (ordenadas igual por nivel de riesgo/distancia)
                st.markdown("---")
                st.caption("Informe individual en PDF por ganadería:")
                lista_pdf = avisos_filtrados.copy()
                lista_pdf["_orden"] = lista_pdf["risk_level"].map(ORDEN_RIESGO)
                lista_pdf["_urgencia"] = lista_pdf["ultima_deteccion"].apply(_orden_urgencia)
                lista_pdf = lista_pdf.sort_values(["_orden", "_urgencia", "distance_km"]).reset_index(drop=True)

                for _, aviso_fila in lista_pdf.iterrows():
                    col_nombre, col_gen, col_dl = st.columns([3, 1.3, 1.3])
                    with col_nombre:
                        st.write(f"**{aviso_fila['ranch_name']}** — {aviso_fila['customer_name']} · {aviso_fila['risk_level']}")

                    rancho_fila = ranchos.loc[ranchos["ranch_id"] == aviso_fila["ranch_id"]].iloc[0]
                    key_pdf_fila = f"pdf_bytes_lista_{aviso_fila['ranch_id']}"
                    with col_gen:
                        if st.button("Generar", key=f"gen_pdf_lista_{aviso_fila['ranch_id']}", width="stretch"):
                            with st.spinner("Generando informe PDF..."):
                                hs_cercanos_fila = _hotspots_cercanos_de(rancho_fila, hotspots)
                                hs_mismo_fuego_fila = _hotspots_mismo_fuego_de(aviso_fila, hotspots)
                                hs_vista_general_fila = _hotspots_vista_general_de(rancho_fila, hotspots)
                                st.session_state[key_pdf_fila] = generar_pdf_aviso(
                                    rancho_fila, aviso_fila, hs_cercanos_fila, hs_mismo_fuego_fila,
                                    hs_vista_general_fila,
                                )
                    with col_dl:
                        if key_pdf_fila in st.session_state:
                            st.download_button(
                                "PDF", data=st.session_state[key_pdf_fila],
                                file_name=f"informe_incendio_{aviso_fila['ranch_name']}.pdf".replace(" ", "_"),
                                mime="application/pdf", key=f"dl_pdf_lista_{aviso_fila['ranch_id']}", width="stretch",
                            )
