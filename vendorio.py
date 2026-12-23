# -*- coding: utf-8 -*-
"""업체 엑셀(xls / xlsx / csv ...) 읽기 + 바코드·상품명·단가·수량 열 자동 찾기 (표준 라이브러리만 사용)

load_any(path, filename) -> [ {"name": 시트이름, "rows": [[값...]], "rn": [엑셀 줄번호...]} ]
detect(sheet)            -> (헤더 줄번호, {"bc":열번호, "name":..., "cost":..., "qty":...})   열번호는 0부터, 없으면 -1
extract(sheet, hrow, cols, merge, digits) -> 추출 결과
"""
import codecs
import csv
import html.parser
import re
import struct
import xml.etree.ElementTree as ET
from decimal import Decimal, InvalidOperation

import xlsxio

MAX_ROWS = 300000


class VendorError(Exception):
    pass


# ====================================================================== readers
def load_any(path, filename=""):
    with open(path, "rb") as f:
        head = f.read(8)
        f.seek(0)
        size = f.seek(0, 2)
    if size == 0:
        raise VendorError("빈 파일입니다.")
    ext = filename.lower().rsplit(".", 1)[-1] if "." in filename else ""
    if head[:4] == b"PK\x03\x04":
        return _read_xlsx(path)
    if head[:8] == b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1":
        return _read_xls(path)
    with open(path, "rb") as f:
        raw = f.read()
    text = _decode(raw)
    low = text[:4000].lstrip().lower()
    if "<table" in text[:200000].lower() and ("<html" in low or "<table" in low or "<!doctype" in low or "<meta" in low or "<body" in low):
        sh = _read_html(text)
        if sh:
            return sh
    if low.startswith("<?xml") and "urn:schemas-microsoft-com:office:spreadsheet" in text[:2000]:
        sh = _read_xml2003(raw)
        if sh:
            return sh
    if ext in ("xls", "xlsx") and not low[:1].isprintable():
        raise VendorError("엑셀 파일로 읽을 수 없습니다. 엑셀에서 열어 .xlsx 로 다시 저장해서 올려 주세요.")
    return _read_csv(text)


def _decode(raw):
    if raw.startswith(codecs.BOM_UTF8):
        return raw[3:].decode("utf-8", errors="replace")
    if raw[:2] in (codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE):
        return raw.decode("utf-16", errors="replace")
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        pass
    for enc in ("cp949", "euc-kr"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    return raw.decode("cp949", errors="replace")


def _mk(name, rows, rns=None):
    rows = rows[:MAX_ROWS]
    if rns is None:
        rns = list(range(1, len(rows) + 1))
    keep = [(r, n) for r, n in zip(rows, rns) if any(x not in (None, "") and str(x).strip() != "" for x in r)]
    return {"name": name, "rows": [k[0] for k in keep], "rn": [k[1] for k in keep]}


def _read_xlsx(path):
    out = []
    wb = xlsxio.Workbook(path)
    try:
        for nm in wb.sheet_names():
            rows, rns = [], []
            for rn, r in wb.rows(nm):
                rows.append(r)
                rns.append(rn)
                if len(rows) >= MAX_ROWS:
                    break
            if rows:
                out.append(_mk(nm, rows, rns))
    finally:
        wb.close()
    if not out:
        raise VendorError("내용이 있는 시트가 없습니다.")
    return out


def _read_csv(text):
    first = ""
    for line in text.splitlines():
        if line.strip():
            first = line
            break
    cnt = {d: first.count(d) for d in (",", "\t", ";", "|")}
    delim = max(cnt, key=cnt.get) if max(cnt.values()) else ","
    csv.field_size_limit(1 << 28)
    rows = []
    for r in csv.reader(text.splitlines(), delimiter=delim):
        rows.append(list(r))
        if len(rows) >= MAX_ROWS:
            break
    sh = _mk("CSV", rows)
    if not sh["rows"]:
        raise VendorError("내용이 없는 파일입니다.")
    return [sh]


class _Tables(html.parser.HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.tables, self.stack = [], []

    def handle_starttag(self, tag, attrs):
        if tag == "table":
            self.stack.append({"rows": [], "row": None, "cell": None})
        elif self.stack:
            t = self.stack[-1]
            if tag == "tr":
                t["row"] = []
            elif tag in ("td", "th"):
                t["cell"] = []
                if t["row"] is None:
                    t["row"] = []
            elif tag == "br" and t["cell"] is not None:
                t["cell"].append(" ")

    def handle_endtag(self, tag):
        if not self.stack:
            return
        t = self.stack[-1]
        if tag in ("td", "th") and t["cell"] is not None:
            t["row"].append("".join(t["cell"]).strip())
            t["cell"] = None
        elif tag == "tr" and t["row"] is not None:
            t["rows"].append(t["row"])
            t["row"] = None
        elif tag == "table":
            self.tables.append(self.stack.pop()["rows"])

    def handle_data(self, data):
        if self.stack and self.stack[-1]["cell"] is not None:
            self.stack[-1]["cell"].append(data)


def _read_html(text):
    p = _Tables()
    p.feed(text)
    best = sorted([t for t in p.tables if len(t) >= 2], key=lambda t: -len(t))
    return [_mk("표%d" % (i + 1), t) for i, t in enumerate(best[:5])]


def _read_xml2003(raw):
    try:
        root = ET.fromstring(raw)
    except ET.ParseError:
        return []
    ns = "{urn:schemas-microsoft-com:office:spreadsheet}"
    out = []
    for ws in root.iter(ns + "Worksheet"):
        rows = []
        for row in ws.iter(ns + "Row"):
            cells = []
            for c in row.findall(ns + "Cell"):
                idx = c.get(ns + "Index")
                if idx:
                    while len(cells) < int(idx) - 1:
                        cells.append(None)
                d = c.find(ns + "Data")
                v = None
                if d is not None:
                    v = "".join(d.itertext())
                    if d.get(ns + "Type") == "Number":
                        v = _num_or_text(v)
                cells.append(v)
            rows.append(cells)
        sh = _mk(ws.get(ns + "Name") or "Sheet", rows)
        if sh["rows"]:
            out.append(sh)
    return out


def _num_or_text(s):
    try:
        f = float(s)
        return int(f) if f == int(f) and abs(f) < 1e15 else f
    except ValueError:
        return s


# ---------------------------------------------------------------- .xls (BIFF5/8)
def _ole_streams(data):
    if data[:8] != b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1":
        raise VendorError("엑셀(.xls) 파일이 아닙니다.")
    ss = 1 << struct.unpack_from("<H", data, 30)[0]
    mss = 1 << struct.unpack_from("<H", data, 32)[0]
    n_fat, dir_start, cutoff, mf_start, n_mf, dif_start, n_dif = struct.unpack_from("<IIIIIII", data, 44)[0], struct.unpack_from("<I", data, 48)[0], struct.unpack_from("<I", data, 56)[0], struct.unpack_from("<I", data, 60)[0], struct.unpack_from("<I", data, 64)[0], struct.unpack_from("<I", data, 68)[0], struct.unpack_from("<I", data, 72)[0]

    def sec(i):
        o = (i + 1) * ss
        return data[o:o + ss]

    difat = list(struct.unpack_from("<109I", data, 76))
    s = dif_start
    for _ in range(n_dif):
        if s >= 0xFFFFFFFA:
            break
        b = sec(s)
        vals = struct.unpack("<%dI" % (ss // 4), b)
        difat += list(vals[:-1])
        s = vals[-1]
    fat = []
    for i in difat:
        if i >= 0xFFFFFFFA:
            continue
        b = sec(i)
        fat += list(struct.unpack("<%dI" % (len(b) // 4), b))

    def chain(start):
        out, seen = [], set()
        while start < 0xFFFFFFFA and start not in seen and start < len(fat):
            seen.add(start)
            out.append(start)
            start = fat[start]
        return out

    def read_big(start):
        return b"".join(sec(i) for i in chain(start))

    dirb = read_big(dir_start)
    ents = []
    for o in range(0, len(dirb) - 127, 128):
        nl = struct.unpack_from("<H", dirb, o + 64)[0]
        name = dirb[o:o + max(0, nl - 2)].decode("utf-16le", errors="replace")
        typ = dirb[o + 66]
        st = struct.unpack_from("<I", dirb, o + 116)[0]
        sz = struct.unpack_from("<I", dirb, o + 120)[0]
        ents.append((name, typ, st, sz))
    root = next((e for e in ents if e[1] == 5), None)
    mini = read_big(root[2])[:root[3]] if root else b""
    minifat = []
    if mf_start < 0xFFFFFFFA:
        mb = read_big(mf_start)
        minifat = list(struct.unpack("<%dI" % (len(mb) // 4), mb))

    def read_mini(start, size):
        out, seen = [], set()
        while start < 0xFFFFFFFA and start not in seen and start < len(minifat):
            seen.add(start)
            out.append(mini[start * mss:(start + 1) * mss])
            start = minifat[start]
        return b"".join(out)[:size]

    res = {}
    for name, typ, st, sz in ents:
        if typ != 2:
            continue
        res[name] = read_mini(st, sz) if sz < cutoff else read_big(st)[:sz]
    return res


class _Segs:
    """SST 문자열이 CONTINUE 레코드에 걸쳐 있어도 읽는 도우미"""

    def __init__(self, segs):
        self.s, self.i, self.p = segs, 0, 0

    def avail(self):
        return len(self.s[self.i]) - self.p

    def nxt(self):
        self.i += 1
        self.p = 0
        if self.i >= len(self.s):
            raise IndexError

    def take(self, n):
        out = b""
        while n > 0:
            if self.avail() == 0:
                self.nxt()
            k = min(n, self.avail())
            out += self.s[self.i][self.p:self.p + k]
            self.p += k
            n -= k
        return out

    def chars(self, cch, uni):
        out = []
        while cch > 0:
            if self.avail() == 0:
                self.nxt()
                uni = bool(self.s[self.i][0] & 1)
                self.p = 1
            per = 2 if uni else 1
            n = min(cch, self.avail() // per)
            if n <= 0:
                self.nxt()
                uni = bool(self.s[self.i][0] & 1)
                self.p = 1
                continue
            raw = self.s[self.i][self.p:self.p + n * per]
            self.p += n * per
            out.append(raw.decode("utf-16le", errors="replace") if uni else raw.decode("latin-1"))
            cch -= n
        return "".join(out)


def _parse_sst(segs):
    r = _Segs(segs)
    r.take(4)
    uniq = struct.unpack("<I", r.take(4))[0]
    out = []
    try:
        for _ in range(uniq):
            cch = struct.unpack("<H", r.take(2))[0]
            fl = r.take(1)[0]
            runs = struct.unpack("<H", r.take(2))[0] if fl & 8 else 0
            ph = struct.unpack("<I", r.take(4))[0] if fl & 4 else 0
            out.append(r.chars(cch, bool(fl & 1)))
            if runs:
                r.take(4 * runs)
            if ph:
                r.take(ph)
    except (IndexError, struct.error):
        pass
    return out


def _rk(v):
    if v & 2:
        n = struct.unpack("<i", struct.pack("<I", v))[0] >> 2
        n = float(n)
    else:
        n = struct.unpack("<d", struct.pack("<Q", (v & 0xFFFFFFFC) << 32))[0]
    if v & 1:
        n /= 100.0
    return int(n) if n == int(n) and abs(n) < 1e15 else n


def _read_xls(path):
    with open(path, "rb") as f:
        data = f.read()
    st = _ole_streams(data)
    wbs = st.get("Workbook") or st.get("Book")
    if not wbs:
        raise VendorError("엑셀 통합문서를 찾을 수 없습니다. (암호가 걸린 파일이면 암호를 풀고 다시 저장해 주세요)")
    recs, o = [], 0
    while o + 4 <= len(wbs):
        rid, ln = struct.unpack_from("<HH", wbs, o)
        recs.append((rid, wbs[o + 4:o + 4 + ln], o))
        o += 4 + ln
    biff8 = True
    if recs and recs[0][0] == 0x809 and len(recs[0][1]) >= 2:
        biff8 = struct.unpack_from("<H", recs[0][1], 0)[0] >= 0x0600
    cp = "cp949"
    sst, sheets = [], []
    i = 0
    while i < len(recs):
        rid, d, off = recs[i]
        if rid == 0x42 and len(d) >= 2:
            c = struct.unpack_from("<H", d, 0)[0]
            cp = "cp%d" % c if c not in (1200, 65001) else "utf-8"
        elif rid == 0xFC:
            segs = [d]
            while i + 1 < len(recs) and recs[i + 1][0] == 0x3C:
                i += 1
                segs.append(recs[i][1])
            sst = _parse_sst(segs)
        elif rid == 0x85 and len(d) >= 8:
            so = struct.unpack_from("<I", d, 0)[0]
            typ = d[5]
            if biff8:
                cch, fl = d[6], d[7]
                nm = d[8:8 + cch * (2 if fl & 1 else 1)].decode("utf-16le" if fl & 1 else "latin-1", errors="replace")
            else:
                cch = d[6]
                nm = d[7:7 + cch].decode(cp, errors="replace")
            if typ == 0:
                sheets.append((nm, so))
        i += 1
    pos2idx = {r[2]: k for k, r in enumerate(recs)}

    def text_of(d, p, bif8):
        if bif8:
            cch = struct.unpack_from("<H", d, p)[0]
            fl = d[p + 2]
            q = p + 3
            if fl & 8:
                q += 2
            if fl & 4:
                q += 4
            if fl & 1:
                return d[q:q + cch * 2].decode("utf-16le", errors="replace")
            return d[q:q + cch].decode("latin-1")
        cch = struct.unpack_from("<H", d, p)[0]
        return d[p + 2:p + 2 + cch].decode(cp, errors="replace")

    out = []
    for nm, so in sheets:
        k = pos2idx.get(so)
        if k is None:
            continue
        cells = {}
        depth = 0
        pend = None
        while k < len(recs):
            rid, d, _o = recs[k]
            k += 1
            if rid == 0x809:
                depth += 1
                continue
            if rid == 0x0A:
                depth -= 1
                if depth <= 0:
                    break
                continue
            if depth != 1:
                continue
            try:
                if rid == 0xFD:
                    r, c, _x, ix = struct.unpack_from("<HHHI", d, 0)
                    cells[(r, c)] = sst[ix] if ix < len(sst) else ""
                elif rid == 0x204:
                    r, c, _x = struct.unpack_from("<HHH", d, 0)
                    cells[(r, c)] = text_of(d, 6, biff8)
                elif rid == 0x203:
                    r, c, _x = struct.unpack_from("<HHH", d, 0)
                    v = struct.unpack_from("<d", d, 6)[0]
                    cells[(r, c)] = int(v) if v == int(v) and abs(v) < 1e15 else v
                elif rid == 0x27E:
                    r, c, _x, v = struct.unpack_from("<HHHI", d, 0)
                    cells[(r, c)] = _rk(v)
                elif rid == 0xBD:
                    r, c0 = struct.unpack_from("<HH", d, 0)
                    n = (len(d) - 6) // 6
                    for j in range(n):
                        _x, v = struct.unpack_from("<HI", d, 4 + 6 * j)
                        cells[(r, c0 + j)] = _rk(v)
                elif rid == 0x06:
                    r, c, _x = struct.unpack_from("<HHH", d, 0)
                    if d[12:14] == b"\xff\xff":
                        pend = (r, c)
                    else:
                        v = struct.unpack_from("<d", d, 6)[0]
                        cells[(r, c)] = int(v) if v == int(v) and abs(v) < 1e15 else v
                elif rid == 0x207 and pend:
                    cells[pend] = text_of(d, 0, biff8)
                    pend = None
            except (struct.error, IndexError):
                continue
        if cells:
            rmax = max(r for r, _ in cells)
            byrow = {}
            for (r, c), v in cells.items():
                byrow.setdefault(r, {})[c] = v
            rows, rns = [], []
            for r in sorted(byrow):
                cs = byrow[r]
                row = [None] * (max(cs) + 1)
                for c, v in cs.items():
                    row[c] = v
                rows.append(row)
                rns.append(r + 1)
            out.append(_mk(nm, rows, rns))
    if not out:
        raise VendorError("내용이 있는 시트가 없습니다.")
    return out


# ====================================================================== column detection
def _norm(h):
    return re.sub(r"[\s_\-\.\(\)\[\]/·*:,]", "", str(h if h is not None else "")).lower()


_EXACT = {
    "bc": ["바코드", "바코드번호", "상품바코드", "낱개바코드", "단품바코드", "제품바코드", "barcode", "ean", "ean13", "upc", "jan", "국제표준코드", "표준코드"],
    "name": ["상품명", "품명", "품목명", "제품명", "상품이름", "품목", "상품", "제품", "이름", "명칭", "name", "productname", "itemname", "description", "상품명칭"],
    "cost": ["단가", "입고단가", "매입단가", "매입가", "입고가", "공급단가", "공급가", "납품단가", "도매가", "원가", "매입원가", "구매단가", "납품가", "unitprice", "price", "cost"],
    "qty": ["수량", "입고수량", "발주수량", "주문수량", "납품수량", "출고수량", "낱개수량", "총수량", "qty", "quantity", "ea", "입고수", "주문수"],
}
_WEAK = {
    "bc": ["상품코드", "품목코드", "코드", "자체코드", "품번", "제품코드", "itemcode", "productcode", "sku"],
}
_CONTAIN = {
    "bc": ["바코드", "barcode", "ean"],
    "name": ["상품명", "품명", "제품명", "품목명", "productname", "itemname"],
    "cost": ["단가", "매입가", "입고가", "공급가", "납품가", "원가", "unitprice"],
    "qty": ["수량", "qty", "quantity"],
}
_BAD = {
    "bc": ["박스", "case", "카톤", "ctn", "묶음"],
    "name": ["규격", "옵션", "코드"],
    "cost": ["소비자", "판매", "권장", "정가", "합계", "총", "금액", "공급가액", "세액", "할인", "시중", "표준"],
    "qty": ["박스", "합계", "총액", "재고", "잔여", "현재", "금액", "단가", "입수", "case", "카톤"],
}
KINDS = ("bc", "name", "cost", "qty")


def _score(h, kind):
    n = _norm(h)
    if not n or len(n) > 30:
        return 0.0
    bad = any(b in n for b in _BAD[kind])
    if n in [_norm(x) for x in _EXACT[kind]]:
        return 3.0 if not bad or n in [_norm(x) for x in _EXACT[kind]] else 2.0
    if any(c in n for c in _CONTAIN[kind]):
        return 0.5 if bad else 2.0
    if kind in _WEAK and n in [_norm(x) for x in _WEAK[kind]]:
        return 1.0
    return 0.0


def _row_assign(row):
    best = {}
    for ci, v in enumerate(row):
        if v is None or str(v).strip() == "":
            continue
        for k in KINDS:
            s = _score(v, k)
            if s > 0 and (k not in best or s > best[k][0]):
                best[k] = (s, ci)
    # 한 열은 한 항목에만 쓴다 (점수 높은 쪽 우선)
    used, res = {}, {}
    for k, (s, ci) in sorted(best.items(), key=lambda kv: -kv[1][0]):
        if ci in used:
            continue
        used[ci] = k
        res[k] = (s, ci)
    return res


def is_barcode_like(v):
    t = bc_text(v)
    return t.isdigit() and 8 <= len(t) <= 14


def detect(sheet):
    """(헤더 줄번호 또는 0, {"bc":열,"name":열,"cost":열,"qty":열})"""
    rows, rns = sheet["rows"], sheet["rn"]
    best = (0.0, None, None)
    for ix in range(min(len(rows), 40)):
        a = _row_assign(rows[ix])
        if len(a) < 2 and not (len(a) == 1 and "bc" in a):
            continue
        sc = sum(s for s, _ in a.values()) + (1.0 if "bc" in a else 0) + (0.5 if "qty" in a else 0)
        if sc > best[0]:
            best = (sc, ix, a)
    cols = {k: -1 for k in KINDS}
    hrow = 0
    if best[1] is not None:
        hrow = rns[best[1]]
        for k, (_, ci) in best[2].items():
            cols[k] = ci
    if cols["bc"] < 0:     # 제목이 없거나 못 알아본 경우: 바코드처럼 보이는 숫자 열을 찾는다
        start = 0 if best[1] is None else best[1] + 1
        sample = rows[start:start + 200]
        width = max((len(r) for r in sample), default=0)
        top, topc = 0.0, -1
        for ci in range(width):
            vals = [r[ci] for r in sample if ci < len(r) and r[ci] not in (None, "")]
            if len(vals) < 2:
                continue
            frac = sum(1 for v in vals if is_barcode_like(v)) / len(vals)
            if frac > top and frac >= 0.6 and ci not in cols.values():
                top, topc = frac, ci
        cols["bc"] = topc
    return hrow, cols


# ====================================================================== extraction
def bc_text(v):
    if v is None:
        return ""
    if isinstance(v, bool):
        return ""
    if isinstance(v, int):
        return str(v)
    if isinstance(v, float):
        return str(int(v)) if v == int(v) and abs(v) < 1e18 else repr(v)
    t = str(v).strip().replace("​", "")
    if t.startswith("'"):
        t = t[1:]
    if re.fullmatch(r"\d+\.0+", t):
        t = t.split(".")[0]
    return t.replace(" ", "")


def parse_num(v):
    """숫자 또는 숫자 문자열(1,200 / 1,200원 / ₩1200) -> int/float, 못 읽으면 None"""
    if v is None or isinstance(v, bool):
        return None
    if isinstance(v, (int, float)):
        return int(v) if isinstance(v, float) and v == int(v) and abs(v) < 1e15 else v
    t = re.sub(r"[,\s원₩￦$]", "", str(v))
    t = t.replace("\u2212", "-").replace("\u2013", "-").replace("\uff0d", "-")
    neg = False
    if len(t) > 2 and t[0] == "(" and t[-1] == ")":      # (3) = -3
        t, neg = t[1:-1], True
    elif len(t) > 1 and t[-1] == "-":                    # 3- = -3
        t, neg = t[:-1], True
    if t == "":
        return None
    try:
        f = float(t)
    except ValueError:
        return None
    if neg:
        f = -f
    return int(f) if f == int(f) and abs(f) < 1e15 else f


def extract(sheet, hrow, cols, merge=True, digits=0):
    rows, rns = sheet["rows"], sheet["rn"]
    cbc, cnm, cco, cqt = (cols.get(k, -1) for k in KINDS)
    if cbc < 0:
        raise VendorError("바코드 열을 정해 주세요.")
    if cqt < 0:
        raise VendorError("수량 열을 정해 주세요.")

    def at(r, c):
        return r[c] if 0 <= c < len(r) else None

    items, skipped = [], []
    for r, rn in zip(rows, rns):
        if rn <= hrow:
            continue
        raw_bc = at(r, cbc)
        bc = bc_text(raw_bc)
        name = at(r, cnm)
        name = "" if name is None else str(name).strip()
        qty_raw = at(r, cqt)
        qty = parse_num(qty_raw)
        cost_raw = at(r, cco)
        cost = parse_num(cost_raw)
        if bc == "" and name == "" and qty is None:
            continue
        warn = []
        if not re.search(r"\d", bc):
            skipped.append({"rn": rn, "bc": bc, "name": name, "why": "바코드 없음 (합계·빈 줄 등)"})
            continue
        if re.fullmatch(r"\d+(\.\d+)?[eE]\+?\d+", bc):
            try:
                bc = str(int(Decimal(bc)))
            except (InvalidOperation, ValueError):
                pass
            warn.append("바코드가 지수(E+) 형태였습니다. 끝자리가 0으로 바뀌었을 수 있으니 확인")
        elif not bc.isdigit():
            warn.append("바코드에 숫자 아닌 글자")
        if qty is None or qty == 0:
            skipped.append({"rn": rn, "bc": bc, "name": name, "why": "수량이 없거나 0 (%s)" % ("" if qty_raw is None else qty_raw)})
            continue
        if isinstance(qty, float):
            warn.append("수량이 소수")
        if cost_raw not in (None, "") and cost is None:
            warn.append("단가를 숫자로 읽을 수 없음 (빈칸 처리)")
        if digits and bc.isdigit() and len(bc) != digits:
            warn.append("자리수 %d (기준 %d)" % (len(bc), digits))
        items.append({"rn": rn, "bc": bc, "name": name, "cost": cost, "qty": qty, "warn": warn})
    n_lines = len(items)
    n_dup = 0
    if merge:
        seen = {}
        out = []
        for it in items:
            k = it["bc"]
            if k in seen:
                n_dup += 1
                b = seen[k]
                b["qty"] += it["qty"]
                if not b["name"] and it["name"]:
                    b["name"] = it["name"]
                if b["cost"] is None and it["cost"] is not None:
                    b["cost"] = it["cost"]
                elif it["cost"] is not None and b["cost"] != it["cost"] and "같은 바코드인데 단가가 다름 (처음 값 사용)" not in b["warn"]:
                    b["warn"].append("같은 바코드인데 단가가 다름 (처음 값 사용)")
                for w in it["warn"]:
                    if w not in b["warn"]:
                        b["warn"].append(w)
                b["lines"] = b.get("lines", 1) + 1
            else:
                it["lines"] = 1
                seen[k] = it
                out.append(it)
        items = out
    return {"items": items, "skipped": skipped, "n_lines": n_lines, "n_dup": n_dup}
