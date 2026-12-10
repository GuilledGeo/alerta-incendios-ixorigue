import json
import os

import pandas as pd

from .config import DATA_DIR, RANK_HISTORY_SHEET_ID
from .mercado import ES_LATAM

# guarda, por ganaderia, la posicion Y la flecha (tipo/delta) del ULTIMO CAMBIO REAL de puesto en
# el ranking de riesgo de app.py - ver conversacion 2026-07-28/29. Mientras la posicion no cambie
# respecto a ese ultimo cambio real, se seguimos devolviendo la MISMA flecha (no un "se mantiene"
# neutro): el usuario prefiere ver "sigue subida desde la ultima vez que se movio" antes que ver
# la flecha desaparecer nada mas dejar de moverse durante un ciclo. Solo se sobreescribe el
# estado guardado de una ganaderia cuando de verdad cambia de puesto.
_SUFIJO = "_latam" if ES_LATAM else ""
RANK_HISTORY_PATH = DATA_DIR / f"ranking_historial{_SUFIJO}.json"

# si RANK_HISTORY_SHEET_ID esta configurada, el historial se guarda en esa Google Sheet en vez
# de en el archivo local - Streamlit Community Cloud no tiene disco persistente, y sin esto el
# ranking se resetea cada vez que el contenedor se reinicia (duerme por inactividad o se
# redespliega). Un unico worksheet con el JSON entero en una celda basta, no hace falta una fila
# por rancho.
_HOJA_NOMBRE = f"ranking_historial{_SUFIJO}"
_CELDA = "A1"


def _cliente_sheets():
    """Cliente gspread autenticado con la MISMA cuenta de servicio ya usada para Google Earth
    Engine (GEE_SERVICE_ACCOUNT_EMAIL/GEE_SERVICE_ACCOUNT_KEY_JSON, ver src/gee_hotspots.py) -
    solo hace falta ademas: 1) habilitar la Google Sheets API en el mismo proyecto de GCP, y
    2) compartir la hoja (RANK_HISTORY_SHEET_ID) con ese email como Editor. Devuelve None si
    RANK_HISTORY_SHEET_ID no esta configurada o faltan las credenciales - en ese caso se usa el
    archivo local (ver mas abajo)."""
    if not RANK_HISTORY_SHEET_ID:
        return None
    sa_email = os.getenv("GEE_SERVICE_ACCOUNT_EMAIL")
    sa_key_json = os.getenv("GEE_SERVICE_ACCOUNT_KEY_JSON")
    if not (sa_email and sa_key_json):
        return None

    import gspread
    from google.oauth2.service_account import Credentials

    info = json.loads(sa_key_json)
    credenciales = Credentials.from_service_account_info(
        info, scopes=["https://www.googleapis.com/auth/spreadsheets"],
    )
    return gspread.authorize(credenciales)


def _abrir_hoja(cliente):
    import gspread

    spreadsheet = cliente.open_by_key(RANK_HISTORY_SHEET_ID)
    try:
        return spreadsheet.worksheet(_HOJA_NOMBRE)
    except gspread.WorksheetNotFound:
        return spreadsheet.add_worksheet(title=_HOJA_NOMBRE, rows=1, cols=1)


def _cargar_historial() -> tuple[dict, bool]:
    """Devuelve (historial, fallo_lectura). `fallo_lectura=True` indica que hubo un error REAL
    leyendo Google Sheets (cuota agotada, hipo de red, JSON corrupto...) - en ese caso el
    historial devuelto es un placeholder vacio, solo para poder seguir mostrando algo en pantalla
    en este render, pero el llamante NUNCA debe usarlo para sobreescribir el historial guardado.
    Bug real corregido el 29-jul-2026: antes, un fallo de lectura simplemente PUNTUAL (nada que
    ver con que de verdad no hubiera historial) se trataba exactamente igual que "primer
    arranque", y como calcular_cambios_ranking() siempre sobreescribe el historial cuando ve
    cambios, eso BORRABA PARA SIEMPRE el historial real bueno con un estado "todo nuevo" en
    cuanto Google Sheets fallaba una sola vez en leer - convirtiendo un problema transitorio de
    red en una perdida de datos permanente e irreversible."""
    try:
        cliente = _cliente_sheets()
    except Exception as e:
        cliente = None
        print(f"[rank_history] fallo autenticando con Google Sheets: {type(e).__name__}: {e}")

    if cliente is not None:
        try:
            valor = _abrir_hoja(cliente).acell(_CELDA).value
            historial = json.loads(valor) if valor else {"fetched_at": None, "ranks": {}}
            return historial, False
        except Exception as e:
            # Google Sheets esta configurada pero ha fallado la lectura esta vez (rate limit,
            # hoja no compartida con la cuenta de servicio, sin red, JSON corrupto...) - NO se
            # cae al archivo local (en el despliegue publico ademas casi nunca existira, al no
            # tener disco persistente): confundir esto con "no hay historial" es precisamente
            # el bug de mas arriba. Se marca como fallo para que el llamante no persista nada.
            print(f"[rank_history] fallo leyendo historial de Google Sheets: {type(e).__name__}: {e}")
            return {"fetched_at": None, "ranks": {}}, True

    if not RANK_HISTORY_PATH.exists():
        return {"fetched_at": None, "ranks": {}}, False
    try:
        return json.loads(RANK_HISTORY_PATH.read_text(encoding="utf-8")), False
    except Exception:
        return {"fetched_at": None, "ranks": {}}, True


def _guardar_historial(fetched_at_iso: str, ranks: dict) -> None:
    cuerpo = json.dumps({"fetched_at": fetched_at_iso, "ranks": ranks}, ensure_ascii=False)

    try:
        cliente = _cliente_sheets()
    except Exception as e:
        cliente = None
        print(f"[rank_history] fallo autenticando con Google Sheets: {type(e).__name__}: {e}")

    if cliente is not None:
        try:
            _abrir_hoja(cliente).update_acell(_CELDA, cuerpo)
            return  # guardado en Sheets con exito - no hace falta duplicar tambien en local
        except Exception as e:
            print(f"[rank_history] fallo escribiendo historial en Google Sheets: {type(e).__name__}: {e}")

    RANK_HISTORY_PATH.parent.mkdir(parents=True, exist_ok=True)
    RANK_HISTORY_PATH.write_text(cuerpo, encoding="utf-8")


def calcular_cambios_ranking(ranking_actual: pd.DataFrame, fetched_at) -> dict:
    """Compara el orden actual del ranking (ya ordenado por riesgo/urgencia/distancia, una fila
    por ganaderia) contra el puesto que tenia en el ULTIMO CAMBIO REAL guardado, y devuelve
    {ranch_id: (tipo, delta)} con tipo en {"nuevo", "sube", "baja"} - no existe un tipo "igual":
    mientras una ganaderia no cambie de puesto respecto a su ultimo cambio real, se repite tal
    cual la misma flecha que ya tenia (no desaparece ni se sustituye por un "se mantiene" neutro).
    Solo cuando de verdad cambia de puesto se actualiza tanto la flecha mostrada como el punto de
    referencia contra el que se comparara la proxima vez.

    `fetched_at` es el timestamp (UTC) de la consulta de hotspots vigente (src/config._cargar_
    hotspots* en app.py) - solo se usa para dejar constancia de cuando se guardo por ultima vez,
    no afecta a la logica de arriba.

    Si falla la LECTURA del historial (ver _cargar_historial), esta funcion sigue devolviendo
    algo mostrable ("nuevo" para todos, en el peor caso) pero NUNCA sobreescribe lo guardado -
    un fallo transitorio de Google Sheets no debe borrar el historial real bueno, se autocorrige
    solo en el proximo ciclo en el que la lectura funcione."""
    historial, fallo_lectura = _cargar_historial()
    previos = historial.get("ranks") or {}

    ranks_actuales = {str(rid): i + 1 for i, rid in enumerate(ranking_actual["ranch_id"])}

    cambios = {}
    nuevo_estado = {}
    hay_cambios_que_guardar = False
    for rid, rank_actual in ranks_actuales.items():
        prev = previos.get(rid)
        # formato antiguo (solo un int, sin flecha guardada) o ganaderia nunca vista: se trata
        # como si no hubiera historial previo, un unico "nuevo" de transicion
        prev_rank = prev.get("rank") if isinstance(prev, dict) else None

        if prev_rank is None:
            tipo, delta = "nuevo", None
        elif prev_rank > rank_actual:
            tipo, delta = "sube", prev_rank - rank_actual
        elif prev_rank < rank_actual:
            tipo, delta = "baja", rank_actual - prev_rank
        else:
            # sin cambio de puesto: se repite la ULTIMA flecha real guardada, no un "igual"
            tipo, delta = prev.get("tipo", "nuevo"), prev.get("delta")

        cambios[rid] = (tipo, delta)
        if prev_rank != rank_actual or prev is None:
            hay_cambios_que_guardar = True
        nuevo_estado[rid] = {"rank": rank_actual, "tipo": tipo, "delta": delta}

    if hay_cambios_que_guardar and not fallo_lectura:
        fetched_at_iso = fetched_at.isoformat() if fetched_at is not None else None
        _guardar_historial(fetched_at_iso, nuevo_estado)

    return cambios
