"""Imagen de nubes (infrarrojo, banda 13) de GOES-19 a traves de NASA GIBS: sirve como capa del
mapa para ver donde estan las tormentas ahora. GIBS la publica con unos 30 minutos de retraso."""
import urllib.request
from datetime import datetime, timedelta, timezone

BASE = "https://gibs.earthdata.nasa.gov/wmts/epsg3857/best/GOES-East_ABI_Band13_Clean_Infrared/default"
UA = {"User-Agent": "cowpro-alerta-tormentas/0.1"}


def ultima_imagen_ir() -> datetime | None:
    """Hora UTC de la imagen mas reciente disponible (prueba un tile pequeno hacia atras)."""
    ahora = datetime.now(timezone.utc).replace(second=0, microsecond=0)
    ahora -= timedelta(minutes=ahora.minute % 10)
    for atras in range(0, 12):
        t = ahora - timedelta(minutes=10 * atras)
        url = f"{BASE}/{t:%Y-%m-%dT%H:%M:00Z}/GoogleMapsCompatible_Level6/4/5/5.png"
        try:
            urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=15).read(10)
            return t
        except Exception:
            continue
    return None


def url_tiles(t: datetime) -> str:
    return f"{BASE}/{t:%Y-%m-%dT%H:%M:00Z}/GoogleMapsCompatible_Level6/{{z}}/{{y}}/{{x}}.png"


BASE_LLUVIA = "https://gibs.earthdata.nasa.gov/wmts/epsg3857/best/IMERG_Precipitation_Rate_30min/default"


def ultima_imagen_lluvia() -> datetime | None:
    """Hora UTC de la ultima imagen de lluvia (NASA IMERG, cada 30 min, unas 5 h de retraso)."""
    ahora = datetime.now(timezone.utc).replace(second=0, microsecond=0)
    ahora -= timedelta(minutes=ahora.minute % 30)
    for atras in range(0, 40):
        t = ahora - timedelta(minutes=30 * atras)
        url = f"{BASE_LLUVIA}/{t:%Y-%m-%dT%H:%M:00Z}/GoogleMapsCompatible_Level6/4/5/5.png"
        try:
            urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=15).read(10)
            return t
        except Exception:
            continue
    return None


def url_tiles_lluvia(t: datetime) -> str:
    return f"{BASE_LLUVIA}/{t:%Y-%m-%dT%H:%M:00Z}/GoogleMapsCompatible_Level6/{{z}}/{{y}}/{{x}}.png"
