import os
from pathlib import Path

from .mercado import ES_LATAM

ROOT_DIR = Path(__file__).resolve().parents[1]      # side_projects/alerta_incendios/
REPO_ROOT = ROOT_DIR.parents[1]                      # ixo-geospacial/
DATA_DIR = ROOT_DIR / "data"
OUTPUTS_DIR = ROOT_DIR / "outputs"

# origen de los datos de ranchos/clientes: "db" consulta produccion en vivo (uso local, requiere
# PGHOST/PGUSER/... en el entorno), "snapshot" lee un archivo local generado con
# scripts/exportar_snapshot.py - pensado para el despliegue publico, que no tiene acceso a la BD
# de produccion. Los datos de incendio (GEE) siguen siendo en tiempo real en ambos casos.
RANCHOS_DATA_SOURCE = os.getenv("RANCHOS_DATA_SOURCE", "db")
# LATAM usa su propio archivo (y su propia variable), para que los secrets de una app nunca
# puedan cargar las fincas de la otra
RANCHOS_SNAPSHOT_PATH = Path(
    os.getenv("RANCHOS_SNAPSHOT_LATAM_PATH", str(DATA_DIR / "ranchos_snapshot_latam.gpkg")) if ES_LATAM
    else os.getenv("RANCHOS_SNAPSHOT_PATH", str(DATA_DIR / "ranchos_snapshot.gpkg"))
)

# ID (de la URL) de una Google Sheet donde persistir el historial del ranking de riesgo entre
# reinicios del contenedor de Streamlit Community Cloud, que no tiene disco persistente propio -
# ver src/rank_history.py. Opcional: si no esta configurada, se usa un archivo JSON local
# (data/ranking_historial.json), valido en desarrollo local pero que se pierde en cada reinicio
# del contenedor en el despliegue publico.
RANK_HISTORY_SHEET_ID = os.getenv("RANK_HISTORY_SHEET_ID")

# Google Earth Engine - proyecto propio del usuario (credenciales ya presentes en esta maquina,
# ~/.config/earthengine/credentials). Sobreescribible via .env si se usa otro proyecto/cuenta.
GEE_PROJECT = os.getenv("GEE_PROJECT", "terrasetapp")

# ventana de deteccion (horas) - igual que WINDOW_HOURS del script GEE original
WINDOW_HOURS_DEFAULT = 72

SCALE_VIIRS = 375
SCALE_MODIS = 1000

# anillos de riesgo, identicos al script GEE original (riskFromRing)
RING_THRESHOLDS_KM = [3, 5, 10]
RING_RISK = {
    "Dentro (0 km)": "3/3",
    "0-3 km": "3/3",
    "3-5 km": "2/3",
    "5-10 km": "1/3",
}

# semaforo visto desde fuera hacia dentro: 5-10 km verde (menor riesgo), 3-5 km amarillo,
# 0-3 km / dentro rojo (mayor riesgo) - ver conversacion 2026-07-28
COLORS_RING = {
    "Dentro (0 km)": "#D20707",
    "0-3 km": "#D20707",
    "3-5 km": "#F4C210",
    "5-10 km": "#82A046",
}

CARDINAL_ES = {
    "N": "norte", "NE": "noreste", "E": "este", "SE": "sureste",
    "S": "sur", "SO": "suroeste", "O": "oeste", "NO": "noroeste",
}

# color de cada hotspot en el mapa segun su antiguedad (horas desde la deteccion): morado (recien
# detectado, foco mas caliente/urgente) -> rojo -> naranja -> amarillo -> verde oliva apagado ->
# gris (deteccion muy antigua dentro de la ventana consultada, probablemente ya extinguido) - mas
# umbrales pasadas las 24h porque la ventana de consulta llega hasta 168h (7 dias).
# Los cortes en 24h y 48h se reutilizan tal cual en src/risk.py (ESTADO_FOCO_ACTIVO_H/
# CONTROLADO_H) para que el color del punto en el mapa y el estado del foco (Activo/En
# seguimiento/Controlado) cambien exactamente a la vez - si tocas estos umbrales, revisa risk.py.
HOTSPOT_AGE_BINS_H = [6, 12, 24, 48, 72]
HOTSPOT_AGE_COLORS = {
    "≤6h": "#a21caf",
    "6-12h": "#D20707",
    "12-24h": "#f97316",
    "24-48h": "#F4C210",
    "48-72h": "#82A046",
    ">72h": "#8E8E8E",
}
