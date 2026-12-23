# -*- coding: utf-8 -*-
"""Minimal xlsx reader / writer using only the Python standard library.

Reader: streams rows (works for 400-500k row files).
Writer: shared strings + a text-format style for the first column, the same layout the scanner app
writes (this layout is accepted by Symphony upload).
"""
import io
import re
import zipfile
import xml.etree.ElementTree as ET
from xml.sax.saxutils import escape

NS = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
RNS = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}"
PKG = "{http://schemas.openxmlformats.org/package/2006/relationships}"


def col_index(ref):
    """'AB12' -> 28 (1-based column)"""
    n = 0
    for ch in ref:
        if ch.isalpha():
            n = n * 26 + (ord(ch.upper()) - 64)
        else:
            break
    return n


def col_name(i):
    s = ""
    while i > 0:
        i, r = divmod(i - 1, 26)
        s = chr(65 + r) + s
    return s


def _num(txt):
    try:
        f = float(txt)
    except ValueError:
        return txt
    if f == int(f) and abs(f) < 1e15:
        return int(f)
    return f


class Workbook:
    def __init__(self, src):
        self.z = zipfile.ZipFile(src)
        self.names = {}  # sheet name -> part path
        self.order = []
        self._load_book()
        self._sst = None

    def _load_book(self):
        wb = ET.fromstring(self.z.read("xl/workbook.xml"))
        rels = ET.fromstring(self.z.read("xl/_rels/workbook.xml.rels"))
        rmap = {}
        for r in rels.iter(PKG + "Relationship"):
            t = r.get("Target")
            t = t.lstrip("/")
            if not t.startswith("xl/"):
                t = "xl/" + t
            rmap[r.get("Id")] = t
        for s in wb.iter(NS + "sheet"):
            rid = s.get(RNS + "id")
            if rid in rmap:
                self.names[s.get("name")] = rmap[rid]
                self.order.append(s.get("name"))

    def sheet_names(self):
        return list(self.order)

    def _shared(self):
        if self._sst is not None:
            return self._sst
        out = []
        if "xl/sharedStrings.xml" in self.z.namelist():
            with self.z.open("xl/sharedStrings.xml") as f:
                for _, el in ET.iterparse(f, events=("end",)):
                    if el.tag == NS + "si":
                        out.append("".join(t.text or "" for t in el.iter(NS + "t")))
                        el.clear()
        self._sst = out
        return out

    def rows(self, sheet=None, max_cols=None):
        """Yield (row_number, [values]) for every row that has data. Values: str / int / float."""
        name = sheet if sheet is not None else self.order[0]
        part = self.names[name]
        sst = self._shared()
        with self.z.open(part) as f:
            cur = None
            rown = 0
            for ev, el in ET.iterparse(f, events=("start", "end")):
                if ev == "start":
                    if el.tag == NS + "row":
                        cur = []
                        rown = int(el.get("r") or (rown + 1))
                    continue
                tag = el.tag
                if tag == NS + "c":
                    ref = el.get("r") or ""
                    ci = col_index(ref) if ref else (len(cur) + 1)
                    if max_cols and ci > max_cols:
                        el.clear()
                        continue
                    t = el.get("t")
                    v = el.find(NS + "v")
                    val = None
                    if t == "s":
                        if v is not None and v.text is not None:
                            k = int(v.text)
                            val = sst[k] if k < len(sst) else ""
                    elif t == "inlineStr":
                        is_ = el.find(NS + "is")
                        if is_ is not None:
                            val = "".join(x.text or "" for x in is_.iter(NS + "t"))
                    elif t in ("str", "e"):
                        val = v.text if v is not None else None
                    elif t == "b":
                        val = (v.text == "1") if v is not None else None
                    else:
                        if v is not None and v.text is not None:
                            val = _num(v.text)
                    while len(cur) < ci - 1:
                        cur.append(None)
                    if len(cur) < ci:
                        cur.append(val)
                    else:
                        cur[ci - 1] = val
                    el.clear()
                elif tag == NS + "row":
                    if cur and any(x not in (None, "") for x in cur):
                        yield rown, cur
                    cur = None
                    el.clear()

    def close(self):
        self.z.close()


def read_all(src, sheet=None, max_rows=None):
    wb = Workbook(src)
    out = []
    for rn, r in wb.rows(sheet):
        out.append(r)
        if max_rows and len(out) >= max_rows:
            break
    wb.close()
    return out


# ------------------------------------------------------------------ writer
_HEAD = '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
_BAD = re.compile("[\x00-\x08\x0b\x0c\x0e-\x1f\ud800-\udfff]")


def _clean(t):
    return _BAD.sub("", t)


def _fmt_num(v):
    if isinstance(v, bool):
        return "1" if v else "0"
    if isinstance(v, int):
        return str(v)
    return repr(float(v))


def build_xlsx(sheets, dest=None):
    """sheets: list of dict(name=, rows=<iterable of lists>, widths=[...], text_cols=[0], header_rows=1, inline=False)
    str -> text, int/float -> number, None/'' -> empty cell.
    inline=True writes strings inline (no shared-strings table): streams, for very large sheets.
    Returns bytes (or writes to `dest`, a path or file object, and returns None)."""
    n = len(sheets)
    use_sst = any(not s.get("inline") for s in sheets)
    bio = io.BytesIO() if dest is None else dest
    z = zipfile.ZipFile(bio, "w", zipfile.ZIP_DEFLATED)
    ct = [_HEAD, '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">',
          '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>',
          '<Default Extension="xml" ContentType="application/xml"/>',
          '<Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>']
    for i in range(n):
        ct.append('<Override PartName="/xl/worksheets/sheet%d.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>' % (i + 1))
    ct.append('<Override PartName="/xl/styles.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.styles+xml"/>')
    if use_sst:
        ct.append('<Override PartName="/xl/sharedStrings.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sharedStrings+xml"/>')
    ct.append("</Types>")
    z.writestr("[Content_Types].xml", "".join(ct).encode("utf-8"))
    z.writestr("_rels/.rels", (_HEAD + '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
               '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="xl/workbook.xml"/></Relationships>').encode("utf-8"))
    sh = "".join('<sheet name="%s" sheetId="%d" r:id="rId%d"/>' % (escape(_clean(s["name"])[:31], {'"': "&quot;"}), i + 1, i + 1) for i, s in enumerate(sheets))
    z.writestr("xl/workbook.xml", (_HEAD + '<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" '
               'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"><sheets>' + sh + '</sheets></workbook>').encode("utf-8"))
    rel = "".join('<Relationship Id="rId%d" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" Target="worksheets/sheet%d.xml"/>' % (i + 1, i + 1) for i in range(n))
    rel += '<Relationship Id="rId%d" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/styles" Target="styles.xml"/>' % (n + 1)
    if use_sst:
        rel += '<Relationship Id="rId%d" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/sharedStrings" Target="sharedStrings.xml"/>' % (n + 2)
    z.writestr("xl/_rels/workbook.xml.rels", (_HEAD + '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">' + rel + "</Relationships>").encode("utf-8"))
    z.writestr("xl/styles.xml", (_HEAD + '<styleSheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"><fonts count="1"><font><sz val="11"/><name val="Malgun Gothic"/></font></fonts>'
               '<fills count="2"><fill><patternFill patternType="none"/></fill><fill><patternFill patternType="gray125"/></fill></fills>'
               '<borders count="1"><border><left/><right/><top/><bottom/><diagonal/></border></borders>'
               '<cellStyleXfs count="1"><xf numFmtId="0" fontId="0" fillId="0" borderId="0"/></cellStyleXfs>'
               '<cellXfs count="2"><xf numFmtId="0" fontId="0" fillId="0" borderId="0" xfId="0"/>'
               '<xf numFmtId="49" fontId="0" fillId="0" borderId="0" xfId="0" applyNumberFormat="1"/></cellXfs>'
               '<cellStyles count="1"><cellStyle name="Normal" xfId="0" builtinId="0"/></cellStyles></styleSheet>').encode("utf-8"))
    sst = []
    sidx = {}
    cn = [col_name(i) for i in range(1, 80)]
    for si, s in enumerate(sheets):
        hdr = s.get("header_rows", 1)
        textcols = set(s.get("text_cols", [0]))
        widths = s.get("widths")
        inline = bool(s.get("inline"))
        with z.open("xl/worksheets/sheet%d.xml" % (si + 1), "w", force_zip64=True) as f:
            head = [_HEAD, '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"><sheetViews><sheetView workbookViewId="0"/></sheetViews><sheetFormatPr defaultRowHeight="15"/>']
            if widths:
                head.append("<cols>" + "".join('<col min="%d" max="%d" width="%s" customWidth="1"/>' % (i + 1, i + 1, w) for i, w in enumerate(widths)) + "</cols>")
            head.append("<sheetData>")
            f.write("".join(head).encode("utf-8"))
            buf = []
            for ri, row in enumerate(s["rows"]):
                if row is None:
                    continue
                cells = []
                for ci, v in enumerate(row):
                    if v is None or v == "":
                        continue
                    ref = (cn[ci] if ci < 79 else col_name(ci + 1)) + str(ri + 1)
                    if isinstance(v, (int, float)) and not isinstance(v, bool):
                        cells.append('<c r="%s"><v>%s</v></c>' % (ref, _fmt_num(v)))
                    else:
                        t = _clean(str(v))
                        if inline:
                            st = ' s="1"' if (ci in textcols and ri >= hdr) else ""
                            cells.append('<c r="%s"%s t="inlineStr"><is><t xml:space="preserve">%s</t></is></c>' % (ref, st, escape(t)))
                        else:
                            k = sidx.get(t)
                            if k is None:
                                k = len(sst)
                                sst.append(t)
                                sidx[t] = k
                            st = ' s="1"' if (ci in textcols and ri >= hdr) else ""
                            cells.append('<c r="%s"%s t="s"><v>%d</v></c>' % (ref, st, k))
                buf.append('<row r="%d">%s</row>' % (ri + 1, "".join(cells)))
                if len(buf) >= 2000:
                    f.write("".join(buf).encode("utf-8"))
                    buf = []
            if buf:
                f.write("".join(buf).encode("utf-8"))
            f.write(b"</sheetData></worksheet>")
    if use_sst:
        with z.open("xl/sharedStrings.xml", "w", force_zip64=True) as f:
            f.write((_HEAD + '<sst xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" count="%d" uniqueCount="%d">' % (len(sst), len(sst))).encode("utf-8"))
            for i in range(0, len(sst), 5000):
                f.write("".join('<si><t xml:space="preserve">%s</t></si>' % escape(t) for t in sst[i:i + 5000]).encode("utf-8"))
            f.write(b"</sst>")
    z.close()
    if dest is None:
        return bio.getvalue()
    return None
