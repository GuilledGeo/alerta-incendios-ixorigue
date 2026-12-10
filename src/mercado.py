"""Todo lo que cambia entre la app de España (MERCADO=ES, por defecto) y la de LATAM
(MERCADO=LATAM, ver app_latam.py): paises, zona horaria de cada finca, nombres de
provincia/departamento y las areas de consulta de hotspots. El resto del codigo es comun."""
import json
import os
import re
from pathlib import Path
from zoneinfo import ZoneInfo

import pandas as pd
from shapely.geometry import box
from shapely.ops import unary_union

MERCADO = os.getenv("MERCADO", "ES").strip().upper()
ES_LATAM = MERCADO == "LATAM"

ZONA_HORARIA_DEFECTO = "Europe/Madrid"

# misma definicion de LATAM que ixo-qa-latam/latam.py y biblioteca_ixorigue/panel_data/clientes.py
PAISES_LATAM = {
    "AR": "Argentina", "BO": "Bolivia", "BR": "Brasil", "CL": "Chile", "CO": "Colombia",
    "CR": "Costa Rica", "CU": "Cuba", "DO": "Rep. Dominicana", "EC": "Ecuador", "SV": "El Salvador",
    "GT": "Guatemala", "HN": "Honduras", "MX": "México", "NI": "Nicaragua", "PA": "Panamá",
    "PY": "Paraguay", "PE": "Perú", "PR": "Puerto Rico", "UY": "Uruguay", "VE": "Venezuela",
}
# codigos no ISO que existen en la BD
ALIAS_PAIS = {"UR": "UY", "ME": "MX"}
# valores de Ranches.Country a consultar (incluye alias y CH, que se afina por zona horaria)
CODIGOS_BD_LATAM = sorted(set(PAISES_LATAM) | set(ALIAS_PAIS) | {"CH"})


def codigo_pais(pais, region=None, zona_horaria=None) -> str | None:
    """Codigo ISO del pais LATAM de una finca, o None si no es de LATAM. `region` es
    Ranches.Region en formato ISO 3166-2 (p.ej. "PY-19"), mas fiable que Ranches.Country: en la
    BD hay fincas de Paraguay marcadas como "PR" (Puerto Rico) y alguna española."""
    codigo = str(pais or "").strip().upper()
    codigo = ALIAS_PAIS.get(codigo, codigo)
    region = str(region or "").strip().upper()
    if codigo == "CH" and str(zona_horaria or "").startswith("America/"):
        codigo = "CL"
    if codigo == "PR" and region.startswith("PY-"):
        codigo = "PY"
    if region.startswith("ES-"):
        return None
    return codigo if codigo in PAISES_LATAM else None


# codigo ISO 3166-2 -> nombre, de los paises LATAM (archivo en vez de una dependencia nueva, para
# no obligar a la app de España a reinstalar librerias)
_REGIONES = json.loads(Path(__file__).with_name("regiones_latam.json").read_text(encoding="utf-8"))


def nombre_region(valor) -> str | None:
    """"AR-A" -> "Salta". Si no es un codigo ISO 3166-2 conocido se deja tal cual."""
    if valor is None or pd.isna(valor) or not str(valor).strip():
        return None
    valor = str(valor).strip()
    if re.fullmatch(r"[A-Z]{2}-[A-Z0-9]{1,3}", valor.upper()):
        return _REGIONES.get(valor.upper(), valor)
    return valor


def zona_horaria_valida(valor) -> str:
    try:
        ZoneInfo(str(valor))
        return str(valor)
    except Exception:
        return "UTC"


def zona_de(fila) -> str:
    """Zona horaria de una finca o aviso (columna `zona_horaria`) - los snapshots de España no
    la tienen y usan siempre Europe/Madrid."""
    valor = fila.get("zona_horaria") if fila is not None else None
    return valor if isinstance(valor, str) and valor else ZONA_HORARIA_DEFECTO


def formatear_local(momento: pd.Timestamp, zona: str, formato: str = "%Y-%m-%d %H:%M %Z") -> str:
    """strftime en la hora local de la finca. En America, %Z suele ser solo un desfase ("-03"):
    se escribe como "UTC-03" para que se entienda."""
    texto = momento.tz_convert(zona).strftime(formato)
    return re.sub(r"(?<= )([+-]\d{2}(\d{2})?)$", r"UTC\1", texto)


# margen (grados, ~20 km) alrededor de cada finca para no perder hotspots justo en el borde
MARGEN_CONSULTA = 0.2


def cajas_de_consulta(ranchos) -> tuple:
    """Areas (west, south, east, north) en las que pedir hotspots. España: una sola caja que
    envuelve todas las fincas. LATAM: una por grupo de fincas cercanas - una caja unica de
    Venezuela a Chile traeria millones de puntos de todo el continente."""
    if not ES_LATAM:
        b = ranchos.total_bounds
        return ((b[0] - MARGEN_CONSULTA, b[1] - MARGEN_CONSULTA, b[2] + MARGEN_CONSULTA, b[3] + MARGEN_CONSULTA),)
    cajas = [
        box(g.bounds[0] - MARGEN_CONSULTA, g.bounds[1] - MARGEN_CONSULTA,
            g.bounds[2] + MARGEN_CONSULTA, g.bounds[3] + MARGEN_CONSULTA)
        for g in ranchos.geometry
    ]
    # se funden las cajas solapadas hasta que ninguna toque a otra, para no pedir dos veces lo
    # mismo (ni contar dos veces el mismo hotspot)
    while True:
        union = unary_union(cajas)
        partes = list(getattr(union, "geoms", [union]))
        nuevas = [box(*p.bounds) for p in partes]
        if len(nuevas) == len(cajas):
            return tuple(sorted(tuple(round(v, 4) for v in c.bounds) for c in nuevas))
        cajas = nuevas


def dentro_de_cajas(df: pd.DataFrame, cajas) -> pd.DataFrame:
    """Filas de `df` (columnas longitude/latitude) que caen en alguna de las cajas."""
    mascara = pd.Series(False, index=df.index)
    for oeste, sur, este, norte in cajas:
        mascara |= df["longitude"].between(oeste, este) & df["latitude"].between(sur, norte)
    return df[mascara]
