"""Read and write DOCX / PPTX / XLSX with the Python standard library only.

Why stdlib, not python-docx / python-pptx / openpyxl
-----------------------------------------------------
None of those three libraries is in ``backend/requirements.txt`` and none is
installed in the smoke venv — and Credon runs on Render's free tier, where
every extra dependency is a deploy risk and a cold-start cost. All three
formats are ZIP archives of XML, so ``zipfile`` + ``xml.etree`` covers both
reading and writing. The writers below emit minimal but valid OOXML that
LibreOffice / Word / PowerPoint / Excel open, and — the property the tests
rely on — everything written here is readable back by the readers here
(round-trip safe).

PDF is NOT handled here: Credon already reads PDFs (pypdf, via
``app.services.ocr_ingest.extract_text_from_pdf_bytes``) and writes them
(fpdf2, via ``app.services.doc_generator``). The ``pdf`` skill points at
those existing routes instead.

Public API
----------
read_docx_text(data)  -> {"text", "paragraphs", "tables"}
read_pptx_text(data)  -> {"text", "slides": [{"title", "text", "paragraphs"}]}
read_xlsx_text(data)  -> {"text", "sheets": [{"name", "rows"}]}
read_document_bytes(data, filename) -> same dicts, dispatched by extension
write_docx(title, content)          -> bytes (.docx, content is markdown-ish)
write_xlsx(title, rows, headers)    -> bytes (.xlsx)
write_pptx(title, slides)           -> bytes (.pptx)
"""
from __future__ import annotations

import io
import re
import zipfile
from xml.etree import ElementTree as ET

# ---------------------------------------------------------------------------
# Shared helpers
# ---------------------------------------------------------------------------

_NS = {
    "w": "http://schemas.openxmlformats.org/wordprocessingml/2006/main",
    "a": "http://schemas.openxmlformats.org/drawingml/2006/main",
    "p": "http://schemas.openxmlformats.org/presentationml/2006/main",
    "r": "http://schemas.openxmlformats.org/officeDocument/2006/relationships",
    "x": "http://schemas.openxmlformats.org/spreadsheetml/2006/main",
}


def _xml_escape(text: str) -> str:
    return (
        text.replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
        .replace('"', "&quot;")
    )


def _zip_bytes(parts: dict[str, str | bytes]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        for name, data in parts.items():
            zf.writestr(name, data if isinstance(data, bytes) else data.encode("utf-8"))
    return buf.getvalue()


def _read_zip_xml(data: bytes, name: str) -> ET.Element:
    """Parse one XML part out of an OOXML zip; raises ValueError on bad input."""
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as zf:
            raw = zf.read(name)
    except (zipfile.BadZipFile, KeyError) as exc:
        raise ValueError(f"not a valid Office document (missing or unreadable {name})") from exc
    try:
        return ET.fromstring(raw)
    except ET.ParseError as exc:
        raise ValueError(f"not a valid Office document (corrupt {name})") from exc


def _zip_names(data: bytes) -> list[str]:
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as zf:
            return zf.namelist()
    except zipfile.BadZipFile as exc:
        raise ValueError("not a valid Office document (not a ZIP archive)") from exc


def _safe_sheet_name(title: str, fallback: str = "Sheet1") -> str:
    name = re.sub(r"[\[\]:\*?/\\]", "", (title or "").strip()) or fallback
    return name[:31]


def _slug_filename(title: str, ext: str, fallback: str = "document") -> str:
    slug = re.sub(r"[^A-Za-z0-9._-]+", "-", (title or "").strip()).strip("-") or fallback
    return f"{slug[:60]}.{ext}"


# ===========================================================================
# DOCX
# ===========================================================================

_W_NS = _NS["w"]


def read_docx_text(data: bytes) -> dict:
    """Extract text (paragraphs + tables) from .docx bytes."""
    root = _read_zip_xml(data, "word/document.xml")
    paragraphs: list[str] = []
    tables: list[list[list[str]]] = []

    def _para_text(p: ET.Element) -> str:
        return "".join(t.text or "" for t in p.iter(f"{{{_W_NS}}}t"))

    body = root.find(f"{{{_W_NS}}}body")
    if body is None:
        raise ValueError("not a valid .docx file (no word/document.xml body)")
    for node in body:
        if node.tag == f"{{{_W_NS}}}p":
            text = _para_text(node)
            if text.strip():
                paragraphs.append(text)
        elif node.tag == f"{{{_W_NS}}}tbl":
            rows: list[list[str]] = []
            for tr in node.findall(f"{{{_W_NS}}}tr"):
                cells = []
                for tc in tr.findall(f"{{{_W_NS}}}tc"):
                    cell_paras = [_para_text(p) for p in tc.findall(f"{{{_W_NS}}}p")]
                    cells.append("\n".join(cell_paras))
                rows.append(cells)
            if rows:
                tables.append(rows)

    table_lines = [" | ".join(row) for table in tables for row in table]
    text = "\n".join(paragraphs + table_lines)
    return {"format": "docx", "text": text, "paragraphs": paragraphs, "tables": tables}


def _docx_runs(line: str) -> str:
    """Turn markdown-ish inline **bold** into Word runs."""
    out: list[str] = []
    for i, part in enumerate(re.split(r"(\*\*[^*]+\*\*)", line)):
        if not part:
            continue
        bold = part.startswith("**") and part.endswith("**")
        clean = part[2:-2] if bold else part
        rpr = "<w:rPr><w:b/></w:rPr>" if bold else ""
        out.append(f"<w:r>{rpr}<w:t xml:space=\"preserve\">{_xml_escape(clean)}</w:t></w:r>")
    return "".join(out) or "<w:r><w:t xml:space=\"preserve\"></w:t></w:r>"


def _docx_paragraph(line: str, style: str | None = None, monospace: bool = False) -> str:
    ppr = f"<w:pPr><w:pStyle w:val=\"{style}\"/></w:pPr>" if style else ""
    if monospace:
        runs = (
            f"<w:r><w:rPr><w:rFonts w:ascii=\"Consolas\" w:hAnsi=\"Consolas\"/>"
            f"</w:rPr><w:t xml:space=\"preserve\">{_xml_escape(line)}</w:t></w:r>"
        )
    else:
        runs = _docx_runs(line)
    return f"<w:p>{ppr}{runs}</w:p>"


def _docx_markdown_paragraphs(content: str) -> list[str]:
    """Markdown-ish lines -> Word paragraph XML. Headings, bullets, numbered
    lists, quotes, fenced code; everything else is a plain paragraph."""
    out: list[str] = []
    in_code = False
    for raw in (content or "").splitlines():
        line = raw.rstrip()
        if line.strip().startswith("```"):
            in_code = not in_code
            continue
        if in_code:
            out.append(_docx_paragraph(line, monospace=True))
            continue
        stripped = line.strip()
        if not stripped or stripped in ("---", "***", "___"):
            continue
        if stripped.startswith("### "):
            out.append(_docx_paragraph(stripped[4:], "Heading3"))
        elif stripped.startswith("## "):
            out.append(_docx_paragraph(stripped[3:], "Heading2"))
        elif stripped.startswith("# "):
            out.append(_docx_paragraph(stripped[2:], "Heading1"))
        elif re.match(r"^[-*•]\s+", stripped):
            out.append(_docx_paragraph(re.sub(r"^[-*•]\s+", "", stripped), "ListBullet"))
        elif re.match(r"^\d+[.)]\s+", stripped):
            out.append(_docx_paragraph(re.sub(r"^\d+[.)]\s+", "", stripped), "ListNumber"))
        elif stripped.startswith("> "):
            out.append(_docx_paragraph(stripped[2:], "Quote"))
        else:
            out.append(_docx_paragraph(stripped))
    return out


_DOCX_CONTENT_TYPES = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"><Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/><Default Extension="xml" ContentType="application/xml"/><Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/><Override PartName="/word/styles.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.styles+xml"/></Types>"""

_DOCX_RELS = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="word/document.xml"/></Relationships>"""

_DOCX_DOC_RELS = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/styles" Target="styles.xml"/></Relationships>"""

_DOCX_STYLES = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<w:styles xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:style w:type="paragraph" w:default="1" w:styleId="Normal"><w:name w:val="Normal"/><w:qFormat/><w:pPr><w:spacing w:after="120" w:line="276" w:lineRule="auto"/></w:pPr><w:rPr><w:rFonts w:ascii="Calibri" w:hAnsi="Calibri"/><w:sz w:val="22"/><w:szCs w:val="22"/></w:rPr></w:style><w:style w:type="paragraph" w:styleId="Title"><w:name w:val="Title"/><w:basedOn w:val="Normal"/><w:qFormat/><w:pPr><w:spacing w:after="240"/></w:pPr><w:rPr><w:b/><w:sz w:val="52"/><w:szCs w:val="52"/></w:rPr></w:style><w:style w:type="paragraph" w:styleId="Heading1"><w:name w:val="heading 1"/><w:basedOn w:val="Normal"/><w:next w:val="Normal"/><w:qFormat/><w:pPr><w:spacing w:before="240" w:after="120"/></w:pPr><w:rPr><w:b/><w:sz w:val="32"/><w:szCs w:val="32"/></w:rPr></w:style><w:style w:type="paragraph" w:styleId="Heading2"><w:name w:val="heading 2"/><w:basedOn w:val="Normal"/><w:next w:val="Normal"/><w:qFormat/><w:pPr><w:spacing w:before="200" w:after="80"/></w:pPr><w:rPr><w:b/><w:sz w:val="26"/><w:szCs w:val="26"/></w:rPr></w:style><w:style w:type="paragraph" w:styleId="Heading3"><w:name w:val="heading 3"/><w:basedOn w:val="Normal"/><w:next w:val="Normal"/><w:qFormat/><w:pPr><w:spacing w:before="160" w:after="80"/></w:pPr><w:rPr><w:b/><w:i/><w:sz w:val="24"/><w:szCs w:val="24"/></w:rPr></w:style><w:style w:type="paragraph" w:styleId="ListBullet"><w:name w:val="List Bullet"/><w:basedOn w:val="Normal"/><w:qFormat/><w:pPr><w:numPr><w:numId w:val="1"/></w:numPr></w:pPr></w:style><w:style w:type="paragraph" w:styleId="ListNumber"><w:name w:val="List Number"/><w:basedOn w:val="Normal"/><w:qFormat/><w:pPr><w:numPr><w:numId w:val="2"/></w:numPr></w:pPr></w:style><w:style w:type="paragraph" w:styleId="Quote"><w:name w:val="Quote"/><w:basedOn w:val="Normal"/><w:qFormat/><w:pPr><w:ind w:left="720"/></w:pPr><w:rPr><w:i/><w:color w:val="595959"/></w:rPr></w:style></w:styles>"""


def write_docx(title: str, content: str) -> bytes:
    """Build a minimal valid .docx from a title + markdown-ish content."""
    title = (title or "Document").strip()
    paras = [_docx_paragraph(title, "Title")]
    paras.extend(_docx_markdown_paragraphs(content))
    document = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
        '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
        "<w:body>" + "".join(paras) +
        '<w:sectPr><w:pgSz w:w="12240" w:h="15840"/><w:pgMar w:top="1440" w:right="1440" '
        'w:bottom="1440" w:left="1440" w:header="720" w:footer="720" w:gutter="0"/></w:sectPr>'
        "</w:body></w:document>"
    )
    return _zip_bytes({
        "[Content_Types].xml": _DOCX_CONTENT_TYPES,
        "_rels/.rels": _DOCX_RELS,
        "word/_rels/document.xml.rels": _DOCX_DOC_RELS,
        "word/document.xml": document,
        "word/styles.xml": _DOCX_STYLES,
    })


# ===========================================================================
# PPTX
# ===========================================================================

_A_NS = _NS["a"]
_P_NS = _NS["p"]


def read_pptx_text(data: bytes) -> dict:
    """Extract text from .pptx bytes, one entry per slide."""
    names = _zip_names(data)
    slide_names = sorted(
        (n for n in names if re.fullmatch(r"ppt/slides/slide\d+\.xml", n)),
        key=lambda n: int(re.search(r"slide(\d+)\.xml", n).group(1)),
    )
    if not slide_names:
        raise ValueError("not a valid .pptx file (no ppt/slides/slideN.xml found)")
    slides: list[dict] = []
    all_text: list[str] = []
    for name in slide_names:
        root = _read_zip_xml(data, name)
        paras: list[str] = []
        for p in root.iter(f"{{{_A_NS}}}p"):
            text = "".join(t.text or "" for t in p.iter(f"{{{_A_NS}}}t"))
            if text.strip():
                paras.append(text)
        slides.append({
            "title": paras[0] if paras else "",
            "paragraphs": paras,
            "text": "\n".join(paras),
        })
        all_text.append("\n".join(paras))
    return {"format": "pptx", "text": "\n\n".join(all_text), "slides": slides}


def _pptx_txbox(shape_id: int, name: str, x: int, y: int, cx: int, cy: int,
                paras_xml: str) -> str:
    return (
        f'<p:sp><p:nvSpPr><p:cNvPr id="{shape_id}" name="{name}"/>'
        "<p:cNvSpPr txBox=\"1\"/><p:nvSpPr/></p:nvSpPr>"
        f"<p:spPr><a:xfrm><a:off x=\"{x}\" y=\"{y}\"/><a:ext cx=\"{cx}\" cy=\"{cy}\"/>"
        "</a:xfrm><a:prstGeom prst=\"rect\"><a:avLst/></a:prstGeom></p:spPr>"
        f"<p:txBody><a:bodyPr/><a:lstStyle/>{paras_xml}</p:txBody></p:sp>"
    )


def _pptx_para(text: str, size: int, bold: bool = False, bullet: bool = False,
               space_after: int = 100000) -> str:
    b = "<a:rPr lang=\"en-GB\" sz=\"%d\" b=\"1\"/>" % (size * 100) if bold else \
        "<a:rPr lang=\"en-GB\" sz=\"%d\"/>" % (size * 100)
    bu = "<a:buChar char=\"•\"/>" if bullet else "<a:buNone/>"
    return (
        f"<a:p><a:pPr marL=\"0\" indent=\"0\" spcAfter=\"{space_after}\">{bu}</a:pPr>"
        f"<a:r>{b}<a:t>{_xml_escape(text)}</a:t></a:r></a:p>"
    )


def _pptx_slide_xml(title: str, bullets: list[str]) -> str:
    title_para = _pptx_para(title, 32, bold=True, space_after=200000)
    body_paras = "".join(_pptx_para(b, 18, bullet=True) for b in bullets)
    shapes = _pptx_txbox(2, "Title", 457200, 274320, 8229600, 1000000, title_para)
    if body_paras:
        shapes += _pptx_txbox(3, "Content", 457200, 1371600, 8229600, 5000000, body_paras)
    return (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
        '<p:sld xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" '
        'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships" '
        'xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main">'
        "<p:cSld><p:spTree><p:nvGrpSpPr><p:cNvPr id=\"1\" name=\"\"/>"
        "<p:cNvGrpSpPr/><p:nvPr/></p:nvGrpSpPr><p:grpSpPr><a:xfrm>"
        "<a:off x=\"0\" y=\"0\"/><a:ext cx=\"0\" cy=\"0\"/><a:chOff x=\"0\" y=\"0\"/>"
        "<a:chExt cx=\"0\" cy=\"0\"/></a:xfrm></p:grpSpPr>"
        + shapes + "</p:spTree></p:cSld>"
        '<p:clrMapOvr><a:masterClrMapping/></p:clrMapOvr></p:sld>'
    )


_PPTX_CONTENT_TYPES_TMPL = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"><Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/><Default Extension="xml" ContentType="application/xml"/><Override PartName="/ppt/presentation.xml" ContentType="application/vnd.openxmlformats-officedocument.presentationml.presentation.main+xml"/><Override PartName="/ppt/slideMasters/slideMaster1.xml" ContentType="application/vnd.openxmlformats-officedocument.presentationml.slideMaster+xml"/><Override PartName="/ppt/slideLayouts/slideLayout1.xml" ContentType="application/vnd.openxmlformats-officedocument.presentationml.slideLayout+xml"/><Override PartName="/ppt/theme/theme1.xml" ContentType="application/vnd.openxmlformats-officedocument.theme+xml"/><Override PartName="/ppt/presProps.xml" ContentType="application/vnd.openxmlformats-officedocument.presentationml.presProps+xml"/><Override PartName="/ppt/viewProps.xml" ContentType="application/vnd.openxmlformats-officedocument.presentationml.viewProps+xml"/><Override PartName="/ppt/tableStyles.xml" ContentType="application/vnd.openxmlformats-officedocument.presentationml.tableStyles+xml"/><Override PartName="/docProps/core.xml" ContentType="application/vnd.openxmlformats-package.core-properties+xml"/><Override PartName="/docProps/app.xml" ContentType="application/vnd.openxmlformats-officedocument.extended-properties+xml"/>{slides}</Types>"""

_PPTX_RELS = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="ppt/presentation.xml"/><Relationship Id="rId2" Type="http://schemas.openxmlformats.org/package/2006/relationships/metadata/core-properties" Target="docProps/core.xml"/><Relationship Id="rId3" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/extended-properties" Target="docProps/app.xml"/></Relationships>"""

_PPTX_MASTER = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<p:sldMaster xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships" xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main"><p:cSld><p:bg><p:bgPr><a:solidFill><a:srgbClr val="FFFFFF"/></a:solidFill><a:effectLst/></p:bgPr></p:bg><p:spTree><p:nvGrpSpPr><p:cNvPr id="1" name=""/><p:cNvGrpSpPr/><p:nvPr/></p:nvGrpSpPr><p:grpSpPr><a:xfrm><a:off x="0" y="0"/><a:ext cx="0" cy="0"/><a:chOff x="0" y="0"/><a:chExt cx="0" cy="0"/></a:xfrm></p:grpSpPr></p:spTree></p:cSld><p:clrMap bg1="lt1" tx1="dk1" bg2="lt2" tx2="dk2" accent1="accent1" accent2="accent2" accent3="accent3" accent4="accent4" accent5="accent5" accent6="accent6" hlink="hlink" folHlink="folHlink"/><p:sldLayoutIdLst><p:sldLayoutId id="2147483649" r:id="rId1"/></p:sldLayoutIdLst><p:txStyles><p:titleStyle><a:lvl1pPr algn="l"><a:defRPr sz="3200" b="1"/></a:lvl1pPr></p:titleStyle><p:bodyStyle><a:lvl1pPr algn="l"><a:defRPr sz="1800"/></a:lvl1pPr></p:bodyStyle><p:otherStyle><a:lvl1pPr algn="l"><a:defRPr sz="1800"/></a:lvl1pPr></p:otherStyle></p:txStyles></p:sldMaster>"""

_PPTX_MASTER_RELS = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/slideLayout" Target="../slideLayouts/slideLayout1.xml"/><Relationship Id="rId2" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/theme" Target="../theme/theme1.xml"/></Relationships>"""

_PPTX_LAYOUT = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<p:sldLayout xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships" xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main" type="blank"><p:cSld name="Blank"><p:spTree><p:nvGrpSpPr><p:cNvPr id="1" name=""/><p:cNvGrpSpPr/><p:nvPr/></p:nvGrpSpPr><p:grpSpPr><a:xfrm><a:off x="0" y="0"/><a:ext cx="0" cy="0"/><a:chOff x="0" y="0"/><a:chExt cx="0" cy="0"/></a:xfrm></p:grpSpPr></p:spTree></p:cSld><p:clrMapOvr><a:masterClrMapping/></p:clrMapOvr></p:sldLayout>"""

_PPTX_LAYOUT_RELS = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/slideMaster" Target="../slideMasters/slideMaster1.xml"/></Relationships>"""

_PPTX_THEME = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<a:theme xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" name="Credon"><a:themeElements><a:clrScheme name="Credon"><a:dk1><a:sysClr val="windowText" lastClr="000000"/></a:dk1><a:lt1><a:sysClr val="window" lastClr="FFFFFF"/></a:lt1><a:dk2><a:srgbClr val="1F497D"/></a:dk2><a:lt2><a:srgbClr val="EEECE1"/></a:lt2><a:accent1><a:srgbClr val="F97316"/></a:accent1><a:accent2><a:srgbClr val="4F81BD"/></a:accent2><a:accent3><a:srgbClr val="C0504D"/></a:accent3><a:accent4><a:srgbClr val="9BBB59"/></a:accent4><a:accent5><a:srgbClr val="8064A2"/></a:accent5><a:accent6><a:srgbClr val="4BACC6"/></a:accent6><a:hlink><a:srgbClr val="0000FF"/></a:hlink><a:folHlink><a:srgbClr val="800080"/></a:folHlink></a:clrScheme><a:fontScheme name="Credon"><a:majorFont><a:latin typeface="Calibri"/></a:majorFont><a:minorFont><a:latin typeface="Calibri"/></a:minorFont></a:fontScheme><a:fmtScheme name="Credon"><a:fillStyleLst><a:solidFill><a:schemeClr val="phClr"/></a:solidFill></a:fillStyleLst><a:lnStyleLst><a:ln w="9525"><a:solidFill><a:schemeClr val="phClr"/></a:solidFill></a:ln></a:lnStyleLst><a:effectStyleLst><a:effectStyle><a:effectLst/></a:effectStyle></a:effectStyleLst><a:bgFillStyleLst><a:solidFill><a:schemeClr val="phClr"/></a:solidFill></a:bgFillStyleLst></a:fmtScheme></a:themeElements></a:theme>"""


def _normalise_slides(title: str, slides) -> list[dict]:
    """Accept: list of str, list of dicts {title, bullets|content|points},
    or a markdown-ish string (## headings start new slides, - lines bullets)."""
    if isinstance(slides, str):
        parsed: list[dict] = []
        current: dict | None = None
        for raw in slides.splitlines():
            line = raw.strip()
            if line.startswith("## "):
                current = {"title": line[3:].strip(), "bullets": []}
                parsed.append(current)
            elif line.startswith("# "):
                current = {"title": line[2:].strip(), "bullets": []}
                parsed.append(current)
            elif re.match(r"^[-*•]\s+", line) and current is not None:
                current["bullets"].append(re.sub(r"^[-*•]\s+", "", line))
            elif line and current is not None:
                current["bullets"].append(line)
            elif line and current is None:
                current = {"title": line, "bullets": []}
                parsed.append(current)
        return parsed or [{"title": title, "bullets": []}]
    out: list[dict] = []
    for s in slides or []:
        if isinstance(s, str):
            out.append({"title": s, "bullets": []})
        elif hasattr(s, "model_dump"):  # pydantic model passed straight in
            out.append(_normalise_slides(title, [s.model_dump(exclude_none=True)])[0])
        elif isinstance(s, dict):
            bullets = s.get("bullets") or s.get("points") or s.get("content") or []
            if isinstance(bullets, str):
                bullets = [b.strip() for b in bullets.splitlines() if b.strip()]
            out.append({"title": str(s.get("title") or ""), "bullets": [str(b) for b in bullets]})
    return out or [{"title": title, "bullets": []}]


def write_pptx(title: str, slides) -> bytes:
    """Build a minimal valid .pptx. ``slides``: list of str / dicts, or a
    markdown-ish string (see _normalise_slides)."""
    title = (title or "Presentation").strip()
    norm = _normalise_slides(title, slides)
    parts: dict[str, str | bytes] = {}
    slide_overrides = ""
    sld_ids = ""
    pres_rels = (
        '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/slideMaster" Target="slideMasters/slideMaster1.xml"/>'
        '<Relationship Id="rId2" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/theme" Target="theme/theme1.xml"/>'
        '<Relationship Id="rId3" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/presProps" Target="presProps.xml"/>'
        '<Relationship Id="rId4" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/viewProps" Target="viewProps.xml"/>'
        '<Relationship Id="rId5" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/tableStyles" Target="tableStyles.xml"/>'
    )
    for i, slide in enumerate(norm, 1):
        slide_overrides += (
            f'<Override PartName="/ppt/slides/slide{i}.xml" '
            'ContentType="application/vnd.openxmlformats-officedocument.presentationml.slide+xml"/>'
        )
        sld_ids += f'<p:sldId id="{255 + i}" r:id="rId{5 + i}"/>'
        pres_rels += (
            f'<Relationship Id="rId{5 + i}" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/slide" '
            f'Target="slides/slide{i}.xml"/>'
        )
        parts[f"ppt/slides/slide{i}.xml"] = _pptx_slide_xml(
            slide["title"] or title, slide["bullets"])
        parts[f"ppt/slides/_rels/slide{i}.xml.rels"] = (
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/slideLayout" '
            'Target="../slideLayouts/slideLayout1.xml"/></Relationships>'
        )
    parts["[Content_Types].xml"] = _PPTX_CONTENT_TYPES_TMPL.format(slides=slide_overrides)
    parts["_rels/.rels"] = _PPTX_RELS
    parts["docProps/core.xml"] = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
        '<cp:coreProperties xmlns:cp="http://schemas.openxmlformats.org/package/2006/metadata/core-properties" '
        'xmlns:dc="http://purl.org/dc/elements/1.1/"><dc:title>' + _xml_escape(title) +
        '</dc:title><dc:creator>Credon AI</dc:creator></cp:coreProperties>'
    )
    parts["docProps/app.xml"] = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
        '<Properties xmlns="http://schemas.openxmlformats.org/officeDocument/2006/extended-properties">'
        '<Application>Credon AI</Application><Slides>' + str(len(norm)) +
        '</Slides></Properties>'
    )
    parts["ppt/presentation.xml"] = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
        '<p:presentation xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" '
        'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships" '
        'xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main">'
        '<p:sldMasterIdLst><p:sldMasterId id="2147483648" r:id="rId1"/></p:sldMasterIdLst>'
        f'<p:sldIdLst>{sld_ids}</p:sldIdLst>'
        '<p:sldSz cx="12192000" cy="6858000" type="screen16x9"/>'
        '<p:notesSz cx="6858000" cy="9144000"/></p:presentation>'
    )
    parts["ppt/_rels/presentation.xml.rels"] = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        + pres_rels + '</Relationships>'
    )
    parts["ppt/slideMasters/slideMaster1.xml"] = _PPTX_MASTER
    parts["ppt/slideMasters/_rels/slideMaster1.xml.rels"] = _PPTX_MASTER_RELS
    parts["ppt/slideLayouts/slideLayout1.xml"] = _PPTX_LAYOUT
    parts["ppt/slideLayouts/_rels/slideLayout1.xml.rels"] = _PPTX_LAYOUT_RELS
    parts["ppt/theme/theme1.xml"] = _PPTX_THEME
    parts["ppt/presProps.xml"] = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
        '<p:presentationPr xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" '
        'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships" '
        'xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main"/>'
    )
    parts["ppt/viewProps.xml"] = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
        '<p:viewPr xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" '
        'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships" '
        'xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main">'
        '<p:normalViewPr><p:restoredLeft sz="0"/><p:restoredTop sz="0"/></p:normalViewPr>'
        '</p:viewPr>'
    )
    parts["ppt/tableStyles.xml"] = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
        '<a:tblStyleLst xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" '
        'def="{5C22544A-7EE6-4342-B048-85BDC9FD1C3A}"/>'
    )
    return _zip_bytes(parts)


# ===========================================================================
# XLSX
# ===========================================================================

_X_NS = _NS["x"]
_R_NS = _NS["r"]


def _col_letter(idx: int) -> str:
    letters = ""
    idx += 1
    while idx:
        idx, rem = divmod(idx - 1, 26)
        letters = chr(65 + rem) + letters
    return letters


def _col_index(ref: str) -> int:
    letters = re.match(r"[A-Z]+", ref or "")
    idx = 0
    for ch in (letters.group(0) if letters else ""):
        idx = idx * 26 + (ord(ch) - 64)
    return idx - 1


def read_xlsx_text(data: bytes) -> dict:
    """Extract text (all sheets, rows + cells) from .xlsx bytes."""
    workbook = _read_zip_xml(data, "xl/workbook.xml")
    rels = _read_zip_xml(data, "xl/_rels/workbook.xml.rels")
    rel_map = {rel.get("Id"): rel.get("Target") for rel in rels}
    shared: list[str] = []
    try:
        ss_root = _read_zip_xml(data, "xl/sharedStrings.xml")
        for si in ss_root.findall(f"{{{_X_NS}}}si"):
            shared.append("".join(t.text or "" for t in si.iter(f"{{{_X_NS}}}t")))
    except ValueError:
        pass  # no shared strings part — plain numbers / inline strings only

    sheets: list[dict] = []
    all_lines: list[str] = []
    for sheet in workbook.iter(f"{{{_X_NS}}}sheet"):
        name = sheet.get("name") or "Sheet"
        rid = sheet.get(f"{{{_R_NS}}}id")
        target = rel_map.get(rid or "", "")
        if not target:
            continue
        path = "xl/" + target.lstrip("/") if not target.startswith("xl/") else target
        if path.startswith("/"):
            path = path.lstrip("/")
        try:
            ws = _read_zip_xml(data, path)
        except ValueError:
            continue
        rows: list[list[str]] = []
        for row in ws.iter(f"{{{_X_NS}}}row"):
            cells: dict[int, str] = {}
            for c in row.findall(f"{{{_X_NS}}}c"):
                ref = c.get("r") or ""
                col = _col_index(ref)
                ctype = c.get("t")
                is_el = c.find(f"{{{_X_NS}}}is")
                v_el = c.find(f"{{{_X_NS}}}v")
                if ctype == "s" and v_el is not None and v_el.text is not None:
                    try:
                        val = shared[int(v_el.text)]
                    except (ValueError, IndexError):
                        val = v_el.text
                elif is_el is not None:
                    val = "".join(t.text or "" for t in is_el.iter(f"{{{_X_NS}}}t"))
                elif v_el is not None:
                    val = v_el.text or ""
                else:
                    val = ""
                cells[col] = val
            if cells:
                width = max(cells) + 1
                rows.append([cells.get(i, "") for i in range(width)])
        sheets.append({"name": name, "rows": rows})
        for row in rows:
            line = " | ".join(cell for cell in row if cell != "")
            if line:
                all_lines.append(line)
    if not sheets:
        raise ValueError("not a valid .xlsx file (no readable sheets)")
    return {"format": "xlsx", "text": "\n".join(all_lines), "sheets": sheets}


def _normalise_rows(rows, headers) -> tuple[list[str], list[list[object]]]:
    """Accept rows as list-of-lists or list-of-dicts; headers explicit or
    inferred from the first dict's keys."""
    if not rows:
        return list(headers or []), []
    if isinstance(rows[0], dict):
        hdrs = list(headers) if headers else list(rows[0].keys())
        norm = [[row.get(h, "") for h in hdrs] for row in rows]
        return hdrs, norm
    return list(headers or []), [list(r) for r in rows]


_XLSX_CONTENT_TYPES = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"><Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/><Default Extension="xml" ContentType="application/xml"/><Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/><Override PartName="/xl/worksheets/sheet1.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/><Override PartName="/xl/sharedStrings.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sharedStrings+xml"/><Override PartName="/xl/styles.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.styles+xml"/></Types>"""

_XLSX_RELS = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="xl/workbook.xml"/></Relationships>"""

_XLSX_WB_RELS = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" Target="worksheets/sheet1.xml"/><Relationship Id="rId2" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/sharedStrings" Target="sharedStrings.xml"/><Relationship Id="rId3" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/styles" Target="styles.xml"/></Relationships>"""

_XLSX_STYLES = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<styleSheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"><fonts count="2"><font><sz val="11"/><name val="Calibri"/></font><font><b/><sz val="11"/><name val="Calibri"/></font></fonts><fills count="2"><fill><patternFill patternType="none"/></fill><fill><patternFill patternType="gray125"/></fill></fills><borders count="1"><border><left/><right/><top/><bottom/><diagonal/></border></borders><cellStyleXfs count="1"><xf numFmtId="0" fontId="0" fillId="0" borderId="0"/></cellStyleXfs><cellXfs count="2"><xf numFmtId="0" fontId="0" fillId="0" borderId="0" xfId="0"/><xf numFmtId="0" fontId="1" fillId="0" borderId="0" xfId="0" applyFont="1"/></cellXfs><cellStyles count="1"><cellStyle name="Normal" xfId="0" builtinId="0"/></cellStyles></styleSheet>"""


def write_xlsx(title: str, rows, headers=None) -> bytes:
    """Build a minimal valid .xlsx. ``rows``: list of lists, or list of dicts
    (headers inferred from keys). Numbers stay numeric cells."""
    sheet_name = _safe_sheet_name(title)
    hdrs, norm_rows = _normalise_rows(rows, headers)
    all_rows: list[list[object]] = ([hdrs] if hdrs else []) + norm_rows

    shared: list[str] = []
    shared_idx: dict[str, int] = {}

    def _shared_id(value: str) -> int:
        if value not in shared_idx:
            shared_idx[value] = len(shared)
            shared.append(value)
        return shared_idx[value]

    sheet_rows_xml: list[str] = []
    for r_i, row in enumerate(all_rows, 1):
        cells_xml: list[str] = []
        for c_i, value in enumerate(row):
            ref = f"{_col_letter(c_i)}{r_i}"
            style = ' s="1"' if (r_i == 1 and hdrs) else ""
            if isinstance(value, bool):
                cells_xml.append(f'<c r="{ref}" t="b"{style}><v>{1 if value else 0}</v></c>')
            elif isinstance(value, (int, float)):
                cells_xml.append(f'<c r="{ref}"{style}><v>{value}</v></c>')
            else:
                text = "" if value is None else str(value)
                cells_xml.append(
                    f'<c r="{ref}" t="s"{style}><v>{_shared_id(text)}</v></c>')
        sheet_rows_xml.append(f"<row r=\"{r_i}\">{''.join(cells_xml)}</row>")

    ss_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
        '<sst xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" '
        f'count="{len(shared)}" uniqueCount="{len(shared)}">'
        + "".join(f"<si><t xml:space=\"preserve\">{_xml_escape(s)}</t></si>" for s in shared)
        + "</sst>"
    )
    sheet_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
        '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
        "<sheetData>" + "".join(sheet_rows_xml) + "</sheetData></worksheet>"
    )
    workbook_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
        '<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" '
        'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">'
        f'<sheets><sheet name="{_xml_escape(sheet_name)}" sheetId="1" r:id="rId1"/></sheets>'
        "</workbook>"
    )
    return _zip_bytes({
        "[Content_Types].xml": _XLSX_CONTENT_TYPES,
        "_rels/.rels": _XLSX_RELS,
        "xl/workbook.xml": workbook_xml,
        "xl/_rels/workbook.xml.rels": _XLSX_WB_RELS,
        "xl/worksheets/sheet1.xml": sheet_xml,
        "xl/sharedStrings.xml": ss_xml,
        "xl/styles.xml": _XLSX_STYLES,
    })


# ===========================================================================
# Dispatch
# ===========================================================================

_READERS = {
    "docx": read_docx_text,
    "pptx": read_pptx_text,
    "xlsx": read_xlsx_text,
}

SUPPORTED_FORMATS = ("docx", "pptx", "xlsx")


def read_document_bytes(data: bytes, filename: str) -> dict:
    """Dispatch to the right reader by file extension. Raises ValueError
    for unsupported extensions or unreadable files."""
    ext = (filename or "").rsplit(".", 1)[-1].lower() if "." in (filename or "") else ""
    reader = _READERS.get(ext)
    if reader is None:
        raise ValueError(
            f"unsupported file type '.{ext}' — Credon reads .docx, .pptx and .xlsx "
            "(PDFs go through POST /api/v1/ingest/pdf)"
        )
    result = reader(data)
    result["filename"] = filename
    return result
