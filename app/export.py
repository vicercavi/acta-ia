"""Exportación del acta y la transcripción a Word (.docx) y PDF."""
import io
import os
import time
from xml.sax.saxutils import escape

from .llm import fmt_ts

ACCENT = (0x4F, 0x46, 0xE5)
GRAY = (0x6B, 0x72, 0x80)
FONT_DIR = os.environ.get("FONT_DIR", "/usr/share/fonts/truetype/dejavu")


def _L(x):
    return x if isinstance(x, list) else []


def _date(meta):
    return time.strftime("%d/%m/%Y %H:%M", time.localtime(meta.get("created") or time.time()))


def _dur(sec):
    sec = int(sec or 0)
    return f"{sec // 3600} h {sec % 3600 // 60} min" if sec >= 3600 else f"{max(1, round(sec / 60))} min"


def _distinct(main, sub):
    """Devuelve sub solo si aporta algo distinto de main."""
    a, b = str(main or "").strip().lower(), str(sub or "").strip().lower()
    if not b or b in a or a in b:
        return ""
    return sub


def _sections(s):
    """Secciones del acta (plantilla compacta), como (título, tipo, datos)."""
    out = []
    if s.get("resumen_ejecutivo"):
        out.append(("Resumen ejecutivo", "text", s["resumen_ejecutivo"]))
    if _L(s.get("participantes")):
        out.append(("Participantes", "text", " · ".join(
            f"{p.get('nombre','')} ({p['rol']})" if p.get("rol") and "no identificado" not in p["rol"].lower()
            else p.get("nombre", "") for p in s["participantes"])))
    if _L(s.get("decisiones")):
        out.append(("Decisiones", "items",
                    [(d.get("t"), d.get("decision", ""), _distinct(d.get("decision"), d.get("contexto")))
                     for d in s["decisiones"]]))
    if _L(s.get("tareas")):
        out.append(("Plan de acción", "tasks", s["tareas"]))
    if _L(s.get("temas")):
        out.append(("Agenda", "topics", s["temas"]))
    if _L(s.get("datos_clave")):
        out.append(("Datos clave", "items", [(d.get("t"), d.get("dato", ""), "") for d in s["datos_clave"]]))
    if _L(s.get("riesgos")):
        out.append(("Riesgos y alertas", "items",
                    [(d.get("t"), d.get("riesgo", ""), f"Impacto {d['impacto']}" if d.get("impacto") else "")
                     for d in s["riesgos"]]))
    if _L(s.get("pendientes")):
        out.append(("Temas pendientes", "items", [(d.get("t"), d.get("pregunta", ""), "") for d in s["pendientes"]]))
    if _L(s.get("citas")):
        out.append(("Citas destacadas", "quotes", s["citas"]))
    if _L(s.get("proximos_pasos")):
        out.append(("Próximos pasos", "numbered", s["proximos_pasos"]))
    return out


def _meta_line(meta, s, tr):
    parts = [f"Fecha: {_date(meta)}", f"Duración: {_dur(tr.get('duration') or meta.get('duration'))}"]
    if s.get("tipo_reunion"):
        parts.insert(0, s["tipo_reunion"])
    if s.get("clima", {}).get("tono"):
        parts.append(f"Clima: {s['clima']['tono']}")
    return "  ·  ".join(parts)


def _segments(tr):
    long = (tr.get("duration") or 0) >= 3600
    for seg in tr.get("segments", []):
        yield fmt_ts(seg["start"], long), seg.get("speaker"), seg["text"]


# =============================================================== WORD (.docx)
def build_docx(meta, s, tr, parts=("acta", "transcripcion")):
    from docx import Document
    from docx.enum.table import WD_TABLE_ALIGNMENT
    from docx.enum.text import WD_ALIGN_PARAGRAPH
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn
    from docx.shared import Cm, Pt, RGBColor

    doc = Document()
    sec = doc.sections[0]
    sec.left_margin = sec.right_margin = Cm(2.2)
    sec.top_margin = sec.bottom_margin = Cm(2)
    st = doc.styles["Normal"]
    st.font.name = "Calibri"
    st.font.size = Pt(10.5)
    for name, size in (("Heading 1", 15), ("Heading 2", 12.5), ("Title", 22)):
        h = doc.styles[name]
        h.font.name = "Calibri"
        h.font.size = Pt(size)
        h.font.color.rgb = RGBColor(*ACCENT) if name != "Title" else RGBColor(0x14, 0x18, 0x26)

    def shade(cell, hexcolor):
        tcPr = cell._tc.get_or_add_tcPr()
        shd = OxmlElement("w:shd")
        shd.set(qn("w:val"), "clear")
        shd.set(qn("w:color"), "auto")
        shd.set(qn("w:fill"), hexcolor)
        tcPr.append(shd)

    def ts_run(p, t):
        if t:
            r = p.add_run(f"[{t}] ")
            r.font.color.rgb = RGBColor(*ACCENT)
            r.font.bold = True
            r.font.size = Pt(9)
        return p

    def para(text="", size=None, color=None, bold=False, italic=False, space_after=4, style=None):
        p = doc.add_paragraph(style=style)
        if text:
            r = p.add_run(text)
            r.bold, r.italic = bold, italic
            if size:
                r.font.size = Pt(size)
            if color:
                r.font.color.rgb = RGBColor(*color)
        p.paragraph_format.space_after = Pt(space_after)
        return p

    # pie de página con número de página
    fp = sec.footer.paragraphs[0]
    fp.alignment = WD_ALIGN_PARAGRAPH.CENTER
    r = fp.add_run(f"{s.get('titulo') or meta.get('title')}  ·  página ")
    r.font.size = Pt(8)
    r.font.color.rgb = RGBColor(*GRAY)
    for kind, txt in (("begin", None), (None, "PAGE"), ("end", None)):
        run = fp.add_run()
        run.font.size = Pt(8)
        if kind:
            el = OxmlElement("w:fldChar")
            el.set(qn("w:fldCharType"), kind)
        else:
            el = OxmlElement("w:instrText")
            el.set(qn("xml:space"), "preserve")
            el.text = txt
        run._r.append(el)

    title = s.get("titulo") or meta.get("title") or "Reunión"
    doc.add_paragraph(title, style="Title")
    para(_meta_line(meta, s, tr), size=9.5, color=GRAY, space_after=10)

    if "acta" in parts and s.get("tldr"):
        t = doc.add_table(rows=1, cols=1)
        t.alignment = WD_TABLE_ALIGNMENT.CENTER
        c = t.rows[0].cells[0]
        shade(c, "EEF0FF")
        p = c.paragraphs[0]
        r = p.add_run("En resumen  ")
        r.bold = True
        r.font.color.rgb = RGBColor(*ACCENT)
        p.add_run(s["tldr"]).font.size = Pt(11)
        if s.get("objetivo"):
            p2 = c.add_paragraph()
            r = p2.add_run("Objetivo: ")
            r.bold = True
            p2.add_run(s["objetivo"])
        para(space_after=2)
        if _L(s.get("etiquetas")):
            para("Etiquetas: " + ", ".join(s["etiquetas"]), size=9, color=GRAY)

        for head, kind, data in _sections(s):
            doc.add_heading(head, level=1)
            if kind == "text":
                for chunk in str(data).split("\n"):
                    if chunk.strip():
                        para(chunk.strip(), space_after=6)
                if head == "Resumen ejecutivo" and s.get("clima", {}).get("descripcion"):
                    para("Clima de la reunión: " + s["clima"]["descripcion"], italic=True, color=GRAY)
            elif kind == "bullets":
                for b in data:
                    para(b, style="List Bullet", space_after=1)
            elif kind == "numbered":
                for b in data:
                    para(b, style="List Number", space_after=2)
            elif kind == "topics":
                for tp in data:
                    p = doc.add_paragraph(style="List Bullet")
                    p.paragraph_format.space_after = Pt(2)
                    ts_run(p, tp.get("inicio", ""))
                    r = p.add_run(tp.get("titulo", ""))
                    r.bold = True
                    if tp.get("resumen"):
                        r2 = p.add_run(f" — {tp['resumen']}")
                        r2.font.color.rgb = RGBColor(0x4A, 0x51, 0x68)
            elif kind == "items":
                for t_, main, sub in data:
                    p = doc.add_paragraph(style="List Bullet")
                    p.paragraph_format.space_after = Pt(2)
                    ts_run(p, t_)
                    p.add_run(main)
                    if sub:
                        r = p.add_run(f" — {sub}")
                        r.font.color.rgb = RGBColor(*GRAY)
                        r.font.size = Pt(9.5)
            elif kind == "tasks":
                tbl = doc.add_table(rows=1, cols=5)
                tbl.style = "Table Grid"
                for i, h in enumerate(("Tarea", "Responsable", "Plazo", "Prior.", "Min.")):
                    cell = tbl.rows[0].cells[i]
                    shade(cell, "4F46E5")
                    rr = cell.paragraphs[0].add_run(h)
                    rr.bold = True
                    rr.font.size = Pt(9.5)
                    rr.font.color.rgb = RGBColor(0xFF, 0xFF, 0xFF)
                for tk in data:
                    row = tbl.add_row().cells
                    vals = (tk.get("tarea", ""), tk.get("responsable", ""), tk.get("plazo", ""),
                            tk.get("prioridad", ""), tk.get("t", ""))
                    for i, v in enumerate(vals):
                        rr = row[i].paragraphs[0].add_run(str(v))
                        rr.font.size = Pt(9.5)
                        if i == 1:
                            rr.bold = True
                widths = (Cm(7.4), Cm(3.3), Cm(2.8), Cm(1.8), Cm(1.5))
                for row in tbl.rows:
                    for i, w in enumerate(widths):
                        row.cells[i].width = w
            elif kind == "quotes":
                for q in data:
                    p = para(f"“{q.get('cita','')}”", italic=True, space_after=1)
                    p.paragraph_format.left_indent = Cm(0.8)
                    p2 = doc.add_paragraph()
                    p2.paragraph_format.left_indent = Cm(0.8)
                    p2.paragraph_format.space_after = Pt(6)
                    r = p2.add_run(f"— {q.get('quien','Participante')} ")
                    r.font.color.rgb = RGBColor(*GRAY)
                    r.font.size = Pt(9)
                    ts_run(p2, q.get("t"))
        para(f"Acta generada automáticamente con IA ({s.get('_modelo','LLM local')} + Whisper large-v3). "
             "Verifique la información importante escuchando el audio en el minuto indicado.",
             size=8, color=GRAY, italic=True)

    if "transcripcion" in parts:
        if "acta" in parts:
            doc.add_page_break()
        doc.add_heading("Transcripción", level=1)
        if tr.get("edited"):
            para("Transcripción revisada/editada manualmente.", size=9, color=GRAY)
        for t_, spk, text in _segments(tr):
            p = doc.add_paragraph()
            p.paragraph_format.space_after = Pt(2)
            r = p.add_run(f"{t_}   ")
            r.font.name = "Consolas"
            r.font.size = Pt(8.5)
            r.font.color.rgb = RGBColor(*GRAY)
            if spk:
                rs = p.add_run(f"{spk}: ")
                rs.bold = True
            p.add_run(text)

    buf = io.BytesIO()
    doc.save(buf)
    return buf.getvalue()


# ======================================================================= PDF
_fonts_ok = False


def _fonts():
    global _fonts_ok
    if _fonts_ok:
        return
    from reportlab.lib.fonts import addMapping
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.ttfonts import TTFont
    for name, f in (("DV", "DejaVuSans.ttf"), ("DV-B", "DejaVuSans-Bold.ttf"),
                    ("DV-I", "DejaVuSans-Oblique.ttf"), ("DV-BI", "DejaVuSans-BoldOblique.ttf"),
                    ("DVM", "DejaVuSansMono.ttf")):
        pdfmetrics.registerFont(TTFont(name, f"{FONT_DIR}/{f}"))
    addMapping("DV", 0, 0, "DV")
    addMapping("DV", 1, 0, "DV-B")
    addMapping("DV", 0, 1, "DV-I")
    addMapping("DV", 1, 1, "DV-BI")
    _fonts_ok = True


def build_pdf(meta, s, tr, parts=("acta", "transcripcion")):
    _fonts()
    from reportlab.lib import colors
    from reportlab.lib.enums import TA_LEFT
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import ParagraphStyle
    from reportlab.lib.units import cm
    from reportlab.platypus import (KeepTogether, PageBreak, Paragraph, SimpleDocTemplate, Spacer, Table,
                                    TableStyle)

    acc = colors.Color(*(c / 255 for c in ACCENT))
    gray = colors.Color(*(c / 255 for c in GRAY))
    soft = colors.HexColor("#EEF0FF")
    E = lambda x: escape(str(x or ""))  # noqa: E731

    base = ParagraphStyle("b", fontName="DV", fontSize=9.6, leading=13.6, alignment=TA_LEFT)
    S = {
        "title": ParagraphStyle("t", parent=base, fontName="DV-B", fontSize=19, leading=23, spaceAfter=4),
        "meta": ParagraphStyle("m", parent=base, fontSize=8.5, textColor=gray, spaceAfter=10),
        "h1": ParagraphStyle("h1", parent=base, fontName="DV-B", fontSize=12.5, leading=16, textColor=acc,
                             spaceBefore=12, spaceAfter=5),
        "topic": ParagraphStyle("tp", parent=base, fontName="DV-B", fontSize=10.5, leading=14, spaceBefore=6),
        "body": ParagraphStyle("bd", parent=base, spaceAfter=4),
        "small": ParagraphStyle("sm", parent=base, fontSize=8, leading=10.5, textColor=gray),
        "bullet": ParagraphStyle("bu", parent=base, leftIndent=14, bulletIndent=4, spaceAfter=2),
        "quote": ParagraphStyle("q", parent=base, fontName="DV-I", leftIndent=14, textColor=colors.HexColor("#333a4d")),
        "cell": ParagraphStyle("c", parent=base, fontSize=8.6, leading=11),
        "cellh": ParagraphStyle("ch", parent=base, fontName="DV-B", fontSize=8.6, leading=11, textColor=colors.white),
        "seg": ParagraphStyle("sg", parent=base, fontSize=9, leading=12.4, leftIndent=48, firstLineIndent=-48,
                              spaceAfter=2.5),
    }
    ts = lambda t: f'<font color="#4F46E5"><b>[{E(t)}]</b></font> ' if t else ""  # noqa: E731

    title = s.get("titulo") or meta.get("title") or "Reunión"
    story = [Paragraph(E(title), S["title"]), Paragraph(E(_meta_line(meta, s, tr)), S["meta"])]

    if "acta" in parts and s.get("tldr"):
        box = [Paragraph(f'<font color="#4F46E5"><b>En resumen</b></font>  {E(s["tldr"])}', S["body"])]
        if s.get("objetivo"):
            box.append(Paragraph(f"<b>Objetivo:</b> {E(s['objetivo'])}", S["body"]))
        t = Table([[box]], colWidths=[17 * cm])
        t.setStyle(TableStyle([("BACKGROUND", (0, 0), (-1, -1), soft), ("BOX", (0, 0), (-1, -1), 0.6, acc),
                               ("LEFTPADDING", (0, 0), (-1, -1), 10), ("RIGHTPADDING", (0, 0), (-1, -1), 10),
                               ("TOPPADDING", (0, 0), (-1, -1), 8), ("BOTTOMPADDING", (0, 0), (-1, -1), 6)]))
        story += [t, Spacer(1, 4)]
        if _L(s.get("etiquetas")):
            story.append(Paragraph("Etiquetas: " + E(", ".join(s["etiquetas"])), S["small"]))
        n_stats = [("Duración", _dur(tr.get("duration") or meta.get("duration"))),
                   ("Temas", len(_L(s.get("temas")))), ("Decisiones", len(_L(s.get("decisiones")))),
                   ("Tareas", len(_L(s.get("tareas")))), ("Participantes", len(_L(s.get("participantes"))))]
        st = Table([[Paragraph(f'<font size="13"><b>{E(v)}</b></font><br/><font size="7.5" color="#6B7280">{k}</font>',
                               S["cell"]) for k, v in n_stats]], colWidths=[3.4 * cm] * 5)
        st.setStyle(TableStyle([("BOX", (0, 0), (-1, -1), 0.4, colors.HexColor("#E3E6EF")),
                                ("INNERGRID", (0, 0), (-1, -1), 0.4, colors.HexColor("#E3E6EF")),
                                ("TOPPADDING", (0, 0), (-1, -1), 6), ("BOTTOMPADDING", (0, 0), (-1, -1), 6)]))
        story += [Spacer(1, 6), st]

        for head, kind, data in _sections(s):
            story.append(Paragraph(E(head), S["h1"]))
            if kind == "text":
                for chunk in str(data).split("\n"):
                    if chunk.strip():
                        story.append(Paragraph(E(chunk.strip()), S["body"]))
                if head == "Resumen ejecutivo" and s.get("clima", {}).get("descripcion"):
                    story.append(Paragraph("<i>Clima de la reunión: " + E(s["clima"]["descripcion"]) + "</i>", S["small"]))
            elif kind == "bullets":
                story += [Paragraph(E(b), S["bullet"], bulletText="•") for b in data]
            elif kind == "numbered":
                story += [Paragraph(E(b), S["bullet"], bulletText=f"{i + 1}.") for i, b in enumerate(data)]
            elif kind == "topics":
                for tp in data:
                    res = f' <font color="#4a5168">— {E(tp.get("resumen"))}</font>' if tp.get("resumen") else ""
                    story.append(Paragraph(ts(tp.get("inicio", "")) + f"<b>{E(tp.get('titulo'))}</b>" + res,
                                           S["bullet"], bulletText="•"))
            elif kind == "items":
                for t_, main, sub in data:
                    extra = f' <font color="#6B7280" size="8.5">— {E(sub)}</font>' if sub else ""
                    story.append(Paragraph(ts(t_) + E(main) + extra, S["bullet"], bulletText="•"))
            elif kind == "tasks":
                rows = [[Paragraph(h, S["cellh"]) for h in ("Tarea", "Responsable", "Plazo", "Prior.", "Min.")]]
                for tk in data:
                    rows.append([Paragraph(E(tk.get("tarea")), S["cell"]),
                                 Paragraph("<b>" + E(tk.get("responsable")) + "</b>", S["cell"]),
                                 Paragraph(E(tk.get("plazo")), S["cell"]), Paragraph(E(tk.get("prioridad")), S["cell"]),
                                 Paragraph(E(tk.get("t")), S["cell"])])
                tbl = Table(rows, colWidths=[7.2 * cm, 3.4 * cm, 2.9 * cm, 1.9 * cm, 1.6 * cm], repeatRows=1)
                tbl.setStyle(TableStyle([("BACKGROUND", (0, 0), (-1, 0), acc),
                                         ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, colors.HexColor("#F6F7FB")]),
                                         ("GRID", (0, 0), (-1, -1), 0.4, colors.HexColor("#E3E6EF")),
                                         ("VALIGN", (0, 0), (-1, -1), "TOP"),
                                         ("TOPPADDING", (0, 0), (-1, -1), 4), ("BOTTOMPADDING", (0, 0), (-1, -1), 4)]))
                story.append(tbl)
            elif kind == "quotes":
                for q in data:
                    story.append(KeepTogether([
                        Paragraph(f"“{E(q.get('cita'))}”", S["quote"]),
                        Paragraph(f'<font color="#6B7280">— {E(q.get("quien") or "Participante")}</font> ' + ts(q.get("t")),
                                  ParagraphStyle("qa", parent=S["small"], leftIndent=14, spaceAfter=6))]))
        story += [Spacer(1, 10), Paragraph(
            f"Acta generada automáticamente con IA ({E(s.get('_modelo','LLM local'))} + Whisper large-v3). "
            "Verifique la información importante escuchando el audio en el minuto indicado.", S["small"])]

    if "transcripcion" in parts:
        if "acta" in parts:
            story.append(PageBreak())
        story.append(Paragraph("Transcripción", S["h1"]))
        if tr.get("edited"):
            story.append(Paragraph("Transcripción revisada/editada manualmente.", S["small"]))
        for t_, spk, text in _segments(tr):
            who = f"<b>{E(spk)}:</b> " if spk else ""
            story.append(Paragraph(f'<font name="DVM" size="8" color="#6B7280">{E(t_).ljust(8).replace(" ", "&nbsp;")}</font>&nbsp;&nbsp;{who}{E(text)}', S["seg"]))

    def footer(canv, d):
        canv.saveState()
        canv.setFont("DV", 7.5)
        canv.setFillColor(gray)
        canv.drawString(2 * cm, 1.2 * cm, title[:90])
        canv.drawRightString(A4[0] - 2 * cm, 1.2 * cm, f"Página {d.page}")
        canv.setStrokeColor(colors.HexColor("#E3E6EF"))
        canv.line(2 * cm, 1.5 * cm, A4[0] - 2 * cm, 1.5 * cm)
        canv.restoreState()

    buf = io.BytesIO()
    doc = SimpleDocTemplate(buf, pagesize=A4, leftMargin=2 * cm, rightMargin=2 * cm, topMargin=1.8 * cm,
                            bottomMargin=2 * cm, title=title, author="Acta IA")
    doc.build(story, onFirstPage=footer, onLaterPages=footer)
    return buf.getvalue()
