"""Kit de marca CowPro: Figtree y colores en matplotlib, seaborn, plotly, reportlab y Streamlit.

Copia autocontenida (la reparte biblioteca_ixorigue/marca/aplicar_marca.py): no editar aquí, editar en marca/kit/.
"""
from __future__ import annotations

import importlib.util
import re
from pathlib import Path

VERDE, VERDE_OSCURO, LIMA, NEGRO = "#82A046", "#375218", "#E3FF7E", "#303030"
GRIS_TEXTO, GRIS_ETIQUETA, GRIS_BORDE, GRIS_CAMPO = "#606060", "#8E8E8E", "#D2D4D4", "#E8EAEA"
FONDO_SUAVE, BLANCO, AVISO, ERROR, INFO = "#F8F8F8", "#FFFFFF", "#F4C210", "#D20707", "#2C8DED"
SERIES = [VERDE, VERDE_OSCURO, GRIS_ETIQUETA, INFO, AVISO, NEGRO, GRIS_BORDE]

FUENTES = Path(__file__).resolve().parent / "fonts"
URL_FUENTE = "https://fonts.googleapis.com/css2?family=Figtree:wght@400;500;600;700&display=swap"
_hecho = False


def _hay(mod: str) -> bool:
    return importlib.util.find_spec(mod) is not None


def _matplotlib() -> None:
    import matplotlib as mpl
    from cycler import cycler
    from matplotlib import font_manager
    for ttf in FUENTES.glob("*.ttf"):
        font_manager.fontManager.addfont(str(ttf))
    mpl.rcParams.update({
        "font.family": ["Figtree", "DejaVu Sans"], "font.sans-serif": ["Figtree", "DejaVu Sans"],
        "text.color": NEGRO, "axes.labelcolor": GRIS_TEXTO, "axes.edgecolor": GRIS_BORDE,
        "axes.titlecolor": NEGRO, "axes.titleweight": "bold", "xtick.color": GRIS_TEXTO, "ytick.color": GRIS_TEXTO,
        "grid.color": GRIS_CAMPO, "axes.prop_cycle": cycler(color=SERIES), "legend.frameon": False,
        "pdf.fonttype": 42,
    })


def _plotly() -> None:
    import plotly.graph_objects as go
    import plotly.io as pio
    pio.templates["cowpro"] = go.layout.Template(layout={
        "font": {"family": "Figtree, sans-serif", "color": NEGRO}, "colorway": SERIES,
        "paper_bgcolor": BLANCO, "plot_bgcolor": BLANCO,
        "xaxis": {"gridcolor": GRIS_CAMPO}, "yaxis": {"gridcolor": GRIS_CAMPO}})
    pio.templates.default = "plotly+cowpro"


def _reportlab() -> None:
    from reportlab import rl_config
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.ttfonts import TTFont
    reg, bold = FUENTES / "Figtree-Regular.ttf", FUENTES / "Figtree-Bold.ttf"
    pdfmetrics.registerFont(TTFont("Figtree", str(reg)))
    pdfmetrics.registerFont(TTFont("Figtree-Bold", str(bold)))
    pdfmetrics.registerFontFamily("Figtree", normal="Figtree", bold="Figtree-Bold",
                                  italic="Figtree", boldItalic="Figtree-Bold")
    rl_config.canvas_basefontname = "Figtree"


_SIGNOS = {"\U0001F534": "\u25CF", "\U0001F7E0": "\u25D0", "\U0001F7E1": "\u25CB", "\U0001F7E2": "\u25CF", "\u2705": "\u2713", "\u274C": "\u2717"}
_EMOJI = re.compile("(?:[\U0001F000-\U0001FAFF\u2753\u2757\u26A0\u26A1\u26D4\u2B50\u2728\u23F0\u231B\u23F3\u2B06\u2B07\u2611\u274E]\uFE0F?\u200D?)+ ?")


def sin_emojis(s):
    """Texto para el usuario final sin emojis (los estados pasan a signos de línea). No altera la lógica interna."""
    if not isinstance(s, str):
        return s
    for a, b in _SIGNOS.items():
        s = s.replace(a, b)
    return _EMOJI.sub("", s)


def aplicar() -> None:
    """Estilo de marca en las librerías instaladas. Seguro de llamar varias veces."""
    global _hecho
    if _hecho:
        return
    _hecho = True
    for mod, fn in (("matplotlib", _matplotlib), ("plotly", _plotly), ("reportlab", _reportlab)):
        if _hay(mod):
            try:
                fn()
            except Exception as e:  # el estilo nunca debe tumbar un informe
                print(f"cowpro_marca: sin estilo en {mod}: {e}")


def streamlit() -> None:
    """Figtree y formas de marca en una app Streamlit. Llamar después de set_page_config."""
    import streamlit as st
    st.markdown(
        f"<style>@import url('{URL_FUENTE}');"
        "html,body,.stApp,.stApp h1,.stApp h2,.stApp h3,.stApp h4,.stApp p,.stApp label,.stApp li,.stApp td,.stApp th,"
        ".stApp button,.stApp input,.stApp textarea,.stApp div[data-baseweb]{font-family:Figtree,sans-serif!important}"
        "*{box-shadow:none!important;text-shadow:none!important}</style>",
        unsafe_allow_html=True)
