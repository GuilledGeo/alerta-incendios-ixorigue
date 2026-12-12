"""Informes PDF de la alerta de tormentas y de la alerta de inundaciones de una finca. Misma
estructura que el informe de incendios (src/pdf_report.py): cabecera, banner de riesgo, tabla
resumen, que es el informe, mapas de situacion, que esta pasando, condiciones meteorologicas y
aviso final. Sin recomendaciones: solo datos, ubicacion, avance y avisos oficiales."""
import math
from io import BytesIO
from pathlib import Path

import geopandas as gpd
import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import pandas as pd
from reportlab.lib import colors as rl
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import cm
from reportlab.platypus import (
    HRFlowable, Image, KeepTogether, PageBreak, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle,
)
from shapely.geometry import MultiPoint, Point

from ..mercado import formatear_local, zona_de
from . import cap
from . import rayos as ray
from .mensajes import _card, mensaje_inundacion, mensaje_tormenta

LOGO = Path(__file__).resolve().parents[2] / "logo_cowpro.png"
VERDE_OSCURO, GRIS, BORDE, SUAVE, TEXTO = "#375218", "#606060", "#D2D4D4", "#F8F8F8", "#303030"
NIVELES = {"3/3": ("#D20707", "#FFFFFF", "RIESGO MÁXIMO"), "2/3": ("#F4C210", "#303030", "RIESGO ALTO"),
           "1/3": ("#2C8DED", "#FFFFFF", "VIGILANCIA")}


# ------------------------------- mapas y graficas -------------------------------

def _png(fig) -> BytesIO:
    b = BytesIO()
    fig.savefig(b, format="png", dpi=170, bbox_inches="tight")
    plt.close(fig)
    b.seek(0)
    return b


def _a3857(geom):
    return gpd.GeoSeries([geom], crs=4326).to_crs(3857).iloc[0]


def _lienzo(lat, lon, radio_km, ancho, alto):
    fig, ax = plt.subplots(figsize=(ancho, alto))
    c = _a3857(Point(lon, lat))
    esc = 1 / math.cos(math.radians(lat))  # metros reales -> metros de Web Mercator
    r = radio_km * 1000 * esc
    ax.set_xlim(c.x - r, c.x + r)
    ax.set_ylim(c.y - r * alto / ancho, c.y + r * alto / ancho)
    ax.set_aspect("equal")
    ax.set_xticks([])
    ax.set_yticks([])
    return fig, ax, c, esc


def _fondo(ax):
    """Mapa base de calles (Esri); sin red se deja sin fondo en vez de romper el informe."""
    try:
        import contextily as ctx
        ctx.add_basemap(ax, source=ctx.providers.Esri.WorldStreetMap, crs="EPSG:3857", attribution=False)
    except Exception:
        pass


def _rellenar(ax, geom_ll, color, alpha=0.15, borde=None, lw=1.2, z=2):
    if geom_ll is None or isinstance(geom_ll, float):
        return
    g = _a3857(geom_ll)
    for p in getattr(g, "geoms", [g]):
        if p.geom_type == "Polygon":
            ax.fill(*p.exterior.xy, color=color, alpha=alpha, zorder=z)
            if borde:
                ax.plot(*p.exterior.xy, color=borde, lw=lw, zorder=z)


def _color_aviso(nivel) -> str:
    return {3: "#D20707", 2: "#F4C210"}.get(int(nivel), "#2C8DED")


def _dibujar_avisos(ax, av_f):
    for _, a in av_f.iterrows():
        c = _color_aviso(a["nivel_oficial"])
        _rellenar(ax, a["geometry"], c, borde=c)


def _dibujar_finca(ax, f, tam=70):
    geo = _a3857(f["geometry"])
    for p in getattr(geo, "geoms", [geo]):
        if p.geom_type == "Polygon":
            ax.fill(*p.exterior.xy, color="#82A046", alpha=0.85, ec="#375218", lw=1.5, zorder=6)
    c = _a3857(Point(float(f["lon"]), float(f["lat"])))
    ax.scatter([c.x], [c.y], s=tam, c="#375218", edgecolors="white", linewidths=1.5, zorder=7)


def _dibujar_celdas(ax, celdas, lat, lon, radio_km):
    for c in celdas:
        d = math.hypot((c["lat"] - lat) * 111.2, (c["lon"] - lon) * 111.2 * math.cos(math.radians(lat)))
        if d > radio_km * 1.4:
            continue
        try:
            hull = MultiPoint([(lo, la) for la, lo in c["puntos"]]).convex_hull.buffer(0.04)
            _rellenar(ax, hull, "#D20707", alpha=0.10, borde="#303030", lw=1.0, z=3)
        except Exception:
            pass
        if c.get("vel_kmh"):
            a = _a3857(Point(c["lon"], c["lat"]))
            b = _a3857(Point(c["lon"] + c["vx"] / (111.2 * math.cos(math.radians(c["lat"]))), c["lat"] + c["vy"] / 111.2))
            ax.annotate("", xy=(b.x, b.y), xytext=(a.x, a.y), zorder=5,
                        arrowprops=dict(arrowstyle="->", color="#303030", lw=1.8, ls="--"))


def _dibujar_rayos(ax, rayos, lat, lon, radio_km):
    r = ray.destellos_cerca(rayos, lat, lon, 60, radio_km)
    if r.empty:
        return
    pts = gpd.GeoSeries(gpd.points_from_xy(r["lon"], r["lat"]), crs=4326).to_crs(3857)
    edad = (pd.Timestamp.now(tz="UTC") - r["hora"]).dt.total_seconds() / 60
    col = ["#D20707" if e <= 10 else "#F4C210" if e <= 30 else "#2C8DED" for e in edad]
    ax.scatter(pts.x, pts.y, s=8, c=col, linewidths=0, zorder=4)


def _anillos(ax, c, esc, radios):
    for km, col in radios:
        circ = c.buffer(km * 1000 * esc)
        ax.plot(*circ.exterior.xy, color=col, lw=1.8, ls="--", zorder=5)
        ax.annotate(f"{km} km", (c.x + km * 1000 * esc * 0.71, c.y + km * 1000 * esc * 0.71), fontsize=9, color=TEXTO,
                    bbox=dict(fc="white", ec="none", alpha=0.8, pad=1), zorder=8)


def _leyenda_rayos(ax):
    ax.text(0.01, 0.01, "Rayos: rojo ≤10 min · amarillo 10-30 min · azul 30-60 min · flecha: avance estimado en 1 h",
            transform=ax.transAxes, fontsize=7.5, color=TEXTO, bbox=dict(fc="white", ec="none", alpha=0.85), zorder=9)


def _mapa_general_tormenta(f, rayos, celdas, av_f) -> BytesIO:
    lat, lon = float(f["lat"]), float(f["lon"])
    fig, ax, c, esc = _lienzo(lat, lon, 260, 7.4, 4.5)
    _dibujar_avisos(ax, av_f)
    _dibujar_rayos(ax, rayos, lat, lon, 330)
    _dibujar_celdas(ax, celdas, lat, lon, 260)
    _dibujar_finca(ax, f, 90)
    _fondo(ax)
    _leyenda_rayos(ax)
    return _png(fig)


def _mapa_anillos_tormenta(f, rayos, celdas, av_f) -> BytesIO:
    lat, lon = float(f["lat"]), float(f["lon"])
    fig, ax, c, esc = _lienzo(lat, lon, 125, 6.6, 6.0)
    _dibujar_avisos(ax, av_f)
    _anillos(ax, c, esc, ((25, "#D20707"), (50, "#F4C210"), (100, "#2C8DED")))
    _dibujar_rayos(ax, rayos, lat, lon, 140)
    _dibujar_celdas(ax, celdas, lat, lon, 125)
    _dibujar_finca(ax, f, 80)
    _fondo(ax)
    _leyenda_rayos(ax)
    return _png(fig)


def _mapa_inundacion(f, av_f, radio_km, anillos) -> BytesIO:
    lat, lon = float(f["lat"]), float(f["lon"])
    fig, ax, c, esc = _lienzo(lat, lon, radio_km, 7.0, 4.8)
    _dibujar_avisos(ax, av_f)
    _anillos(ax, c, esc, anillos)
    _dibujar_finca(ax, f, 90)
    _fondo(ax)
    return _png(fig)


def _eje_fecha(ax, fig):
    import matplotlib.dates as mdates
    ax.xaxis.set_major_formatter(mdates.DateFormatter('%d/%m %Hh' if False else '%d/%m'))
    fig.autofmt_xdate()
    ax.grid(axis="y", color=BORDE, lw=0.6)


def _graf_rayos(f, rayos) -> BytesIO | None:
    r = ray.destellos_cerca(rayos, float(f["lat"]), float(f["lon"]), 90, 100)
    if r.empty:
        return None
    zona = zona_de(f)
    r = r.assign(b=r["hora"].dt.floor("10min").dt.tz_convert(zona).dt.tz_localize(None))
    fig, ax = plt.subplots(figsize=(4.4, 3.4))
    for lim, c, n in ((100, "#8E8E8E", "≤100 km"), (50, "#D20707", "≤50 km")):
        s = r[r["dist_km"] <= lim].groupby("b").size()
        ax.bar(s.index, s.values, width=0.006, color=c, label=n)
    ax.set_ylabel("Rayos cada 10 min")
    ax.legend(fontsize=8)
    _eje_fecha(ax, fig)
    return _png(fig)


def _graf_pron_tormenta(df, zona) -> BytesIO | None:
    if df is None or df.empty:
        return None
    d = df.assign(h=df["hora"].dt.tz_convert(zona).dt.tz_localize(None))
    d = d[d["hora"] >= pd.Timestamp.now(tz="UTC").floor("h")].head(36)
    fig, ax = plt.subplots(figsize=(4.4, 3.4))
    ax.bar(d["h"], d["lluvia_mm"], width=0.03, color="#2C8DED", label="Lluvia (mm)")
    ax2 = ax.twinx()
    ax2.plot(d["h"], d["racha_kmh"], color=VERDE_OSCURO, lw=2, label="Ráfaga (km/h)")
    ax.set_ylabel("Lluvia (mm)")
    ax2.set_ylabel("Ráfaga (km/h)")
    h1, l1 = ax.get_legend_handles_labels()
    h2, l2 = ax2.get_legend_handles_labels()
    ax.legend(h1 + h2, l1 + l2, loc="upper right", fontsize=8)
    _eje_fecha(ax, fig)
    return _png(fig)


def _graf_lluvia(df, zona) -> BytesIO | None:
    if df is None or df.empty:
        return None
    d = df.assign(h=df["hora"].dt.tz_convert(zona).dt.tz_localize(None))
    ahora = pd.Timestamp.now(tz="UTC").floor("h").tz_convert(zona).tz_localize(None)
    fig, ax = plt.subplots(figsize=(4.4, 3.4))
    ax.bar(d["h"], d["lluvia_mm"], width=0.03, color="#2C8DED", label="Por hora (mm)")
    ax2 = ax.twinx()
    ax2.plot(d["h"], d["lluvia_mm"].fillna(0).cumsum(), color=VERDE_OSCURO, lw=2, label="Acumulada (mm)")
    ax.axvline(ahora, color=TEXTO, lw=1.2, ls="--")
    ax.text(ahora, ax.get_ylim()[1] * 0.92, " ahora", fontsize=8, color=TEXTO)
    ax.set_ylabel("mm por hora")
    ax2.set_ylabel("mm acumulados")
    h1, l1 = ax.get_legend_handles_labels()
    h2, l2 = ax2.get_legend_handles_labels()
    ax.legend(h1 + h2, l1 + l2, loc="upper left", fontsize=8)
    _eje_fecha(ax, fig)
    return _png(fig)


def _graf_caudal(serie) -> BytesIO | None:
    if serie is None or len(serie) == 0:
        return None
    hoy = pd.Timestamp.now().normalize()
    fig, ax = plt.subplots(figsize=(4.4, 3.4))
    ax.plot(serie["dia"], serie["q"], color=VERDE_OSCURO, lw=2, label="Caudal")
    ax.axhline(serie[serie["dia"] <= hoy]["q"].median(), color="#8E8E8E", lw=1.2, ls="--", label="Mediana de 30 días")
    ax.axvline(hoy, color=TEXTO, lw=1.2, ls="--")
    ax.set_ylabel("Caudal (m³/s)")
    ax.legend(fontsize=8)
    _eje_fecha(ax, fig)
    return _png(fig)


# ------------------------------- piezas comunes del PDF -------------------------------

def _fmt(v, fmt="{:.0f}", suf="") -> str:
    return fmt.format(v) + suf if v is not None and not pd.isna(v) else "—"


class _Doc:
    """Estilos y bloques repetidos de los dos informes."""

    def __init__(self, titulo_informe: str, pie_marca: str):
        base = dict(fontName="Figtree", textColor=rl.HexColor(TEXTO))
        self.normal = ParagraphStyle("n", fontSize=10, leading=14, spaceAfter=8, **base)
        self.dest = ParagraphStyle("d", parent=self.normal, fontSize=10.5, leading=15)
        self.matiz = ParagraphStyle("m", parent=self.normal, fontSize=9, leading=12.5, textColor=rl.HexColor(GRIS), spaceAfter=4)
        self.titulo = ParagraphStyle("t", parent=self.normal, fontName="Figtree-Bold", fontSize=18, leading=22,
                                     textColor=rl.HexColor(VERDE_OSCURO), spaceAfter=2)
        self.sub = ParagraphStyle("s", parent=self.normal, fontName="Figtree-Bold", fontSize=13, leading=17, spaceBefore=6, spaceAfter=6,
                                  textColor=rl.HexColor(VERDE_OSCURO))
        self.pie_t = ParagraphStyle("pt", parent=self.matiz, fontName="Figtree-Bold", textColor=rl.HexColor(TEXTO), spaceAfter=2)
        self.banner = ParagraphStyle("b", parent=self.normal, fontName="Figtree-Bold", fontSize=15, leading=19, alignment=1, spaceAfter=0)
        self.leyenda = ParagraphStyle("l", parent=self.normal, fontName="Figtree-Bold", fontSize=9, leading=12, alignment=1, spaceAfter=0)
        self.titulo_informe, self.pie_marca = titulo_informe, pie_marca
        self.buf = BytesIO()
        self.doc = SimpleDocTemplate(self.buf, pagesize=A4, topMargin=1.3 * cm, bottomMargin=1.8 * cm, leftMargin=1.8 * cm, rightMargin=1.8 * cm)
        self.w = self.doc.width

    def linea(self):
        return HRFlowable(width="100%", thickness=1, color=rl.HexColor(VERDE_OSCURO), spaceBefore=4, spaceAfter=10)

    def caja(self, contenido, borde):
        t = Table([[contenido]], colWidths=[self.w])
        t.setStyle(TableStyle([("BACKGROUND", (0, 0), (-1, -1), rl.HexColor(SUAVE)), ("BOX", (0, 0), (-1, -1), 1.2, rl.HexColor(borde)),
                               ("LEFTPADDING", (0, 0), (-1, -1), 12), ("RIGHTPADDING", (0, 0), (-1, -1), 12),
                               ("TOPPADDING", (0, 0), (-1, -1), 10), ("BOTTOMPADDING", (0, 0), (-1, -1), 8)]))
        return t

    def tabla(self, cabecera, fila):
        n = len(cabecera)
        t = Table([cabecera, fila], colWidths=[self.w / n] * n)
        t.setStyle(TableStyle([("BACKGROUND", (0, 0), (-1, 0), rl.HexColor(SUAVE)), ("TEXTCOLOR", (0, 0), (-1, 0), rl.HexColor(VERDE_OSCURO)),
                               ("TEXTCOLOR", (0, 1), (-1, 1), rl.HexColor(TEXTO)),
                               ("FONTNAME", (0, 0), (-1, 0), "Figtree-Bold"), ("FONTNAME", (0, 1), (-1, 1), "Figtree"),
                               ("FONTSIZE", (0, 0), (-1, 0), 8.5), ("FONTSIZE", (0, 1), (-1, 1), 11),
                               ("GRID", (0, 0), (-1, -1), 0.5, rl.HexColor(BORDE)),
                               ("ALIGN", (0, 0), (-1, -1), "CENTER"), ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
                               ("TOPPADDING", (0, 0), (-1, -1), 6), ("BOTTOMPADDING", (0, 0), (-1, -1), 6)]))
        return t

    def cabecera(self, zona, ahora):
        logo = Image(str(LOGO), width=3.4 * cm, height=1.4 * cm, kind="proportional") if LOGO.exists() else ""
        celda = [Paragraph(self.titulo_informe, self.titulo),
                 Paragraph(f"Informe generado el {formatear_local(ahora, zona, '%d/%m/%Y %H:%M %Z')} (hora local)", self.matiz)]
        t = Table([[celda, logo]], colWidths=[self.w - 4 * cm, 4 * cm])
        t.setStyle(TableStyle([("VALIGN", (0, 0), (-1, -1), "MIDDLE"), ("ALIGN", (1, 0), (1, 0), "RIGHT"),
                               ("LEFTPADDING", (0, 0), (-1, -1), 0), ("RIGHTPADDING", (0, 0), (-1, -1), 0)]))
        return [t, Spacer(1, 0.3 * cm)]

    def banner_nivel(self, nivel, finca):
        fondo, texto, etiqueta = NIVELES.get(nivel, ("#8E8E8E", "#FFFFFF", "SIN RIESGO"))
        p = ParagraphStyle("bb", parent=self.banner, textColor=rl.HexColor(texto))
        t = Table([[Paragraph(f"{etiqueta} · {nivel or '—'} — {finca}", p)]], colWidths=[self.w])
        t.setStyle(TableStyle([("BACKGROUND", (0, 0), (-1, -1), rl.HexColor(fondo)), ("TOPPADDING", (0, 0), (-1, -1), 10),
                               ("BOTTOMPADDING", (0, 0), (-1, -1), 10)]))
        return [t, Spacer(1, 0.25 * cm)]

    def bloque_finca(self, f):
        linea = f"<b>{f['ranch_name']}</b>"
        if f.get("customer_name") and f["customer_name"] != f["ranch_name"]:
            linea += f" — {f['customer_name']}"
        tel = f.get("customer_phone")
        if tel is not None and pd.notna(tel) and str(tel).strip():
            linea += f" · Tel.: {tel}"
        zonas = f.get("zonas_nombres") or f.get("zona_nombre") or "—"
        lista = [z.strip() for z in str(zonas).split(",") if z.strip()]
        if len(lista) > 4:
            zonas = f"{', '.join(lista[:4])} y {len(lista) - 4} más"
        detalle = (f"<b>Zona(s):</b> {zonas} &nbsp;·&nbsp; <b>Tipo de ganadería:</b> {f.get('tipo_ganaderia') or '—'} &nbsp;·&nbsp; "
                   f"<b>País:</b> {f.get('pais')} &nbsp;·&nbsp; <b>Región:</b> {f.get('region') or '—'}")
        return [Paragraph(linea, self.dest)], Paragraph(detalle, self.normal)

    def leyenda_niveles(self, textos):
        celdas, estilos = [], []
        for i, ((fondo, txt, etiqueta), detalle) in enumerate(zip(NIVELES.values(), textos)):
            p = ParagraphStyle(f"lg{i}", parent=self.leyenda, textColor=rl.HexColor(txt))
            celdas.append(Paragraph(f"{etiqueta}<br/><font size=8 name=Figtree>{detalle}</font>", p))
            estilos.append(("BACKGROUND", (i, 0), (i, 0), rl.HexColor(fondo)))
        t = Table([celdas], colWidths=[self.w / 3] * 3)
        t.setStyle(TableStyle(estilos + [("TOPPADDING", (0, 0), (-1, -1), 6), ("BOTTOMPADDING", (0, 0), (-1, -1), 6),
                                         ("LEFTPADDING", (0, 0), (-1, -1), 6), ("RIGHTPADDING", (0, 0), (-1, -1), 6),
                                         ("VALIGN", (0, 0), (-1, -1), "MIDDLE")]))
        return t

    def tabla_avisos(self, av_f, zona):
        filas = [["Fuente", "Peligro", "Severidad", "Desde", "Hasta", "Cobertura"]]
        for _, a in av_f.sort_values("nivel_oficial", ascending=False).head(8).iterrows():
            filas.append([a["fuente"], a["peligro"], cap.SEVERIDAD_ES.get(a["severidad"], ""),
                          formatear_local(a["inicio"], zona, "%d/%m %H:%M") if pd.notna(a["inicio"]) else "—",
                          formatear_local(a["fin"], zona, "%d/%m %H:%M"), a.get("cobertura", "") if "cobertura" in a else ""])
        t = Table(filas, colWidths=[self.w * x for x in (0.27, 0.15, 0.13, 0.15, 0.15, 0.15)])
        t.setStyle(TableStyle([("FONTNAME", (0, 0), (-1, -1), "Figtree"), ("FONTNAME", (0, 0), (-1, 0), "Figtree-Bold"),
                               ("FONTSIZE", (0, 0), (-1, -1), 8.5), ("TEXTCOLOR", (0, 0), (-1, -1), rl.HexColor(TEXTO)),
                               ("BACKGROUND", (0, 0), (-1, 0), rl.HexColor(SUAVE)), ("TEXTCOLOR", (0, 0), (-1, 0), rl.HexColor(VERDE_OSCURO)),
                               ("GRID", (0, 0), (-1, -1), 0.5, rl.HexColor(BORDE)), ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
                               ("TOPPADDING", (0, 0), (-1, -1), 4), ("BOTTOMPADDING", (0, 0), (-1, -1), 4)]))
        return t

    def dos_graficas(self, izq, der, pie_izq, pie_der):
        ancho = self.w / 2 - 0.1 * cm

        def celda(img, pie):
            if img is None:
                return Paragraph(f"<i>{pie}<br/>Sin datos relevantes: no hay un río de caudal apreciable cerca de la finca.</i>" if "audal" in pie else "<i>Sin datos disponibles.</i>", self.matiz)
            im = Image(img, width=ancho - 0.2 * cm, height=(ancho - 0.2 * cm) * 0.8, kind="proportional")
            return [Paragraph(f"<i>{pie}</i>", self.matiz), im]
        t = Table([[celda(izq, pie_izq), celda(der, pie_der)]], colWidths=[ancho, ancho])
        t.setStyle(TableStyle([("VALIGN", (0, 0), (-1, -1), "TOP"), ("LEFTPADDING", (0, 0), (-1, -1), 0), ("RIGHTPADDING", (0, 0), (-1, -1), 0)]))
        return KeepTogether([Spacer(1, 0.15 * cm), t])

    def mapa(self, fn, pie, alto_cm):
        try:
            im = Image(fn(), width=self.w, height=alto_cm * cm, kind="proportional")
            return KeepTogether([Paragraph(f"<i>{pie}</i>", self.matiz), im, Spacer(1, 0.3 * cm)])
        except Exception as e:
            return Paragraph(f"No se pudo generar el mapa ({type(e).__name__}).", self.matiz)

    def construir(self, story) -> bytes:
        def pie(canvas, d):
            canvas.saveState()
            canvas.setStrokeColor(rl.HexColor(VERDE_OSCURO))
            canvas.setLineWidth(1)
            canvas.line(1.8 * cm, 1.45 * cm, A4[0] - 1.8 * cm, 1.45 * cm)
            canvas.setFont("Figtree", 9)
            canvas.setFillColor(rl.HexColor(GRIS))
            canvas.drawString(1.8 * cm, 1 * cm, self.pie_marca)
            canvas.drawRightString(A4[0] - 1.8 * cm, 1 * cm, f"Página {d.page}")
            canvas.restoreState()
        self.doc.build(story, onFirstPage=pie, onLaterPages=pie)
        return self.buf.getvalue()


def _aviso_top(av_f):
    return av_f.sort_values("nivel_oficial", ascending=False).iloc[0] if len(av_f) else None


def _texto_aviso(av_top) -> str:
    return cap.SEVERIDAD_ES.get(av_top["severidad"], "Vigente") if av_top is not None else "Sin aviso"


# ------------------------------- informe de tormenta -------------------------------

def generar_pdf_tormenta(f, ev, av_f, rayos, celdas, df_pron, estado_rayos, t_ir, estacion=None) -> bytes:
    zona = zona_de(f)
    ahora = pd.Timestamp.now(tz="UTC")
    d = _Doc("Alerta de tormenta", "CowPro — Alerta de tormentas · cow.pro")
    story = d.cabecera(zona, ahora) + d.banner_nivel(ev["risk_level"], f["ranch_name"])
    linea_finca, linea_zona = d.bloque_finca(f)
    story += linea_finca + [Spacer(1, 0.1 * cm)]

    llegada = "Encima" if ev["sobre_finca"] else (f"~{int(ev['eta_min'])} min" if pd.notna(ev["eta_min"]) else "—")
    story.append(d.tabla(["Aviso oficial", "Rayos ≤25 km (30 min)", "Rayo más cercano", "Llegada de la tormenta"],
                         [_texto_aviso(_aviso_top(av_f)), str(int(ev["destellos_25km"])), _fmt(ev["rayo_mas_cercano_km"], "{:.0f}", " km"), llegada]))
    story += [Spacer(1, 0.3 * cm), linea_zona]
    story.append(Paragraph(
        "<b>¿Qué es este informe?</b> CowPro vigila de forma automática las tormentas que se acercan a sus fincas. Combina los avisos "
        "de los servicios meteorológicos oficiales de cada país, los rayos detectados por el satélite GOES-19 de la NOAA (con menos de "
        "un minuto de retraso) y el movimiento de las células de tormenta durante la última hora. La actividad eléctrica se clasifica "
        "según su distancia a la finca en tres <b>anillos</b>: <b>0-25&nbsp;km</b>, <b>25-50&nbsp;km</b> y <b>50-100&nbsp;km</b>, "
        "visibles como círculos discontinuos en el segundo mapa. Los rayos indican dónde hay tormenta activa, pero no miden por sí solos "
        "el granizo ni la fuerza del viento.", d.matiz))
    story += [Paragraph("<b>Nivel de riesgo</b> (banner superior):", d.matiz),
              d.leyenda_niveles(["Rayos a ≤25 km, tormenta encima o aviso oficial extremo",
                                 "Rayos a ≤50 km, tormenta a menos de 60 min o aviso severo",
                                 "Rayos a ≤100 km, aviso oficial moderado o pronóstico adverso"])]

    story += [Spacer(1, 0.3 * cm), d.linea(), Paragraph("Situación", d.sub),
              d.mapa(lambda: _mapa_general_tormenta(f, rayos, celdas, av_f),
                     "Vista general: la finca, los avisos oficiales (zonas coloreadas), los rayos de la última hora y las células de tormenta con su avance estimado.", 8.6),
              d.mapa(lambda: _mapa_anillos_tormenta(f, rayos, celdas, av_f),
                     "Zona próxima: anillos de 25, 50 y 100 km alrededor de la finca con los rayos de la última hora.", 12.5)]

    story += [d.linea(), Paragraph("¿Qué está pasando?", d.sub)]
    cont = [Paragraph(f"<b>{mensaje_tormenta(f, ev, av_f, zona)}</b>", d.dest),
            Paragraph(f"<i>Actividad eléctrica en los últimos 30 min: {int(ev['destellos_10km'])} rayos a menos de 10 km, "
                      f"{int(ev['destellos_25km'])} a menos de 25 km, {int(ev['destellos_50km'])} a menos de 50 km y "
                      f"{int(ev['destellos_100km'])} a menos de 100 km. En la última hora, {int(ev['destellos_60min_100km'])} a menos de 100 km.</i>", d.matiz)]
    if pd.notna(ev["vel_celda_kmh"]):
        cont.append(Paragraph(f"<i>La célula más próxima se desplaza hacia el {_card(ev['rumbo_celda'])} a ~{ev['vel_celda_kmh']:.0f} km/h, "
                              "estimado con el movimiento de los rayos de la última hora (orientativo).</i>", d.matiz))
    if estacion:
        cont.append(Paragraph(f"<i>Estación de la DMH más cercana ({estacion.get('estacion', '—')}, a {estacion.get('dist_km', 0):.0f} km): "
                              f"viento {_fmt(estacion.get('viento_kmh'), '{:.0f}', ' km/h')}, lluvia {_fmt(estacion.get('lluvia_mm'), '{:.1f}', ' mm')}.</i>", d.matiz))
    cont.append(Paragraph(f"<i>Motivos del nivel: {ev['motivos'] or '—'}.</i>", d.matiz))
    story.append(d.caja(cont, NIVELES.get(ev["risk_level"], ("#8E8E8E",))[0]))
    if len(av_f):
        story += [Spacer(1, 0.3 * cm), Paragraph("Avisos oficiales que cubren la finca", d.sub), d.tabla_avisos(av_f, zona)]

    story += [PageBreak(), Paragraph("Condiciones meteorológicas del lugar", d.sub)]
    if ev.get("pron_disponible"):
        story += [Paragraph(f"<b>Pronóstico de las próximas 24 h:</b> ráfagas de hasta {ev['pron_racha_max']:.0f} km/h y "
                            f"{ev['pron_lluvia_total']:.0f} mm de lluvia.", d.dest),
                  d.tabla(["Ráfaga máx. prevista", "Lluvia prevista", "CAPE máx.", "Prob. de lluvia máx."],
                          [_fmt(ev["pron_racha_max"], "{:.0f}", " km/h"), _fmt(ev["pron_lluvia_total"], "{:.1f}", " mm"),
                           _fmt(ev["pron_cape_max"], "{:.0f}", " J/kg"), _fmt(ev["pron_prob_max"], "{:.0f}", " %")]),
                  Paragraph("<i>Modelo Open-Meteo para la ubicación de la finca. El CAPE mide la energía disponible para tormentas: valores altos "
                            "indican ambiente favorable. Los modelos no siempre captan las tormentas locales.</i>", d.matiz)]
    else:
        story.append(Paragraph("No hay pronóstico disponible para esta finca en este momento.", d.matiz))
    story.append(d.dos_graficas(_graf_rayos(f, rayos), _graf_pron_tormenta(df_pron, zona),
                                "Rayos a menos de 50 y 100 km de la finca, últimos 90 minutos.",
                                "Lluvia y ráfagas previstas, próximas 36 horas."))
    story += [Spacer(1, 0.6 * cm), Paragraph("Aviso importante", d.pie_t), Paragraph(
        "Este es un informe orientativo, generado automáticamente a partir de los avisos de los servicios meteorológicos oficiales, los rayos "
        "detectados por el satélite GOES-19 (NOAA) y un modelo de pronóstico. No sustituye las indicaciones oficiales de los servicios "
        "meteorológicos y de protección civil de tu país. Los rayos miden actividad eléctrica, no granizo ni viento; el avance de las células "
        "es una extrapolación del movimiento de la última hora y los datos pueden tener unos minutos de retraso. "
        "Consultas: cow.pro · info@cow.pro.", d.matiz)]
    return d.construir(story)


# ------------------------------- informe de inundacion -------------------------------

def generar_pdf_inundacion(f, ev, av_f, df_pron, serie_caudal, t_lluvia) -> bytes:
    zona = zona_de(f)
    ahora = pd.Timestamp.now(tz="UTC")
    d = _Doc("Alerta de inundación", "CowPro — Alerta de inundaciones · cow.pro")
    nivel = ev["risk_level_inund"]
    story = d.cabecera(zona, ahora) + d.banner_nivel(nivel, f["ranch_name"])
    linea_finca, linea_zona = d.bloque_finca(f)
    story += linea_finca + [Spacer(1, 0.1 * cm)]

    lluvia = bool(ev.get("lluvia_disponible"))
    rio = bool(ev.get("caudal_disponible")) and pd.notna(ev.get("ratio_caudal")) and ev["q_mediana"] >= 5
    story.append(d.tabla(["Aviso oficial", "Lluvia caída (72 h)", "Lluvia prevista (24 h)", "Caudal del río"],
                         [_texto_aviso(_aviso_top(av_f)), _fmt(ev["ll_pasada_72"], "{:.0f}", " mm") if lluvia else "—",
                          _fmt(ev["ll_prevista_24"], "{:.0f}", " mm") if lluvia else "—",
                          f"{ev['ratio_caudal']:.1f}× lo normal" if rio else "—"]))
    story += [Spacer(1, 0.3 * cm), linea_zona]
    story.append(Paragraph(
        "<b>¿Qué es este informe?</b> CowPro vigila de forma automática el riesgo de inundación en sus fincas. Combina la lluvia caída en las "
        "últimas 72 horas y la prevista (modelo Open-Meteo), el caudal previsto del río más cercano frente a lo habitual (modelo GloFAS, "
        "malla de 5&nbsp;km) y los avisos de lluvia e inundación de los servicios meteorológicos oficiales. El caudal solo cuenta en ríos con "
        "un caudal normal de al menos 5&nbsp;m³/s: en arroyos pequeños la malla del modelo exagera las proporciones.", d.matiz))
    story += [Paragraph("<b>Nivel de riesgo</b> (banner superior):", d.matiz),
              d.leyenda_niveles(["≥150 mm en 72 h, ≥100 mm previstos en 24 h, caudal ≥5× lo normal o aviso extremo",
                                 "≥100 mm en 72 h, ≥60 mm previstos en 24 h, caudal ≥3× lo normal o aviso severo",
                                 "≥50 mm en 72 h, ≥30 mm previstos en 24 h, caudal ≥2× lo normal o aviso moderado"])]

    story += [Spacer(1, 0.3 * cm), d.linea(), Paragraph("Situación", d.sub),
              d.mapa(lambda: _mapa_inundacion(f, av_f, 160, ((25, "#F4C210"), (50, "#2C8DED"), (100, "#8E8E8E"))),
                     "Vista general: la finca, los avisos oficiales de lluvia e inundación (zonas coloreadas) y radios de 25, 50 y 100 km.", 7.6)]

    story += [d.linea(), Paragraph("¿Qué está pasando?", d.sub)]
    cont = [Paragraph(f"<b>{mensaje_inundacion(ev, av_f, zona)}</b>", d.dest)]
    if lluvia:
        cont.append(Paragraph(f"<i>Lluvia caída: {ev['ll_pasada_24']:.0f} mm en 24 h y {ev['ll_pasada_72']:.0f} mm en 72 h. "
                              f"Lluvia prevista: {ev['ll_prevista_24']:.0f} mm en 24 h, {ev['ll_prevista_48']:.0f} mm en 48 h y "
                              f"{ev['ll_prevista_72']:.0f} mm en 72 h.</i>", d.matiz))
    rio_util = bool(ev.get("caudal_disponible")) and pd.notna(ev.get("q_mediana")) and ev["q_mediana"] >= 1
    if rio_util:
        cont.append(Paragraph(f"<i>Caudal del río más cercano: {ev['q_actual']:.1f} m³/s hoy, mediana de 30 días {ev['q_mediana']:.1f} m³/s, "
                              f"máximo previsto en 7 días {ev['q_pico']:.1f} m³/s"
                              + (f" (el {pd.Timestamp(ev['dia_pico']):%d/%m})" if pd.notna(ev.get("dia_pico")) else "") + ".</i>", d.matiz))
    cont.append(Paragraph(f"<i>Motivos del nivel: {ev['motivos_inund'] or '—'}.</i>", d.matiz))
    story.append(d.caja(cont, NIVELES.get(nivel, ("#8E8E8E",))[0]))
    if len(av_f):
        story += [Spacer(1, 0.3 * cm), Paragraph("Avisos oficiales que cubren la finca", d.sub), d.tabla_avisos(av_f, zona)]

    story += [Spacer(1, 0.4 * cm), Paragraph("Condiciones meteorológicas del lugar", d.sub)]
    if lluvia:
        story += [Paragraph(f"<b>Lluvia acumulada:</b> {ev['ll_pasada_72']:.0f} mm en las últimas 72 h; "
                            f"{ev['ll_prevista_72']:.0f} mm previstos en las próximas 72 h.", d.dest),
                  d.tabla(["Caída 24 h", "Caída 72 h", "Prevista 48 h", "Prevista 72 h"],
                          [_fmt(ev["ll_pasada_24"], "{:.0f}", " mm"), _fmt(ev["ll_pasada_72"], "{:.0f}", " mm"),
                           _fmt(ev["ll_prevista_48"], "{:.0f}", " mm"), _fmt(ev["ll_prevista_72"], "{:.0f}", " mm")]),
                  Paragraph("<i>Modelo Open-Meteo para la ubicación de la finca. La lluvia caída procede del análisis del modelo, no de pluviómetros.</i>", d.matiz)]
    else:
        story.append(Paragraph("No hay datos de lluvia disponibles para esta finca en este momento.", d.matiz))
    story.append(d.dos_graficas(_graf_lluvia(df_pron, zona), _graf_caudal(serie_caudal if rio_util else None),
                                "Lluvia por hora y acumulada: 3 días atrás y 4 adelante.",
                                "Caudal del río más cercano: 30 días atrás y 7 adelante."))
    story += [Spacer(1, 0.6 * cm), Paragraph("Aviso importante", d.pie_t), Paragraph(
        "Este es un informe orientativo, generado automáticamente a partir de modelos meteorológicos e hidrológicos y de los avisos de los "
        "servicios meteorológicos oficiales. No sustituye las indicaciones oficiales de los servicios meteorológicos y de protección civil de "
        "tu país. Ni el modelo de lluvia ni la malla de caudal de 5 km ven el detalle de una finca concreta, y no incluyen el estado del "
        "terreno ni de las obras hidráulicas. Consultas: cow.pro · info@cow.pro.", d.matiz)]
    return d.construir(story)
