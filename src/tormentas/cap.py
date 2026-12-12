"""Avisos oficiales de tormentas en formato CAP (Common Alerting Protocol) de los servicios
meteorologicos de LATAM. Cada pais publica un indice RSS/Atom con un enlace a un XML CAP por aviso;
aqui se leen todos con el mismo codigo, se filtran los de tormenta y se dejan en un DataFrame con
la geometria del area afectada (poligono) para cruzarla con las fincas.

Los CAP son inmutables: se guardan en disco por URL y solo se descargan los nuevos."""
import hashlib
import re
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from pathlib import Path

import pandas as pd
from shapely.geometry import MultiPolygon, Point, Polygon
from shapely.ops import unary_union

CACHE_DIR = Path(__file__).resolve().parents[2] / "data" / "cache_tormentas" / "cap"
UA = {"User-Agent": "cowpro-alerta-tormentas/0.1"}
DIAS_ATRAS = 2  # avisos mas antiguos que esto no se descargan (los vigentes son siempre recientes)
MAX_SIN_FECHA = 120

# feeds oficiales (lista de la OMM, SWIC). Bolivia, Peru y Venezuela del Alert Hub de la OMM
# estan descartados: sus feeds solo traen avisos de ejemplo de 2015 (comprobado 2026-12-12).
FEEDS = [
    {"pais": "PY", "nombre": "DMH Paraguay", "urls": ["https://cap-sources.s3.amazonaws.com/py-dmh-es/rss.xml"]},
    {"pais": "AR", "nombre": "SMN Argentina", "urls": ["https://ssl.smn.gob.ar/CAP/AR.php",
                                                       "https://ssl.smn.gob.ar/feeds/CAP/avisocortoplazo/rss_acpCAP.xml"]},
    {"pais": "UY", "nombre": "INUMET Uruguay", "urls": ["https://www.inumet.gub.uy/reportes/riesgo/rss.xml"]},
    {"pais": "CL", "nombre": "DMC Chile", "urls": ["https://archivos.meteochile.gob.cl/portaldmc/rss/rss.php"]},
    {"pais": "BR", "nombre": "INMET Brasil", "urls": ["https://apiprevmet3.inmet.gov.br/avisos/rss"]},
    {"pais": "MX", "nombre": "SMN México", "urls": ["https://smn.conagua.gob.mx/tools/PHP/feedsmn/cap.php"]},
    {"pais": "CO", "nombre": "IDEAM Colombia", "urls": ["https://alertascap.ideam.gov.co/ospa/xml"]},
    {"pais": "EC", "nombre": "INAMHI Ecuador", "urls": ["https://cap-sources.s3.amazonaws.com/ec-inamhi-es/rss.xml"]},
]

SEVERIDAD_ORDEN = {"Extreme": 3, "Severe": 2, "Moderate": 1, "Minor": 0, "Unknown": 0}
SEVERIDAD_ES = {"Extreme": "Extrema", "Severe": "Severa", "Moderate": "Moderada", "Minor": "Menor", "Unknown": "Sin dato"}

# peligro de tormenta segun el texto del evento/titular; el orden importa (el primero que coincide)
_PELIGROS = [
    ("Tornado", r"tornado|tromba|embudo"),
    ("Ciclón / frente", r"cicl[oó]n|hurac[aá]n|tormenta tropical|depresi[oó]n tropical|\bfrente\b|temporal|ciclone"),
    ("Granizo", r"granizo|granizada|granizad"),
    ("Tormenta", r"tormenta|tempestad|el[eé]ctric|rayo|thunder|storm"),
    ("Viento", r"viento|r[aá]faga|vendaval|ventisca|zonda|vento|wind"),
    ("Lluvia", r"lluvia|precipitaci|chubasco|aguacero|chuva|diluvio|rain"),
    ("Inundación", r"inundaci|crecida|desborde|alagamento|flood"),
]
_NO_TORMENTA = r"incendio|forest fire|helada|fr[ií]o|nevada|nieve|calor|temperatura|niebla|oleaje|marejada|sequ[ií]a|polvo|friagem|onda de"


_ESPERA = threading.Semaphore(4)  # descargas simultaneas como mucho: los servicios oficiales limitan (429)
_BLOQUEO: dict[str, float] = {}  # servidor -> instante (time.time()) hasta el que no se le pide nada
PAUSA_429_S = 180
_RITMO = threading.Lock()
_ULTIMA: dict[str, float] = {}


def servidores_pausados() -> dict[str, int]:
    """Servidores que han pedido frenar (429) y segundos que faltan para volver a intentarlo."""
    ahora = time.time()
    return {h: int(t - ahora) for h, t in _BLOQUEO.items() if t > ahora}


def _get(url: str, timeout: int = 30) -> bytes:
    """GET educado: pocas descargas a la vez y, si el servidor pide frenar (429/503), se deja de
    pedirle durante unos minutos en vez de insistir (insistir alarga el bloqueo)."""
    host = urllib.parse.urlparse(url).netloc
    if _BLOQUEO.get(host, 0) > time.time():
        raise RuntimeError(f"{host} pidió frenar (429); se reintenta en unos minutos")
    try:
        with _ESPERA:
            with _RITMO:  # separa las peticiones al mismo servidor (~3 por segundo en total)
                hueco = _ULTIMA.get(host, 0) + 0.3 - time.time()
                if hueco > 0:
                    time.sleep(hueco)
                _ULTIMA[host] = time.time()
            return urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=timeout).read()
    except urllib.error.HTTPError as e:
        if e.code in (429, 503):
            try:
                pausa = float(e.headers.get("Retry-After", PAUSA_429_S))
            except ValueError:
                pausa = PAUSA_429_S
            _BLOQUEO[host] = time.time() + min(max(pausa, 60), 900)
        raise


def _indice_bytes(url: str) -> bytes:
    """Indice RSS/Atom con copia en disco de 3 min (varias sesiones no repiten la peticion) y, si el
    servicio falla, la ultima copia aunque sea vieja."""
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    f = CACHE_DIR / ("idx_" + hashlib.sha1(url.encode()).hexdigest() + ".xml")
    if f.exists() and time.time() - f.stat().st_mtime < 180:
        return f.read_bytes()
    try:
        b = _get(url)
        f.write_bytes(b)
        return b
    except Exception:
        if f.exists():
            return f.read_bytes()
        raise


def _loc(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def _hijos(e, nombre):
    return [c for c in e if _loc(c.tag) == nombre]


def _texto(e, nombre) -> str:
    for c in e.iter():
        if _loc(c.tag) == nombre and c.text and c.text.strip():
            return c.text.strip()
    return ""


def _fecha(valor: str):
    if not valor:
        return None
    try:
        return pd.Timestamp(valor).tz_convert("UTC") if pd.Timestamp(valor).tzinfo else pd.Timestamp(valor, tz="UTC")
    except Exception:
        try:
            return pd.Timestamp(parsedate_to_datetime(valor)).tz_convert("UTC")
        except Exception:
            return None


def _fecha_en_url(url: str):
    m = re.search(r"(20\d{2})[-_]?(\d{2})[-_]?(\d{2})", url.rsplit("/", 1)[-1])
    if not m:
        return None
    try:
        return pd.Timestamp(int(m[1]), int(m[2]), int(m[3]), tz="UTC")
    except Exception:
        return None


def leer_indice(url: str) -> list[dict]:
    """Entradas (url del CAP, fecha si la hay) de un indice RSS o Atom."""
    raiz = ET.fromstring(_indice_bytes(url))
    salida = []
    for e in raiz.iter():
        if _loc(e.tag) not in ("item", "entry"):
            continue
        enlace = ""
        for c in _hijos(e, "link"):
            href = c.attrib.get("href") or (c.text or "").strip()
            if href and (not enlace or "cap" in c.attrib.get("type", "")):
                enlace = href
        if not enlace:
            for nombre in ("guid", "id"):
                v = _texto(e, nombre)
                if v.startswith("http"):
                    enlace = v
                    break
        if not enlace.startswith("http"):
            continue
        fecha = _fecha(_texto(e, "pubDate") or _texto(e, "updated")) or _fecha_en_url(enlace)
        salida.append({"url": enlace, "fecha": fecha})
    return salida


def _descargar_cap(url: str) -> bytes | None:
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    f = CACHE_DIR / (hashlib.sha1(url.encode()).hexdigest() + ".xml")
    if f.exists():
        return f.read_bytes()
    try:
        b = _get(url, 25)
    except Exception:
        return None
    if b"alert" in b[:3000].lower():
        f.write_bytes(b)
        return b
    return None


def _poligonos(area) -> list[Polygon]:
    salida = []
    for c in area:
        if _loc(c.tag) == "polygon" and c.text:
            try:
                pts = [tuple(map(float, p.split(",")))[::-1] for p in c.text.split()]
                if len(pts) >= 4:
                    g = Polygon(pts).buffer(0)
                    if not g.is_empty:
                        salida.append(g)
            except Exception:
                pass
        elif _loc(c.tag) == "circle" and c.text:
            try:
                centro, radio = c.text.split()
                lat, lon = map(float, centro.split(","))
                salida.append(Point(lon, lat).buffer(float(radio) / 111.2))
            except Exception:
                pass
    return salida


def clasificar_peligro(texto: str) -> str | None:
    t = texto.lower()
    if re.search(_NO_TORMENTA, t) and not re.search(r"tormenta|lluvia|granizo|viento|tempest", t):
        return None
    for nombre, patron in _PELIGROS:
        if re.search(patron, t):
            return nombre
    return None


def parsear_cap(raw: bytes, url: str, pais: str, fuente: str) -> list[dict]:
    try:
        raiz = ET.fromstring(raw)
    except ET.ParseError:
        return []
    ident = next((c.text.strip() for c in raiz if _loc(c.tag) == "identifier" and c.text), url)
    estado = next((c.text for c in raiz if _loc(c.tag) == "status"), "Actual")
    tipo = next((c.text for c in raiz if _loc(c.tag) == "msgType"), "Alert")
    enviado = _fecha(next((c.text for c in raiz if _loc(c.tag) == "sent"), ""))
    referencias = next((c.text for c in raiz if _loc(c.tag) == "references"), "") or ""
    refs = {r.split(",")[1] for r in referencias.split() if r.count(",") >= 2}
    infos = [c for c in raiz if _loc(c.tag) == "info"]
    # un solo idioma por aviso: el espanol si existe, si no el primero
    elegidos = [i for i in infos if _texto(i, "language").lower().startswith("es")] or infos[:1]
    filas = []
    for info in elegidos:
        evento = _texto(info, "event")
        titular = _texto(info, "headline")
        descripcion = _texto(info, "description")
        peligro = clasificar_peligro(f"{evento} {titular}") or clasificar_peligro(descripcion[:200])
        areas = [c for c in info if _loc(c.tag) == "area"]
        polis = [p for a in areas for p in _poligonos(a)]
        geom = unary_union(polis) if polis else None
        fin = _fecha(_texto(info, "expires"))
        ini = _fecha(_texto(info, "onset")) or _fecha(_texto(info, "effective")) or enviado
        if fin is None and ini is not None:
            fin = ini + pd.Timedelta(hours=24)
        filas.append({
            "id": ident, "reemplaza": refs, "estado": estado, "tipo_mensaje": tipo, "pais": pais,
            "fuente": fuente, "evento": evento or titular, "peligro": peligro, "titular": titular,
            "severidad": _texto(info, "severity") or "Unknown", "urgencia": _texto(info, "urgency"),
            "certeza": _texto(info, "certainty"), "descripcion": descripcion,
            "instruccion": _texto(info, "instruction"), "enviado": enviado, "inicio": ini, "fin": fin,
            "areas": "; ".join(_texto(a, "areaDesc") for a in areas if _texto(a, "areaDesc"))[:400],
            "emisor": _texto(info, "senderName"), "url": url, "geometry": geom,
        })
    return filas


def cargar_avisos() -> tuple[pd.DataFrame, pd.DataFrame]:
    """(avisos vigentes de tormenta, estado de cada fuente). Nunca lanza: un feed caido queda
    marcado en el estado y los demas siguen."""
    ahora = pd.Timestamp.now(tz="UTC")
    limite = ahora - pd.Timedelta(days=DIAS_ATRAS)
    estado, tareas = [], []
    for feed in FEEDS:
        t0 = time.time()
        entradas, error = [], None
        for u in feed["urls"]:
            try:
                entradas += leer_indice(u)
            except Exception as e:
                error = f"{type(e).__name__}: {str(e)[:80]}"
        vistos, utiles = set(), []
        for e in entradas:
            if e["url"] in vistos:
                continue
            vistos.add(e["url"])
            if e["fecha"] is None or e["fecha"] >= limite:
                utiles.append(e)
        sin_fecha = [e for e in utiles if e["fecha"] is None][:MAX_SIN_FECHA]
        utiles = [e for e in utiles if e["fecha"] is not None] + sin_fecha
        tareas += [(e["url"], feed) for e in utiles]
        estado.append({"pais": feed["pais"], "fuente": feed["nombre"], "indice_ok": error is None or bool(entradas),
                       "entradas": len(entradas), "recientes": len(utiles), "error": error,
                       "segundos": round(time.time() - t0, 1), "feed": feed["urls"][0]})

    def una(t):
        url, feed = t
        raw = _descargar_cap(url)
        return parsear_cap(raw, url, feed["pais"], feed["nombre"]) if raw else []

    filas = []
    with ThreadPoolExecutor(8) as ex:
        for r in ex.map(una, tareas):
            filas += r
    df = pd.DataFrame(filas)
    if df.empty:
        return df, pd.DataFrame(estado)
    df = df[df["estado"].str.lower().eq("actual")]
    cancelados = set().union(*df["reemplaza"].tolist()) if len(df) else set()
    df = df[~df["tipo_mensaje"].str.lower().eq("cancel") & ~df["id"].isin(cancelados)]
    df = df[df["fin"].notna() & (df["fin"] > ahora)]
    df = df.drop_duplicates("id")
    df["peligro_sin_clasificar"] = df["peligro"].isna()
    n_total = df.groupby("pais").size()
    df = df[df["peligro"].notna()].copy()
    n_storm = df.groupby("pais").size()
    est = pd.DataFrame(estado)
    est["vigentes_tormenta"] = est["pais"].map(n_storm).fillna(0).astype(int)
    est["vigentes_otros"] = (est["pais"].map(n_total).fillna(0) - est["vigentes_tormenta"]).astype(int)
    df["nivel_oficial"] = df["severidad"].map(SEVERIDAD_ORDEN).fillna(0).astype(int)
    df["activo"] = df["inicio"].isna() | (df["inicio"] <= ahora)
    df["con_geometria"] = df["geometry"].notna()
    return df.drop(columns=["reemplaza"]).reset_index(drop=True), est
