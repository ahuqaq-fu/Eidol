"""Zero-dependency native document generator for Eidol `create_file` actions.

Supports generating standards-compliant files directly with Python stdlib:
- `.docx` (Microsoft Word / WPS OpenXML, supports `#` headings & paragraphs)
- `.xlsx` (Microsoft Excel / WPS OpenXML, parses CSV / Markdown tables / TSV)
- `.pptx` (PowerPoint / WPS OpenXML, splits slides by `---` or `# ` headings)
- `.csv`  (UTF-8 with BOM so Windows Excel opens Chinese cleanly without mojibake)
- `.html` / `.htm` (auto-wraps UTF-8 charset meta when bare HTML snippet is given)
- `.json` (pretty-printed UTF-8 if valid JSON)
- `.txt` / `.md` / code files (clean UTF-8)
"""

from __future__ import annotations

import csv
import io
import json
import zipfile
from pathlib import Path
from xml.sax.saxutils import escape


def resolve_user_file_path(raw_path: str) -> Path:
    """Resolve user-friendly paths like '桌面/报告.docx' or 'Desktop/demo.pptx'."""
    s = (raw_path or "").strip().strip('"').strip("'")
    if not s:
        s = "桌面/新建文档.docx"
    norm = s.replace("\\", "/")
    lower = norm.lower()
    desktop = Path.home() / "Desktop"
    docs = Path.home() / "Documents"
    for prefix in ("桌面/", "desktop/", "~/desktop/"):
        if lower.startswith(prefix):
            return desktop / norm[len(prefix) :]
    for prefix in ("文档/", "documents/", "~/documents/"):
        if lower.startswith(prefix):
            return docs / norm[len(prefix) :]
    p = Path(s).expanduser()
    if not p.is_absolute():
        return desktop / p
    return p


def _write_docx(path: Path, text: str) -> None:
    lines = (text or "").replace("\r\n", "\n").split("\n")
    if not lines:
        lines = [""]
    parts: list[str] = []
    for raw_line in lines:
        stripped = raw_line.strip()
        if stripped.startswith("## "):
            title = escape(stripped[3:].strip())
            parts.append(
                f'<w:p><w:r><w:rPr><w:b/><w:sz w:val="28"/></w:rPr>'
                f'<w:t xml:space="preserve">{title}</w:t></w:r></w:p>'
            )
        elif stripped.startswith("# "):
            title = escape(stripped[2:].strip())
            parts.append(
                f'<w:p><w:r><w:rPr><w:b/><w:sz w:val="34"/></w:rPr>'
                f'<w:t xml:space="preserve">{title}</w:t></w:r></w:p>'
            )
        else:
            parts.append(
                f'<w:p><w:r><w:rPr><w:sz w:val="22"/></w:rPr>'
                f'<w:t xml:space="preserve">{escape(raw_line)}</w:t></w:r></w:p>'
            )
    doc_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
        f"<w:body>{''.join(parts)}<w:sectPr/></w:body></w:document>"
    )
    content_types = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
        '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
        '<Default Extension="xml" ContentType="application/xml"/>'
        '<Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>'
        "</Types>"
    )
    rels = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="word/document.xml"/>'
        "</Relationships>"
    )
    with zipfile.ZipFile(path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("[Content_Types].xml", content_types)
        zf.writestr("_rels/.rels", rels)
        zf.writestr("word/document.xml", doc_xml)


def _col_letter(idx_1based: int) -> str:
    res = ""
    n = idx_1based
    while n > 0:
        n, rem = divmod(n - 1, 26)
        res = chr(65 + rem) + res
    return res


def _parse_rows(text: str) -> list[list[str]]:
    raw = (text or "").replace("\r\n", "\n").strip()
    if not raw:
        return [[""]]
    lines = [ln for ln in raw.split("\n") if ln.strip()]
    # Markdown table detection
    if len(lines) >= 2 and "|" in lines[0]:
        rows: list[list[str]] = []
        for ln in lines:
            s = ln.strip().strip("|")
            cells = [c.strip() for c in s.split("|")]
            if all(set(c) <= set("-: ") for c in cells):
                continue
            rows.append(cells)
        if rows:
            return rows
    # Tab-separated or CSV
    delim = "\t" if "\t" in lines[0] else ","
    reader = csv.reader(io.StringIO(raw), delimiter=delim)
    rows = [r for r in reader if any(cell.strip() for cell in r)]
    return rows or [[raw]]


def _write_xlsx(path: Path, text: str) -> None:
    rows = _parse_rows(text)
    row_xml_parts: list[str] = []
    for r_idx, row in enumerate(rows, start=1):
        cells_xml: list[str] = []
        for c_idx, val in enumerate(row, start=1):
            ref = f"{_col_letter(c_idx)}{r_idx}"
            sval = val.strip()
            # Keep numeric cells numeric if cleanly parseable
            is_num = False
            if sval and r_idx > 1:
                try:
                    float(sval)
                    is_num = True
                except ValueError:
                    is_num = False
            if is_num:
                cells_xml.append(f'<c r="{ref}"><v>{escape(sval)}</v></c>')
            else:
                cells_xml.append(
                    f'<c r="{ref}" t="inlineStr"><is><t xml:space="preserve">{escape(sval)}</t></is></c>'
                )
        row_xml_parts.append(f'<row r="{r_idx}">{"".join(cells_xml)}</row>')

    sheet_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
        f"<sheetData>{''.join(row_xml_parts)}</sheetData></worksheet>"
    )
    workbook_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" '
        'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">'
        '<sheets><sheet name="Sheet1" sheetId="1" r:id="rId1"/></sheets></workbook>'
    )
    wb_rels = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" Target="worksheets/sheet1.xml"/>'
        "</Relationships>"
    )
    root_rels = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="xl/workbook.xml"/>'
        "</Relationships>"
    )
    content_types = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
        '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
        '<Default Extension="xml" ContentType="application/xml"/>'
        '<Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>'
        '<Override PartName="/xl/worksheets/sheet1.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>'
        "</Types>"
    )
    with zipfile.ZipFile(path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("[Content_Types].xml", content_types)
        zf.writestr("_rels/.rels", root_rels)
        zf.writestr("xl/workbook.xml", workbook_xml)
        zf.writestr("xl/_rels/workbook.xml.rels", wb_rels)
        zf.writestr("xl/worksheets/sheet1.xml", sheet_xml)


def _split_slides(text: str) -> list[tuple[str, list[str]]]:
    raw = (text or "").replace("\r\n", "\n").strip()
    if not raw:
        return [("演示文稿", [""])]
    blocks = [b.strip() for b in raw.split("\n---\n") if b.strip()]
    if len(blocks) == 1 and "\n# " in raw:
        parts = raw.split("\n# ")
        blocks = [parts[0]] + ["# " + p for p in parts[1:]]
    slides: list[tuple[str, list[str]]] = []
    for blk in blocks:
        lines = [ln.strip() for ln in blk.split("\n") if ln.strip()]
        if not lines:
            continue
        title = lines[0].lstrip("#").strip()
        body = [ln.lstrip("-* ").strip() for ln in lines[1:]] or [""]
        slides.append((title, body))
    return slides or [("演示文稿", [raw])]


def _write_pptx(path: Path, text: str) -> None:
    slides = _split_slides(text)
    sld_id_xml: list[str] = []
    pres_rels_xml: list[str] = []
    ct_overrides: list[str] = [
        '<Override PartName="/ppt/presentation.xml" ContentType="application/vnd.openxmlformats-officedocument.presentationml.presentation.main+xml"/>'
    ]

    with zipfile.ZipFile(path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for idx, (title, bullets) in enumerate(slides, start=1):
            sld_id_xml.append(f'<p:sldId id="{255 + idx}" r:id="rId{idx}"/>')
            pres_rels_xml.append(
                f'<Relationship Id="rId{idx}" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/slide" Target="slides/slide{idx}.xml"/>'
            )
            ct_overrides.append(
                f'<Override PartName="/ppt/slides/slide{idx}.xml" ContentType="application/vnd.openxmlformats-officedocument.presentationml.slide+xml"/>'
            )
            body_paras = "".join(
                f'<a:p><a:r><a:rPr lang="zh-CN" sz="2000"/><a:t>{escape(b)}</a:t></a:r></a:p>'
                for b in bullets
            )
            slide_xml = (
                '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                '<p:sld xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" '
                'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships" '
                'xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main">'
                "<p:cSld><p:spTree>"
                '<p:nvGrpSpPr><p:cNvPr id="1" name=""/><p:cNvGrpSpPr/><p:nvPr/></p:nvGrpSpPr>'
                "<p:grpSpPr/>"
                "<p:sp>"
                '<p:nvSpPr><p:cNvPr id="2" name="Title"/><p:cNvSpPr/><p:nvPr/></p:nvSpPr>'
                '<p:spPr><a:xfrm><a:off x="685800" y="457200"/><a:ext cx="10820400" cy="1143000"/></a:xfrm>'
                '<a:prstGeom prst="rect"><a:avLst/></a:prstGeom></p:spPr>'
                "<p:txBody><a:bodyPr/><a:lstStyle/>"
                f'<a:p><a:r><a:rPr lang="zh-CN" sz="3200" b="1"/><a:t>{escape(title)}</a:t></a:r></a:p>'
                "</p:txBody></p:sp>"
                "<p:sp>"
                '<p:nvSpPr><p:cNvPr id="3" name="Body"/><p:cNvSpPr/><p:nvPr/></p:nvSpPr>'
                '<p:spPr><a:xfrm><a:off x="685800" y="1828800"/><a:ext cx="10820400" cy="4572000"/></a:xfrm>'
                '<a:prstGeom prst="rect"><a:avLst/></a:prstGeom></p:spPr>'
                f"<p:txBody><a:bodyPr/><a:lstStyle/>{body_paras}</p:txBody></p:sp>"
                "</p:spTree></p:cSld></p:sld>"
            )
            zf.writestr(f"ppt/slides/slide{idx}.xml", slide_xml)

        pres_xml = (
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<p:presentation xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" '
            'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships" '
            'xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main">'
            f"<p:sldIdLst>{''.join(sld_id_xml)}</p:sldIdLst>"
            '<p:sldSz cx="12192000" cy="6858000"/>'
            '<p:notesSz cx="6858000" cy="9144000"/>'
            "</p:presentation>"
        )
        pres_rels = (
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            f"{''.join(pres_rels_xml)}</Relationships>"
        )
        root_rels = (
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="ppt/presentation.xml"/>'
            "</Relationships>"
        )
        content_types = (
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
            '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
            '<Default Extension="xml" ContentType="application/xml"/>'
            f"{''.join(ct_overrides)}</Types>"
        )
        zf.writestr("[Content_Types].xml", content_types)
        zf.writestr("_rels/.rels", root_rels)
        zf.writestr("ppt/presentation.xml", pres_xml)
        zf.writestr("ppt/_rels/presentation.xml.rels", pres_rels)


def create_native_file(raw_path: str, content: str) -> Path:
    """Create a rich, properly formatted file by extension and return its resolved Path."""
    dest = resolve_user_file_path(raw_path)
    dest.parent.mkdir(parents=True, exist_ok=True)
    ext = dest.suffix.lower()

    if ext == ".docx":
        _write_docx(dest, content)
    elif ext == ".xlsx":
        _write_xlsx(dest, content)
    elif ext == ".pptx":
        _write_pptx(dest, content)
    elif ext == ".csv":
        # UTF-8 with BOM prevents Excel Chinese mojibake on Windows
        dest.write_text(content or "", encoding="utf-8-sig")
    elif ext in (".html", ".htm"):
        body = content or ""
        if "<html" not in body.lower():
            body = (
                '<!DOCTYPE html><html lang="zh-CN"><head><meta charset="utf-8">'
                f"<title>{escape(dest.stem)}</title></head><body>{body}</body></html>"
            )
        dest.write_text(body, encoding="utf-8")
    elif ext == ".json":
        try:
            parsed = json.loads(content or "{}")
            dest.write_text(json.dumps(parsed, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        except Exception:
            dest.write_text(content or "", encoding="utf-8")
    else:
        dest.write_text(content or "", encoding="utf-8")
    return dest
