# -*- coding: utf-8 -*-
"""Business logic of the stock-check program (barcode scan -> totals -> upload file -> storage)."""
import datetime
import hashlib
import io
import json
import os
import re
import secrets
import sqlite3
import threading
import time
import sys

import xlsxio

PRICE_NAMES = ["소비자가"] + ["판매가 %d" % i for i in range(1, 11)]
MASTER_COLS = ["바코드", "상품명", "규격", "입고단가", "판매가", "최초저장일", "최종갱신일", "소비자가"] + ["판매가 %d" % i for i in range(1, 11)]
MASTER_FIELDS = ["bc", "name", "spec", "cost", "price", "first_saved", "last_updated", "cons"] + ["p%d" % i for i in range(1, 11)]
STORE_COLS = ["바코드", "상품명", "규격", "입고단가", "판매가", "누적수량", "최근수량", "최근일자", "최근작업", "입고횟수", "최초일자"]
STORE_FIELDS = ["bc", "name", "spec", "cost", "price", "total_qty", "last_qty", "last_date", "last_job", "cnt", "first_date"]
LOG_COLS = ["작업 (일자 | 작업명)", "저장일자", "작업명", "바코드", "상품명", "규격", "수량", "입고단가", "판매가", "입고금액", "작업자"]
LOG_FIELDS = ["wkey", "date", "job", "bc", "name", "spec", "qty", "cost", "price", "amount", "worker"]
LIST_COLS = ["작업 (일자 | 작업명)", "저장일자", "작업명", "상품 종류", "총 수량", "입고금액", "줄 수", "저장시각", "소속", "이름", "직위", "작업자", "메모"]
LIST_FIELDS = ["wkey", "date", "job", "kinds", "total_qty", "total_amt", "rows", "saved_at", "team", "name", "pos", "worker", "memo"]

MODES = ["DB 우선 → 백업", "DB만", "DB_백업만"]
DEFAULTS = {
    "app_title": "바코드 재고체크 (범용)",
    "digits": "13",
    "defqty": "1",
    "store_mode": "누적",       # 누적 / 덮어쓰기
    "sound": "1",
    "price_kind": "판매가",
    "lookup_mode": MODES[0],
    "view_cols": "[]", "export_cols": "[]", "skin": "기본", "menu_order": "[]", "inv_export_cols": "[]",
    "db_cols": "[]",
    "map_bc": "바코드", "map_name": "상품명", "map_spec": "규격", "map_cost": "입고단가", "map_price": "판매가", "map_qty": "입고수량",
    "db_file": "",
    "dup_col": "", "dup_order": "", "dup_tie": "첫 행",   # 같은 바코드가 여러 줄일 때 어느 줄을 쓸지
    "auto_on": "0", "auto_time": "06:00", "auto_dir": "", "auto_prefix": "재고관리Python_auto", "auto_keep": "7", "auto_master": "1",
    "bk_on": "0", "bk_time": "18:30", "bk_dir": "", "bk_keep": "14", "bk_last": "", "bk_msg": "",   # 자료 파일 자동 백업(예약)
    "auto_last": "", "auto_msg": "",     # 모바일 파일 자동 저장(예약): 마지막 실행 날짜 / 결과 메시지
}


def is_network_path(p):
    """네트워크 위치인지 (Windows: \\\\서버\\공유 또는 매핑된 네트워크 드라이브)"""
    try:
        p = os.path.abspath(p)
        if p.startswith("\\\\"):
            return True
        if sys.platform.startswith("win") and len(p) > 1 and p[1] == ":":
            import ctypes
            return ctypes.windll.kernel32.GetDriveTypeW(p[:2] + "\\") == 4
    except Exception:
        pass
    return False


class AppError(Exception):
    def __init__(self, msg, code=400):
        Exception.__init__(self, msg)
        self.msg = msg
        self.code = code


def norm(h):
    return re.sub(r"[\s_]+", "", str(h if h is not None else "")).lower()


def today():
    return datetime.date.today().isoformat()


def fmtnum(v):
    try:
        f = float(v)
        return str(int(f)) if f == int(f) else ("%.4f" % f).rstrip("0").rstrip(".")
    except Exception:
        return str(v)


def now():
    return datetime.datetime.now().strftime("%Y-%m-%d %H:%M")


def to_num(v, default=0.0):
    if v is None or v == "":
        return default
    if isinstance(v, (int, float)):
        return v
    try:
        s = str(v).replace(",", "").strip()
        f = float(s)
        return int(f) if f == int(f) and abs(f) < 1e15 else f
    except ValueError:
        return default


def is_num(v):
    if v is None or v == "":
        return False
    if isinstance(v, (int, float)):
        return True
    try:
        float(str(v).replace(",", "").strip())
        return True
    except ValueError:
        return False


def bc_text(v):
    """cell value -> barcode text (numbers keep all digits, no '.0')"""
    if v is None:
        return ""
    if isinstance(v, float) and v == int(v):
        return str(int(v))
    return str(v).strip()


def cell_text(v):
    if v is None:
        return ""
    if isinstance(v, float) and v == int(v) and abs(v) < 1e15:
        return str(int(v))
    return str(v)


def hash_pw(pw, salt=None):
    salt = salt or secrets.token_hex(8)
    h = hashlib.pbkdf2_hmac("sha256", pw.encode("utf-8"), salt.encode("ascii"), 60000).hex()
    return salt, h


class Core:
    def __init__(self, path):
        self.path = path
        self.local = threading.local()
        self.gen = 0          # 연결을 새로 맺어야 할 때 올림 (디스크 I/O 오류 복구용)
        self.safe = False     # True 면 WAL 대신 일반 저널(DELETE) 사용
        self.lock = threading.RLock()
        self.sessions = {}
        c = self.conn()
        c.executescript("""
        CREATE TABLE IF NOT EXISTS settings(k TEXT PRIMARY KEY, v TEXT);
        CREATE TABLE IF NOT EXISTS users(id INTEGER PRIMARY KEY AUTOINCREMENT, username TEXT UNIQUE, team TEXT DEFAULT '', name TEXT DEFAULT '',
            pos TEXT DEFAULT '', salt TEXT, pw TEXT, role TEXT DEFAULT 'user', must_change INTEGER DEFAULT 0, created TEXT);
        CREATE TABLE IF NOT EXISTS db_rows(id INTEGER PRIMARY KEY AUTOINCREMENT, bc TEXT, d TEXT);
        CREATE INDEX IF NOT EXISTS ix_db_bc ON db_rows(bc);
        CREATE TABLE IF NOT EXISTS master(bc TEXT PRIMARY KEY, name TEXT, spec TEXT, cost, price, first_saved TEXT, last_updated TEXT, cons,
            p1,p2,p3,p4,p5,p6,p7,p8,p9,p10);
        CREATE TABLE IF NOT EXISTS store(bc TEXT PRIMARY KEY, name TEXT, spec TEXT, cost, price, total_qty, last_qty, last_date TEXT, last_job TEXT, cnt, first_date TEXT);
        CREATE TABLE IF NOT EXISTS worklog(id INTEGER PRIMARY KEY AUTOINCREMENT, wkey TEXT, date TEXT, job TEXT, bc TEXT, name TEXT, spec TEXT, qty, cost, price, amount, worker TEXT);
        CREATE INDEX IF NOT EXISTS ix_log_key ON worklog(wkey);
        CREATE INDEX IF NOT EXISTS ix_log_date ON worklog(date);
        CREATE TABLE IF NOT EXISTS worklist(wkey TEXT PRIMARY KEY, date TEXT, job TEXT, kinds, total_qty, total_amt, rows, saved_at TEXT, team TEXT, name TEXT, pos TEXT, worker TEXT);
        CREATE TABLE IF NOT EXISTS scan_rows(id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER, bc TEXT, qty);
        CREATE INDEX IF NOT EXISTS ix_scan_u ON scan_rows(user_id);
        CREATE TABLE IF NOT EXISTS rp_meta(user_id INTEGER PRIMARY KEY, job TEXT DEFAULT '', date TEXT, col TEXT DEFAULT '', dir TEXT DEFAULT '할인', pct REAL DEFAULT 0, unit INTEGER DEFAULT 100, method TEXT DEFAULT '반올림', memo TEXT DEFAULT '');
        CREATE TABLE IF NOT EXISTS rp_items(id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER, bc TEXT, qty REAL DEFAULT 1, name TEXT, spec TEXT, base REAL, base_src TEXT DEFAULT '', price_manual REAL);
        CREATE INDEX IF NOT EXISTS ix_rp_items_u ON rp_items(user_id);
        CREATE TABLE IF NOT EXISTS rp_jobs(id INTEGER PRIMARY KEY AUTOINCREMENT, job TEXT, date TEXT, col TEXT, dir TEXT, pct REAL, unit INTEGER, method TEXT, memo TEXT, saved_at TEXT, owner INTEGER, owner_label TEXT, n INTEGER DEFAULT 0);
        CREATE TABLE IF NOT EXISTS rp_saved(id INTEGER PRIMARY KEY AUTOINCREMENT, jid INTEGER, bc TEXT, qty REAL, name TEXT, spec TEXT, base REAL, base_src TEXT, price_manual REAL);
        CREATE INDEX IF NOT EXISTS ix_rp_saved_j ON rp_saved(jid);
        CREATE TABLE IF NOT EXISTS audit(id INTEGER PRIMARY KEY AUTOINCREMENT, ts TEXT, uid INTEGER, username TEXT, label TEXT, ip TEXT, kind TEXT, action TEXT, detail TEXT);
        CREATE INDEX IF NOT EXISTS ix_audit_ts ON audit(ts);
        CREATE TABLE IF NOT EXISTS scan_meta(user_id INTEGER PRIMARY KEY, job TEXT, date TEXT, worker TEXT, mode TEXT);
        CREATE TABLE IF NOT EXISTS inv_sess(id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT, created TEXT, status TEXT DEFAULT 'open', creator TEXT);
        CREATE TABLE IF NOT EXISTS inv_scan(id INTEGER PRIMARY KEY AUTOINCREMENT, sid INTEGER, uid INTEGER, who TEXT, zone TEXT, bc TEXT, qty, ts TEXT);
        CREATE INDEX IF NOT EXISTS ix_inv_scan_s ON inv_scan(sid);
        CREATE TABLE IF NOT EXISTS rcv_sess(id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT, created TEXT, status TEXT DEFAULT 'open', creator TEXT, src TEXT DEFAULT '');
        CREATE TABLE IF NOT EXISTS rcv_exp(id INTEGER PRIMARY KEY AUTOINCREMENT, sid INTEGER, bc TEXT, name TEXT, cost REAL, qty REAL DEFAULT 0, ord INTEGER DEFAULT 0);
        CREATE INDEX IF NOT EXISTS ix_rcv_exp_s ON rcv_exp(sid);
        CREATE TABLE IF NOT EXISTS rcv_scan(id INTEGER PRIMARY KEY AUTOINCREMENT, sid INTEGER, uid INTEGER, who TEXT, bc TEXT, qty REAL, ts TEXT);
        CREATE INDEX IF NOT EXISTS ix_rcv_scan_s ON rcv_scan(sid);
        """)
        # 메모/해시태그 열 추가 (이전 버전 자료도 그대로 열림)
        for tbl in ("worklist", "scan_meta"):
            if "memo" not in [r[1] for r in c.execute("PRAGMA table_info(%s)" % tbl)]:
                c.execute("ALTER TABLE %s ADD COLUMN memo TEXT DEFAULT ''" % tbl)
        c.commit()
        c.commit()
        for k, v in DEFAULTS.items():
            c.execute("INSERT OR IGNORE INTO settings(k,v) VALUES(?,?)", (k, v))
        # v2.1.2: 2.0~2.1 에서 'DB만' 으로 고정됐던 조회 자료를 원래대로(DB 우선 → 백업) 되돌린다 (한 번만)
        if not c.execute("SELECT 1 FROM settings WHERE k='mode_restored'").fetchone():
            c.execute("UPDATE settings SET v=? WHERE k='lookup_mode'", (MODES[0],))
            c.execute("UPDATE scan_meta SET mode=?", (MODES[0],))
            c.execute("INSERT INTO settings(k,v) VALUES('mode_restored','1')")
            c.commit()
        if c.execute("SELECT COUNT(*) FROM users").fetchone()[0] == 0:
            salt, h = hash_pw("admin")
            c.execute("INSERT INTO users(username,name,salt,pw,role,must_change,created) VALUES('admin','관리자',?,?,'admin',1,?)", (salt, h, now()))
        c.commit()

    # ------------------------------------------------------------ connection / settings
    def conn(self):
        c = getattr(self.local, "c", None)
        if c is not None and getattr(self.local, "gen", 0) != self.gen:
            try:
                c.close()
            except Exception:
                pass
            c = None
        if c is None:
            c = sqlite3.connect(self.path, timeout=60)
            c.row_factory = sqlite3.Row
            self.local.gen = self.gen
            if self.safe or is_network_path(self.path) or "onedrive" in os.path.abspath(self.path).lower():
                # 네트워크 폴더(\\서버\공유, 매핑 드라이브)에서는 WAL 이 안전하지 않아 일반 저널 + 완전 동기 저장을 씁니다
                try:
                    c.execute("PRAGMA journal_mode=DELETE")
                except sqlite3.OperationalError:
                    pass
                c.execute("PRAGMA synchronous=FULL")
            else:
                c.execute("PRAGMA journal_mode=WAL")
                c.execute("PRAGMA synchronous=NORMAL")
            self.local.c = c
        return c

    # ------------------------------------------------------------ 접속·관리 기록 / 직전 자동 백업
    def audit_add(self, u, ip, kind, action, detail="", username=None):
        try:
            c = self.conn()
            uid = u["id"] if u else None
            uname = u["username"] if u else (username or "")
            label = self.label_of(u) if u else ""
            c.execute("INSERT INTO audit(ts,uid,username,label,ip,kind,action,detail) VALUES(?,?,?,?,?,?,?,?)",
                      (now() + time.strftime(":%S"), uid, uname, label, ip or "", kind, action, str(detail)[:500]))
            n = c.execute("SELECT COUNT(*) FROM audit").fetchone()[0]
            if n > 60000:
                c.execute("DELETE FROM audit WHERE id IN (SELECT id FROM audit ORDER BY id LIMIT ?)", (n - 50000,))
            c.commit()
        except Exception:
            pass   # 기록 실패가 작업을 막으면 안 된다

    def audit_list(self, kind="", kw="", d1="", d2="", limit=500):
        w, a = ["1=1"], []
        if kind:
            w.append("kind=?"); a.append(kind)
        if kw:
            like = "%" + kw.replace("%", "").replace("_", "") + "%"
            w.append("(username LIKE ? OR label LIKE ? OR action LIKE ? OR detail LIKE ? OR ip LIKE ?)"); a += [like] * 5
        if d1:
            w.append("ts>=?"); a.append(d1)
        if d2:
            w.append("ts<?"); a.append(d2 + " 99")
        c = self.conn()
        rows = c.execute("SELECT * FROM audit WHERE %s ORDER BY id DESC LIMIT ?" % " AND ".join(w), a + [max(10, min(int(limit), 2000))]).fetchall()
        total = c.execute("SELECT COUNT(*) FROM audit WHERE %s" % " AND ".join(w), a).fetchone()[0]
        return {"rows": [dict(r) for r in rows], "total": total}

    def safety_dir(self):
        return os.path.join(os.path.dirname(os.path.abspath(self.path)), "직전백업")

    def safety_backup(self, reason, keep=10):
        """위험한 작업(지우기·초기화·덮어쓰기) 직전에 자료 파일을 통째로 복사해 둔다. 최근 keep 개만 남김"""
        d = self.safety_dir()
        os.makedirs(d, exist_ok=True)
        name = "%s_%s.db" % (time.strftime("%Y%m%d_%H%M%S"), re.sub(r"[^0-9A-Za-z가-힣_]+", "", reason)[:30] or "backup")
        dest = os.path.join(d, name)
        self.conn().commit()
        self.backup_db_file(dest)
        files = sorted(f for f in os.listdir(d) if f.endswith(".db"))
        for f in files[:-keep]:
            try:
                os.remove(os.path.join(d, f))
            except OSError:
                pass
        return dest

    def safety_list(self):
        d = self.safety_dir()
        out = []
        if os.path.isdir(d):
            for f in sorted(os.listdir(d), reverse=True):
                if f.endswith(".db"):
                    p = os.path.join(d, f)
                    out.append({"name": f, "size": os.path.getsize(p)})
        return {"dir": d, "files": out}

    # ------------------------------------------------------------ 가격변경 (할인가·인상가 만들기)
    RP_UNITS = (1, 10, 50, 100, 500, 1000)
    RP_METHODS = ("반올림", "올림", "버림")

    @staticmethod
    def rp_calc(base, direction, pct, unit, method):
        """기준가 × (1 ∓ %) 를 단위(원)로 반올림/올림/버림. 기준가가 없으면 None"""
        from decimal import Decimal, ROUND_HALF_UP, ROUND_CEILING, ROUND_FLOOR
        if base is None:
            return None
        b = Decimal(str(base))
        p = Decimal(str(pct or 0))
        f = (Decimal(100) - p) / Decimal(100) if direction == "할인" else (Decimal(100) + p) / Decimal(100)
        x = b * f
        u = Decimal(int(unit or 1))
        mode = {"반올림": ROUND_HALF_UP, "올림": ROUND_CEILING, "버림": ROUND_FLOOR}.get(method, ROUND_HALF_UP)
        v = (x / u).quantize(Decimal(1), rounding=mode) * u
        if v < 0:
            v = Decimal(0)
        return float(v) if v != v.to_integral_value() else int(v)

    def rp_cols(self):
        """기준으로 고를 수 있는 열: DB 의 모든 열(바코드 제외) + DB 에 없는 DB_백업 가격 항목"""
        cols = self.db_cols()
        bc = self.col_map()[0]["bc"]
        out = [c for i, c in enumerate(cols) if i != bc]
        have = {norm(c) for c in out}
        for extra in ["입고단가", "판매가", "소비자가"] + ["판매가%d" % i for i in range(1, 11)]:
            if norm(extra) not in have:
                out.append(extra)
        return {"db": [c for i, c in enumerate(cols) if i != bc], "extra": out[len([c for i, c in enumerate(cols) if i != bc]):]}

    def rp_meta(self, u):
        c = self.conn()
        r = c.execute("SELECT * FROM rp_meta WHERE user_id=?", (u["id"],)).fetchone()
        if not r:
            pk = self.get("price_kind")
            c.execute("INSERT INTO rp_meta(user_id,date,col) VALUES(?,?,?)", (u["id"], today(), pk if pk in self.db_cols() else ""))
            c.commit()
            r = c.execute("SELECT * FROM rp_meta WHERE user_id=?", (u["id"],)).fetchone()
        if r["date"] != today():
            c.execute("UPDATE rp_meta SET date=? WHERE user_id=?", (today(), u["id"]))
            c.commit()
            r = c.execute("SELECT * FROM rp_meta WHERE user_id=?", (u["id"],)).fetchone()
        return dict(r)

    def _rp_base(self, bc, col):
        """-> (name, spec, base, src). DB 의 선택한 열 값, 없으면 DB_백업의 같은 이름 항목"""
        out = {"found": False, "name": "", "spec": "", "base": None, "src": ""}
        mode = self.get("lookup_mode")
        cm, cols = self.col_map()
        info = self.db_find(bc, cm) if mode != MODES[2] else None
        if info:
            out.update(found=True, name=info["name"] or "", spec=info["spec"] or "", src="DB")
            j = next((i for i, c in enumerate(cols) if norm(c) == norm(col)), -1)
            v = info["row"][j] if 0 <= j < len(info["row"]) else None
            if v not in (None, "") and is_num(v):
                out["base"] = to_num(v)
        if out["base"] is None and mode != MODES[1]:
            m = self.master_find(bc)
            if m:
                if not out["found"]:
                    out.update(found=True, name=m["name"] or "", spec=m["spec"] or "", src="백업")
                mm = re.fullmatch(r"판매가\s*(\d{1,2})", (col or "").strip())
                key = {"입고단가": "cost", "판매가": "price", "소비자가": "cons"}.get(col) or ("p" + mm.group(1) if mm and 1 <= int(mm.group(1)) <= 10 else "")
                v = m.get(key) if key else None
                if v not in (None, "") and is_num(v):
                    out["base"] = to_num(v)
                    out["src"] = out["src"] or "백업"
        return out

    def rp_add(self, u, bc, qty=None):
        bc = (bc or "").strip()
        if not bc:
            raise AppError("바코드를 입력하세요.")
        q = 1.0
        if qty not in (None, ""):
            if not is_num(qty):
                raise AppError("수량은 숫자로 입력하세요.")
            q = to_num(qty)
        m = self.rp_meta(u)
        b = self._rp_base(bc, m["col"])
        c = self.conn()
        with self.lock:
            old = c.execute("SELECT id,qty FROM rp_items WHERE user_id=? AND bc=?", (u["id"], bc)).fetchone()
            if old:
                c.execute("UPDATE rp_items SET qty=? WHERE id=?", (old["qty"] + q, old["id"]))
            else:
                c.execute("INSERT INTO rp_items(user_id,bc,qty,name,spec,base,base_src) VALUES(?,?,?,?,?,?,?)", (u["id"], bc, q, b["name"], b["spec"], b["base"], b["src"]))
            c.commit()
        return {"bc": bc, "found": b["found"], "name": b["name"], "base": b["base"], "digit_bad": self.check_digits(bc), "again": bool(old)}

    def rp_refresh(self, u):
        """선택한 기준 열로 DB 값을 다시 읽음 (수기로 넣은 기준가는 그대로 둠)"""
        m = self.rp_meta(u)
        c = self.conn()
        for r in c.execute("SELECT id,bc,base_src FROM rp_items WHERE user_id=?", (u["id"],)).fetchall():
            if r["base_src"] == "수기":
                continue
            b = self._rp_base(r["bc"], m["col"])
            c.execute("UPDATE rp_items SET name=?, spec=?, base=?, base_src=? WHERE id=?", (b["name"], b["spec"], b["base"], b["src"], r["id"]))
        c.commit()

    def rp_set_meta(self, u, d):
        m = self.rp_meta(u)
        c = self.conn()
        up = {}
        if "job" in d:
            up["job"] = str(d["job"]).strip()[:80]
        if "memo" in d:
            up["memo"] = str(d["memo"]).strip()[:200]
        if "dir" in d:
            if d["dir"] not in ("할인", "인상"):
                raise AppError("할인 또는 인상을 고르세요.")
            up["dir"] = d["dir"]
        if "pct" in d:
            v = str(d["pct"]).strip().replace("%", "")
            if v == "":
                v = "0"
            if not is_num(v) or to_num(v) < 0 or to_num(v) > 1000:
                raise AppError("퍼센트(%)는 0 이상의 숫자로 입력하세요.")
            up["pct"] = to_num(v)
        if "unit" in d:
            if int(d["unit"]) not in self.RP_UNITS:
                raise AppError("올림·반올림 단위는 %s 중에서 고르세요." % ", ".join(map(str, self.RP_UNITS)))
            up["unit"] = int(d["unit"])
        if "method" in d:
            if d["method"] not in self.RP_METHODS:
                raise AppError("반올림·올림·버림 중에서 고르세요.")
            up["method"] = d["method"]
        col_changed = False
        if "col" in d and str(d["col"]) != m["col"]:
            up["col"] = str(d["col"]).strip()
            col_changed = True
        if up:
            c.execute("UPDATE rp_meta SET %s WHERE user_id=?" % ",".join("%s=?" % k for k in up), list(up.values()) + [u["id"]])
            c.commit()
        if col_changed:
            self.rp_refresh(u)
        return self.rp_meta(u)

    def rp_view(self, u):
        m = self.rp_meta(u)
        rows = []
        n_missing = 0
        qty = amt = 0
        for i, r in enumerate(self.conn().execute("SELECT * FROM rp_items WHERE user_id=? ORDER BY id", (u["id"],)).fetchall(), 1):
            auto = self.rp_calc(r["base"], m["dir"], m["pct"], m["unit"], m["method"])
            price = r["price_manual"] if r["price_manual"] is not None else auto
            if price is None:
                n_missing += 1
            else:
                amt += price * (r["qty"] or 0)
            qty += r["qty"] or 0
            rows.append({"id": r["id"], "no": i, "bc": r["bc"], "name": r["name"], "spec": r["spec"], "qty": r["qty"], "base": r["base"], "base_src": r["base_src"],
                         "auto": auto, "manual": r["price_manual"], "price": price})
        return {"meta": m, "rows": rows, "n": len(rows), "qty": qty, "missing": n_missing, "amount": amt, "cols": self.rp_cols(), "units": list(self.RP_UNITS), "methods": list(self.RP_METHODS)}

    def rp_update(self, u, rid, field, value):
        c = self.conn()
        r = c.execute("SELECT * FROM rp_items WHERE id=? AND user_id=?", (rid, u["id"])).fetchone()
        if not r:
            raise AppError("줄을 찾을 수 없습니다.")
        v = str(value if value is not None else "").strip().replace(",", "")
        if field == "qty":
            if v == "" or not is_num(v):
                raise AppError("수량은 숫자로 입력하세요.")
            c.execute("UPDATE rp_items SET qty=? WHERE id=?", (to_num(v), rid))
        elif field == "base":
            if v == "":       # 비우면 DB 값으로 되돌림
                b = self._rp_base(r["bc"], self.rp_meta(u)["col"])
                c.execute("UPDATE rp_items SET base=?, base_src=? WHERE id=?", (b["base"], b["src"], rid))
            else:
                if not is_num(v) or to_num(v) < 0:
                    raise AppError("기준가는 0 이상의 숫자로 입력하세요.")
                c.execute("UPDATE rp_items SET base=?, base_src='수기' WHERE id=?", (to_num(v), rid))
        elif field == "price":
            if v == "":
                c.execute("UPDATE rp_items SET price_manual=NULL WHERE id=?", (rid,))
            else:
                if not is_num(v) or to_num(v) < 0:
                    raise AppError("변경가는 0 이상의 숫자로 입력하세요.")
                c.execute("UPDATE rp_items SET price_manual=? WHERE id=?", (to_num(v), rid))
        else:
            raise AppError("고칠 수 없는 항목입니다.")
        c.commit()
        return {"ok": True}

    def rp_delete(self, u, rid):
        self.conn().execute("DELETE FROM rp_items WHERE id=? AND user_id=?", (rid, u["id"]))
        self.conn().commit()

    def rp_delete_last(self, u):
        c = self.conn()
        r = c.execute("SELECT id,bc,name FROM rp_items WHERE user_id=? ORDER BY id DESC LIMIT 1", (u["id"],)).fetchone()
        if not r:
            return {"found": False}
        c.execute("DELETE FROM rp_items WHERE id=?", (r["id"],))
        c.commit()
        return {"found": True, "bc": r["bc"], "name": r["name"]}

    def rp_clear(self, u):
        c = self.conn()
        c.execute("DELETE FROM rp_items WHERE user_id=?", (u["id"],))
        c.execute("UPDATE rp_meta SET job='', memo='' WHERE user_id=?", (u["id"],))
        c.commit()

    def rp_import_xlsx(self, u, src, sheet=None, mode="append"):
        wb = xlsxio.Workbook(src)
        try:
            names = wb.sheet_names()
            order = ([sheet] if sheet in names else []) + [n for n in names if n != sheet]
            got = []
            for nm in order:
                got = self._scan_from_sheet(wb, nm)
                if got:
                    break
        finally:
            wb.close()
        if not got:
            raise AppError("가져올 바코드가 없습니다. ('바코드' 제목 칸 아래에 바코드가 있어야 합니다. 수량 칸은 있어도 되고 없어도 됩니다)")
        if mode == "replace":
            self.conn().execute("DELETE FROM rp_items WHERE user_id=?", (u["id"],))
            self.conn().commit()
        for b, q in got["rows"]:
            self.rp_add(u, b, None if q is None else q)
        return {"n": len(got["rows"]), "sheet": got["sheet"]}

    def rp_save(self, u):
        m = self.rp_meta(u)
        if not m["job"]:
            raise AppError("작업명을 먼저 입력하세요.")
        c = self.conn()
        items = c.execute("SELECT * FROM rp_items WHERE user_id=? ORDER BY id", (u["id"],)).fetchall()
        if not items:
            raise AppError("저장할 상품이 없습니다. 먼저 바코드를 스캔하거나 파일에서 가져오세요.")
        with self.lock:
            old = c.execute("SELECT id FROM rp_jobs WHERE job=? AND date=?", (m["job"], m["date"])).fetchone()
            if old:
                c.execute("DELETE FROM rp_saved WHERE jid=?", (old["id"],))
                c.execute("DELETE FROM rp_jobs WHERE id=?", (old["id"],))
            cur = c.execute("INSERT INTO rp_jobs(job,date,col,dir,pct,unit,method,memo,saved_at,owner,owner_label,n) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
                            (m["job"], m["date"], m["col"], m["dir"], m["pct"], m["unit"], m["method"], m["memo"], now(), u["id"], self.label_of(u), len(items)))
            jid = cur.lastrowid
            c.executemany("INSERT INTO rp_saved(jid,bc,qty,name,spec,base,base_src,price_manual) VALUES(?,?,?,?,?,?,?,?)",
                          [(jid, r["bc"], r["qty"], r["name"], r["spec"], r["base"], r["base_src"], r["price_manual"]) for r in items])
            c.commit()
        return {"id": jid, "replaced": bool(old), "n": len(items)}

    def rp_jobs(self, kw=""):
        w, a = "", []
        if kw:
            w = " WHERE job LIKE ? OR memo LIKE ?"
            a = ["%" + kw.replace("%", "") + "%"] * 2
        return [dict(r) for r in self.conn().execute("SELECT * FROM rp_jobs%s ORDER BY date DESC, id DESC" % w, a)]

    def rp_load(self, u, jid):
        c = self.conn()
        j = c.execute("SELECT * FROM rp_jobs WHERE id=?", (jid,)).fetchone()
        if not j:
            raise AppError("저장된 작업을 찾을 수 없습니다.")
        self.rp_meta(u)
        with self.lock:
            c.execute("UPDATE rp_meta SET job=?, col=?, dir=?, pct=?, unit=?, method=?, memo=? WHERE user_id=?",
                      (j["job"], j["col"], j["dir"], j["pct"], j["unit"], j["method"], j["memo"] or "", u["id"]))
            c.execute("DELETE FROM rp_items WHERE user_id=?", (u["id"],))
            c.execute("INSERT INTO rp_items(user_id,bc,qty,name,spec,base,base_src,price_manual) SELECT ?,bc,qty,name,spec,base,base_src,price_manual FROM rp_saved WHERE jid=? ORDER BY id", (u["id"], jid))
            c.commit()
        return {"job": j["job"], "n": j["n"]}

    def rp_job_delete(self, u, jid):
        c = self.conn()
        j = c.execute("SELECT * FROM rp_jobs WHERE id=?", (jid,)).fetchone()
        if not j:
            return
        if u["role"] != "admin" and j["owner"] != u["id"]:
            raise AppError("다른 사람이 저장한 작업은 관리자 또는 저장한 본인만 지울 수 있습니다.", 403)
        c.execute("DELETE FROM rp_saved WHERE jid=?", (jid,))
        c.execute("DELETE FROM rp_jobs WHERE id=?", (jid,))
        c.commit()

    def rp_export(self, u, fmt="xlsx"):
        v = self.rp_view(u)
        m = v["meta"]
        if not v["rows"]:
            raise AppError("내보낼 내용이 없습니다. 먼저 바코드를 스캔해 주세요.")
        label = "할인가" if m["dir"] == "할인" else "인상가"
        hdr = ["바코드", "상품명", "규격", "기준가(%s)" % (m["col"] or "수기"), "%s율(%%)" % m["dir"], label, "수량"]
        ni = lambda x: int(x) if isinstance(x, float) and x == int(x) else x
        body = [[r["bc"], r["name"], r["spec"], ni(r["base"]), ni(m["pct"]), ni(r["price"]), ni(r["qty"])] for r in v["rows"]]
        job = self.clean_name(m["job"]) or "가격변경"
        fn = "%s_%s.%s" % (job, m["date"].replace("-", ""), "csv" if fmt == "csv" else "xlsx")
        if fmt == "csv":
            import csv
            bio = io.StringIO()
            w = csv.writer(bio, lineterminator="\r\n")
            w.writerow(hdr)
            for row in body:
                w.writerow(["" if x is None else x for x in row])
            return fn, ("\ufeff" + bio.getvalue()).encode("utf-8")
        widths = [18, 28, 14, 14, 10, 14, 8]
        return fn, xlsxio.build_xlsx([{"name": "가격변경", "rows": [hdr] + body, "widths": widths, "text_cols": [0], "header_rows": 1}])

    def recover_io(self):
        """'disk I/O error' 가 나면: 일반 저널 방식으로 바꾸고 모든 연결을 새로 맺게 한다"""
        self.safe = True
        self.gen += 1

    def get(self, k):
        r = self.conn().execute("SELECT v FROM settings WHERE k=?", (k,)).fetchone()
        return r[0] if r else DEFAULTS.get(k, "")

    def put(self, k, v):
        self.conn().execute("INSERT INTO settings(k,v) VALUES(?,?) ON CONFLICT(k) DO UPDATE SET v=excluded.v", (k, str(v)))
        self.conn().commit()

    def settings(self):
        out = {}
        for k in DEFAULTS:
            out[k] = self.get(k)
        out["db_cols"] = json.loads(out["db_cols"] or "[]")
        out["view_cols"] = self.view_cols()
        out["export_cols"] = json.loads(out["export_cols"] or "[]")
        return out

    def save_settings(self, d):
        for k in ("app_title", "digits", "defqty", "store_mode", "sound", "price_kind", "lookup_mode",
                  "map_bc", "map_name", "map_spec", "map_cost", "map_price", "map_qty", "dup_col", "dup_order", "dup_tie", "skin"):
            if k in d:
                v = str(d[k]).strip()
                if k == "digits":
                    if not v.isdigit():
                        raise AppError("기준 자리수는 숫자(0 = 검사 안 함)로 입력하세요.")
                if k == "defqty":
                    if not is_num(v) or to_num(v) <= 0:
                        raise AppError("기본 수량은 0보다 큰 숫자여야 합니다.")
                if k == "dup_tie" and v not in ("첫 행", "마지막 행"):
                    raise AppError("같은 순위일 때 사용할 줄이 올바르지 않습니다.")
                if k == "app_title" and not v:
                    raise AppError("프로그램 이름을 비워 둘 수 없습니다.")
                if k == "store_mode" and v not in ("누적", "덮어쓰기"):
                    raise AppError("보관함 수량 반영 방식이 올바르지 않습니다.")
                if k == "price_kind":
                    if not v:
                        continue
                    if v not in self.db_cols() and v not in ("판매가", "입고단가") + tuple(PRICE_NAMES):
                        raise AppError("가격조회에 표시할 필드가 DB 필드에 없습니다: %s" % v)
                self.put(k, v)

    # ------------------------------------------------------------ users / auth
    def label_of(self, u):
        name = (u["name"] or u["username"]).strip()
        tp = "/".join(x for x in ((u["team"] or "").strip(), (u["pos"] or "").strip()) if x)
        return "%s (%s)" % (name, tp) if tp else name

    def user_public(self, u):
        return {"id": u["id"], "username": u["username"], "team": u["team"], "name": u["name"], "pos": u["pos"],
                "role": u["role"], "must_change": bool(u["must_change"]), "label": self.label_of(u)}

    def login(self, username, password):
        u = self.conn().execute("SELECT * FROM users WHERE username=?", (username.strip(),)).fetchone()
        if not u:
            raise AppError("아이디 또는 비밀번호가 맞지 않습니다.", 401)
        _, h = hash_pw(password, u["salt"])
        if not secrets.compare_digest(h, u["pw"]):
            raise AppError("아이디 또는 비밀번호가 맞지 않습니다.", 401)
        tok = secrets.token_hex(16)
        self.sessions[tok] = u["id"]
        return tok, self.user_public(u)

    def user_by_token(self, tok):
        uid = self.sessions.get(tok or "")
        if not uid:
            return None
        u = self.conn().execute("SELECT * FROM users WHERE id=?", (uid,)).fetchone()
        return u

    def logout(self, tok):
        self.sessions.pop(tok or "", None)

    def change_password(self, u, old, new, force=False):
        if len(new) < 4:
            raise AppError("비밀번호는 4자 이상으로 정하세요.")
        _, h = hash_pw(old, u["salt"])
        if not secrets.compare_digest(h, u["pw"]):
            raise AppError("현재 비밀번호가 맞지 않습니다.")
        salt, h = hash_pw(new)
        self.conn().execute("UPDATE users SET salt=?, pw=?, must_change=0 WHERE id=?", (salt, h, u["id"]))
        self.conn().commit()

    def verify_pw(self, u, pw):
        _, h = hash_pw(pw or "", u["salt"])
        return secrets.compare_digest(h, u["pw"])

    def users_list(self):
        return [self.user_public(u) for u in self.conn().execute("SELECT * FROM users ORDER BY role='admin' DESC, id")]

    def user_save(self, d):
        c = self.conn()
        username = str(d.get("username", "")).strip()
        role = "admin" if d.get("role") == "admin" else "user"
        if not re.fullmatch(r"[A-Za-z0-9_.\-]{2,30}", username):
            raise AppError("아이디는 영문·숫자·_ . - 2~30자로 입력하세요.")
        fields = (str(d.get("team", "")).strip(), str(d.get("name", "")).strip(), str(d.get("pos", "")).strip())
        pw = str(d.get("password", ""))
        uid = d.get("id")
        if uid:
            u = c.execute("SELECT * FROM users WHERE id=?", (uid,)).fetchone()
            if not u:
                raise AppError("계정을 찾을 수 없습니다.")
            if u["role"] == "admin" and role != "admin":
                if c.execute("SELECT COUNT(*) FROM users WHERE role='admin'").fetchone()[0] <= 1:
                    raise AppError("관리자 계정이 최소 1개는 있어야 합니다.")
            dup = c.execute("SELECT id FROM users WHERE username=? AND id<>?", (username, uid)).fetchone()
            if dup:
                raise AppError("이미 있는 아이디입니다.")
            c.execute("UPDATE users SET username=?, team=?, name=?, pos=?, role=? WHERE id=?", (username,) + fields + (role, uid))
            if pw:
                if len(pw) < 4:
                    raise AppError("비밀번호는 4자 이상으로 정하세요.")
                salt, h = hash_pw(pw)
                c.execute("UPDATE users SET salt=?, pw=?, must_change=1 WHERE id=?", (salt, h, uid))
        else:
            if c.execute("SELECT id FROM users WHERE username=?", (username,)).fetchone():
                raise AppError("이미 있는 아이디입니다.")
            if len(pw) < 4:
                raise AppError("비밀번호는 4자 이상으로 정하세요.")
            salt, h = hash_pw(pw)
            c.execute("INSERT INTO users(username,team,name,pos,salt,pw,role,must_change,created) VALUES(?,?,?,?,?,?,?,1,?)",
                      (username,) + fields + (salt, h, role, now()))
        c.commit()

    def user_delete(self, uid, me):
        c = self.conn()
        u = c.execute("SELECT * FROM users WHERE id=?", (uid,)).fetchone()
        if not u:
            raise AppError("계정을 찾을 수 없습니다.")
        if u["id"] == me["id"]:
            raise AppError("지금 로그인한 계정은 삭제할 수 없습니다.")
        if u["role"] == "admin" and c.execute("SELECT COUNT(*) FROM users WHERE role='admin'").fetchone()[0] <= 1:
            raise AppError("관리자 계정이 최소 1개는 있어야 합니다.")
        c.execute("DELETE FROM users WHERE id=?", (uid,))
        c.execute("DELETE FROM scan_rows WHERE user_id=?", (uid,))
        c.execute("DELETE FROM scan_meta WHERE user_id=?", (uid,))
        c.commit()
        for t in [t for t, i in self.sessions.items() if i == uid]:
            self.sessions.pop(t, None)

    def workers(self, u=None):
        """작업자 목록: 관리자는 전체, 일반 직원은 본인 것만"""
        if u is not None and u["role"] != "admin":
            return [self.label_of(u)]
        return [self.label_of(x) for x in self.conn().execute("SELECT * FROM users ORDER BY id")]

    # ------------------------------------------------------------ DB mapping / lookup
    def db_cols(self):
        return json.loads(self.get("db_cols") or "[]")

    def col_map(self):
        cols = self.db_cols()
        nm = {norm(c): i for i, c in enumerate(cols)}
        m = {}
        for key in ("bc", "name", "spec", "cost", "price", "qty"):
            want = norm(self.get("map_" + key))
            m[key] = nm.get(want, -1)
        return m, cols

    # ---- 같은 바코드가 DB에 여러 줄 (낱개/묶음 등) 있을 때 어느 줄을 쓸지
    def dup_rule(self):
        cols = self.col_map()[1]
        col = self.get("dup_col")
        idx = next((i for i, c in enumerate(cols) if norm(c) == norm(col)), -1) if col else -1
        order = [norm(x) for x in re.split(r"[,\n，/]+", self.get("dup_order") or "") if x.strip()]
        return idx, order, self.get("dup_tie") == "마지막 행"

    @staticmethod
    def dup_key(rule, rid, d):
        idx, order, last = rule
        rank = len(order)
        if 0 <= idx < len(d):
            v = norm(cell_text(d[idx]))
            if v in order:
                rank = order.index(v)
        return (rank, -rid if last else rid)

    def dup_skip_ids(self):
        """ids of DB rows that are NOT used because the same barcode has a preferred row"""
        c = self.conn()
        rule = self.dup_rule()
        skip = set()
        for (bc,) in c.execute("SELECT bc FROM db_rows GROUP BY bc HAVING COUNT(*)>1").fetchall():
            rows = [(rid, json.loads(d)) for rid, d in c.execute("SELECT id,d FROM db_rows WHERE bc=?", (bc,))]
            best = min(rows, key=lambda x: self.dup_key(rule, x[0], x[1]))[0]
            skip.update(rid for rid, _ in rows if rid != best)
        return skip

    def dup_info(self, limit=60):
        c = self.conn()
        cm, cols = self.col_map()
        rule = self.dup_rule()
        groups = c.execute("SELECT COUNT(*) FROM (SELECT bc FROM db_rows GROUP BY bc HAVING COUNT(*)>1)").fetchone()[0]
        extra = c.execute("SELECT COALESCE(SUM(n-1),0) FROM (SELECT COUNT(*) n FROM db_rows GROUP BY bc HAVING n>1)").fetchone()[0]
        ex = []
        for (bc,) in c.execute("SELECT bc FROM db_rows GROUP BY bc HAVING COUNT(*)>1 ORDER BY MIN(id) LIMIT ?", (limit,)).fetchall():
            rows = [(rid, json.loads(d)) for rid, d in c.execute("SELECT id,d FROM db_rows WHERE bc=? ORDER BY id", (bc,))]
            best = min(rows, key=lambda x: self.dup_key(rule, x[0], x[1]))[0]
            items = []
            for rid, d in rows:
                def g(k):
                    i = cm[k]
                    return d[i] if 0 <= i < len(d) else None
                items.append({"unit": cell_text(d[rule[0]]) if 0 <= rule[0] < len(d) else "", "name": cell_text(g("name")), "spec": cell_text(g("spec")),
                              "price": g("price"), "qty": g("qty"), "used": rid == best})
            ex.append({"bc": bc, "items": items})
        return {"groups": groups, "extra": extra, "examples": ex, "col": cols[rule[0]] if 0 <= rule[0] < len(cols) else ""}

    def db_find(self, bc, cmap=None):
        """the DB row to use for this barcode (duplicates: by the priority rule) -> dict or None"""
        cm = cmap or self.col_map()[0]
        rows = self.conn().execute("SELECT id,d FROM db_rows WHERE bc=? ORDER BY id", (bc,)).fetchall()
        if not rows:
            return None
        if len(rows) == 1:
            rid, raw = rows[0]
            d = json.loads(raw)
        else:
            rule = self.dup_rule()
            rid, d = min(((r[0], json.loads(r[1])) for r in rows), key=lambda x: self.dup_key(rule, x[0], x[1]))

        def g(k):
            i = cm[k]
            return d[i] if 0 <= i < len(d) else None
        return {"name": cell_text(g("name")), "spec": cell_text(g("spec")), "cost": g("cost"), "price": g("price"), "qty": g("qty"), "row": d, "dups": len(rows)}

    def master_find(self, bc):
        r = self.conn().execute("SELECT * FROM master WHERE bc=?", (bc,)).fetchone()
        return dict(r) if r else None

    def lookup(self, bc, mode=None, cmap=None):
        """-> dict(found, src, name, spec, cost, price, qty)"""
        mode = mode or self.get("lookup_mode")
        res = {"found": False, "src": "", "name": "", "spec": "", "cost": None, "price": None, "qty": None, "row": None}
        if mode in (MODES[0], MODES[1]):
            r = self.db_find(bc, cmap)
            if r:
                res.update(found=True, src="DB", name=r["name"], spec=r["spec"], cost=r["cost"], price=r["price"], qty=r["qty"], row=r["row"])
                return res
        if mode in (MODES[0], MODES[2]):
            r = self.master_find(bc)
            if r:
                res.update(found=True, src="백업", name=r["name"] or "", spec=r["spec"] or "", cost=r["cost"], price=r["price"])
                return res
        return res

    # ------------------------------------------------------------ 재고조사 (여러 사람이 각자 다른 곳에서 스캔 -> 하나로 합산)
    def inv_sessions(self):
        c = self.conn()
        out = []
        for r in c.execute("SELECT * FROM inv_sess ORDER BY (status='open') DESC, id DESC"):
            a = c.execute("SELECT COUNT(*), COUNT(DISTINCT bc), COALESCE(SUM(qty),0), COUNT(DISTINCT uid) FROM inv_scan WHERE sid=?", (r["id"],)).fetchone()
            out.append({"id": r["id"], "name": r["name"], "created": r["created"], "status": r["status"], "creator": r["creator"],
                        "n": a[0], "kinds": a[1], "qty": a[2], "workers": a[3]})
        return out

    def inv_create(self, u, name):
        name = (name or "").strip()
        if not name:
            raise AppError("재고조사 이름을 입력하세요. (예: 2026-12 정기 재고조사)")
        c = self.conn()
        cur = c.execute("INSERT INTO inv_sess(name,created,status,creator) VALUES(?,?,?,?)", (name, now(), "open", self.label_of(u)))
        c.commit()
        return {"id": cur.lastrowid}

    def inv_status(self, sid, status):
        if status not in ("open", "closed"):
            raise AppError("잘못된 상태입니다.")
        self.conn().execute("UPDATE inv_sess SET status=? WHERE id=?", (status, sid))
        self.conn().commit()

    def inv_delete(self, sid):
        c = self.conn()
        c.execute("DELETE FROM inv_scan WHERE sid=?", (sid,))
        c.execute("DELETE FROM inv_sess WHERE id=?", (sid,))
        c.commit()

    def _inv_sess(self, sid):
        r = self.conn().execute("SELECT * FROM inv_sess WHERE id=?", (sid,)).fetchone()
        if not r:
            raise AppError("재고조사를 찾지 못했습니다. 목록을 새로 고치세요.")
        return r

    def inv_scan(self, u, sid, zone, bc, qty):
        s = self._inv_sess(sid)
        if s["status"] != "open":
            raise AppError("마감된 재고조사입니다. (관리자가 다시 열어야 스캔할 수 있습니다)")
        bc = (bc or "").strip()
        if not bc:
            raise AppError("바코드를 입력하세요.")
        if qty in (None, ""):
            q = to_num(self.get("defqty"), 1)
        else:
            if not is_num(qty):
                raise AppError("수량은 숫자로 입력하세요.")
            q = to_num(qty)
        c = self.conn()
        c.execute("INSERT INTO inv_scan(sid,uid,who,zone,bc,qty,ts) VALUES(?,?,?,?,?,?,?)", (sid, u["id"], self.label_of(u), (zone or "").strip(), bc, q, now()))
        c.commit()
        info = self.lookup(bc)
        mine = c.execute("SELECT COUNT(*), COALESCE(SUM(qty),0) FROM inv_scan WHERE sid=? AND bc=? AND uid=?", (sid, bc, u["id"])).fetchone()
        allp = c.execute("SELECT COUNT(*), COALESCE(SUM(qty),0) FROM inv_scan WHERE sid=? AND bc=?", (sid, bc)).fetchone()
        return {"bc": bc, "digit_bad": self.check_digits(bc), "found": info["found"], "name": info["name"],
                "my_count": mine[0], "my_total": mine[1], "all_count": allp[0], "all_total": allp[1]}

    def inv_delete_last(self, u, sid):
        """내가 이 재고조사에서 가장 마지막에 스캔한 한 줄 지우기"""
        s = self._inv_sess(sid)
        if s["status"] != "open":
            raise AppError("마감된 재고조사입니다.")
        c = self.conn()
        r = c.execute("SELECT id,bc,qty FROM inv_scan WHERE sid=? AND uid=? ORDER BY id DESC LIMIT 1", (sid, u["id"])).fetchone()
        if not r:
            return {"found": False}
        c.execute("DELETE FROM inv_scan WHERE id=?", (r["id"],))
        c.commit()
        info = self.lookup(r["bc"])
        return {"found": True, "bc": r["bc"], "name": info["name"], "qty": r["qty"]}

    def inv_delete_scan(self, u, rid):
        c = self.conn()
        r = c.execute("SELECT s.uid, t.status FROM inv_scan s JOIN inv_sess t ON t.id=s.sid WHERE s.id=?", (rid,)).fetchone()
        if not r:
            return
        if r["uid"] != u["id"] and u["role"] != "admin":
            raise AppError("다른 사람이 스캔한 내용은 관리자만 지울 수 있습니다.", 403)
        if r["status"] != "open" and u["role"] != "admin":
            raise AppError("마감된 재고조사입니다.")
        c.execute("DELETE FROM inv_scan WHERE id=?", (rid,))
        c.commit()

    def inv_ver(self, sid):
        r = self.conn().execute("SELECT COUNT(*), COALESCE(MAX(id),0), COALESCE(SUM(qty),0) FROM inv_scan WHERE sid=?", (sid,)).fetchone()
        s = self.conn().execute("SELECT status FROM inv_sess WHERE id=?", (sid,)).fetchone()
        return {"ver": "%s|%s|%s|%s" % (r[0], r[1], r[2], s["status"] if s else "gone")}

    def _inv_agg(self, sid):
        """상품별 합계 (모든 작업자·구역 합산)"""
        c = self.conn()
        cm = self.col_map()[0]
        vcols, vidx = self._view_idx()
        zs, ws = {}, {}
        for bc, z, w, q in c.execute("SELECT bc, zone, who, SUM(qty) FROM inv_scan WHERE sid=? GROUP BY bc, zone, who", (sid,)):
            zs.setdefault(bc, {}); zs[bc][z or "(구역없음)"] = zs[bc].get(z or "(구역없음)", 0) + q
            ws.setdefault(bc, {}); ws[bc][w] = ws[bc].get(w, 0) + q
        rows = []
        for bc, q, n, last in c.execute("SELECT bc, SUM(qty), COUNT(*), MAX(id) FROM inv_scan WHERE sid=? GROUP BY bc ORDER BY MAX(id) DESC", (sid,)):
            info = self.db_find(bc, cm)
            found = bool(info)
            lk = None if info else self.lookup(bc)
            if lk and lk["found"]:
                found = True
            dbq = info["qty"] if info else None
            dbq = to_num(dbq, None) if is_num(dbq) else None
            diff = (q - dbq) if dbq is not None else None
            r = {"bc": bc, "qty": q, "n": n, "last": last, "found": found, "name": info["name"] if info else (lk["name"] if lk else ""), "dbqty": dbq, "diff": diff,
                 "status": ("정상" if found else "자료없음"), "row": info["row"] if info else None,
                 "zones": ", ".join("%s:%s" % (k, fmtnum(v)) for k, v in zs.get(bc, {}).items()),
                 "workers": ", ".join("%s:%s" % (k, fmtnum(v)) for k, v in ws.get(bc, {}).items())}
            rows.append(r)
        return rows, vcols, vidx

    def inv_view(self, u, sid, limit=1000):
        s = self._inv_sess(sid)
        c = self.conn()
        rows, vcols, vidx = self._inv_agg(sid)
        out = []
        for i, r in enumerate(rows[:limit], 1):
            out.append({"bc": r["bc"], "name": r["name"], "x": self._vals(r["row"], vidx), "qty": r["qty"], "n": r["n"], "dbqty": r["dbqty"], "diff": r["diff"],
                        "status": r["status"], "zones": r["zones"], "workers": r["workers"]})
        workers = [{"who": w, "n": n, "qty": q, "kinds": k, "last": l, "zones": z or ""} for w, n, q, k, l, z in c.execute(
            "SELECT who, COUNT(*), SUM(qty), COUNT(DISTINCT bc), MAX(ts), GROUP_CONCAT(DISTINCT NULLIF(zone,'')) FROM inv_scan WHERE sid=? GROUP BY uid ORDER BY MAX(id) DESC", (sid,))]
        recent = [{"id": r["id"], "ts": r["ts"][11:], "who": r["who"], "zone": r["zone"], "bc": r["bc"], "qty": r["qty"], "mine": r["uid"] == u["id"],
                   "name": (self.db_find(r["bc"]) or {}).get("name", "")} for r in c.execute("SELECT * FROM inv_scan WHERE sid=? ORDER BY id DESC LIMIT 40", (sid,))]
        a = c.execute("SELECT COUNT(*), COALESCE(SUM(qty),0), COUNT(DISTINCT bc) FROM inv_scan WHERE sid=?", (sid,)).fetchone()
        mine = c.execute("SELECT COUNT(*), COALESCE(SUM(qty),0) FROM inv_scan WHERE sid=? AND uid=?", (sid, u["id"])).fetchone()
        return {"sess": {"id": s["id"], "name": s["name"], "status": s["status"], "created": s["created"]}, "vcols": vcols, "rows": out, "more": max(0, len(rows) - limit),
                "workers": workers, "recent": recent, "n": a[0], "qty": a[1], "kinds": a[2], "mine_n": mine[0], "mine_qty": mine[1],
                "n_missing": sum(1 for r in rows if not r["found"]), "has_dbqty": self.col_map()[0]["qty"] >= 0}

    INV_FIELDS = [("__no", "순번"), ("__bc", "바코드(스캔)"), ("__qty", "실사 합계"), ("__dbqty", "전산(DB) 수량"), ("__diff", "차이(실사-전산)"),
                  ("__status", "상태"), ("__n", "스캔 횟수"), ("__zones", "구역별 수량"), ("__workers", "작업자별 수량")]

    # ------------------------------------------------------------ 입고검수 (업체 입고수량 vs 스캔수량)
    @staticmethod
    def _rk(bc):
        """바코드 비교용 키: 앞의 0 은 무시"""
        return str(bc or "").strip().lstrip("0")

    def _rcv_sess(self, sid):
        r = self.conn().execute("SELECT * FROM rcv_sess WHERE id=?", (sid,)).fetchone()
        if not r:
            raise AppError("입고검수를 찾지 못했습니다. 목록을 새로 고치세요.")
        return r

    @staticmethod
    def _rcv_status(exp, scn):
        if exp is None:
            return "예정없음"
        if scn <= 0:
            return "미스캔"
        if abs(scn - exp) < 1e-9:
            return "일치"
        return "부족" if scn < exp else "초과"

    def _rcv_totals(self, sid):
        c = self.conn()
        exp = {}
        for r in c.execute("SELECT bc, qty FROM rcv_exp WHERE sid=?", (sid,)):
            k = self._rk(r["bc"]); exp[k] = exp.get(k, 0) + (r["qty"] or 0)
        scn = {}
        for bc, q in c.execute("SELECT bc, SUM(qty) FROM rcv_scan WHERE sid=? GROUP BY bc", (sid,)):
            k = self._rk(bc); scn[k] = scn.get(k, 0) + (q or 0)
        return exp, scn

    def rcv_sessions(self):
        out = []
        for r in self.conn().execute("SELECT * FROM rcv_sess ORDER BY (status='open') DESC, id DESC").fetchall():
            exp, scn = self._rcv_totals(r["id"])
            cnt = {"일치": 0, "부족": 0, "초과": 0, "미스캔": 0, "예정없음": 0}
            for k in set(exp) | set(scn):
                cnt[self._rcv_status(exp.get(k), scn.get(k, 0))] += 1
            out.append({"id": r["id"], "name": r["name"], "created": r["created"], "status": r["status"], "creator": r["creator"], "src": r["src"],
                        "kinds": len(exp), "exp_qty": sum(exp.values()), "scn_qty": sum(scn.values()), "cnt": cnt})
        return out

    def rcv_create(self, u, name, items, src=""):
        name = (name or "").strip()
        if not name:
            raise AppError("입고검수 이름(업체명·입고일 등)을 입력하세요.")
        if not items:
            raise AppError("업체 파일에서 읽은 상품이 없습니다.")
        c = self.conn()
        cur = c.execute("INSERT INTO rcv_sess(name,created,status,creator,src) VALUES(?,?,?,?,?)", (name, now(), "open", self.label_of(u), (src or "")[:100]))
        sid = cur.lastrowid
        c.executemany("INSERT INTO rcv_exp(sid,bc,name,cost,qty,ord) VALUES(?,?,?,?,?,?)",
                      [(sid, i["bc"], i.get("name") or "", i.get("cost"), i.get("qty") or 0, n) for n, i in enumerate(items)])
        c.commit()
        return {"id": sid, "n": len(items)}

    def rcv_status_set(self, u, sid, status):
        if status not in ("open", "closed"):
            raise AppError("잘못된 상태입니다.")
        self._rcv_sess(sid)
        self.conn().execute("UPDATE rcv_sess SET status=? WHERE id=?", (status, sid))
        self.conn().commit()

    def rcv_delete(self, u, sid):
        s = self._rcv_sess(sid)
        if u["role"] != "admin" and s["creator"] != self.label_of(u):
            raise AppError("만든 사람 또는 관리자만 삭제할 수 있습니다.", 403)
        c = self.conn()
        for t in ("rcv_scan", "rcv_exp"):
            c.execute("DELETE FROM %s WHERE sid=?" % t, (sid,))
        c.execute("DELETE FROM rcv_sess WHERE id=?", (sid,))
        c.commit()

    def _rcv_one(self, sid, bc):
        """한 상품의 검수 상태 (모든 작업자 합계)"""
        k = self._rk(bc)
        exp, scn = self._rcv_totals(sid)
        e = self.conn().execute("SELECT name, cost FROM rcv_exp WHERE sid=? AND (bc=? OR LTRIM(bc,'0')=?) LIMIT 1", (sid, bc, k)).fetchone()
        ev, sv = exp.get(k), scn.get(k, 0)
        return {"exp": ev, "scn": sv, "diff": (sv - ev) if ev is not None else None, "status": self._rcv_status(ev, sv),
                "name": (e["name"] if e and e["name"] else ""), "cost": e["cost"] if e else None}

    def rcv_scan(self, u, sid, bc, qty):
        s = self._rcv_sess(sid)
        if s["status"] != "open":
            raise AppError("마감된 입고검수입니다. (다시 열어야 스캔할 수 있습니다)")
        bc = (bc or "").strip()
        if not bc:
            raise AppError("바코드를 입력하세요.")
        if qty in (None, ""):
            q = to_num(self.get("defqty"), 1)
        else:
            if not is_num(qty):
                raise AppError("수량은 숫자로 입력하세요.")
            q = to_num(qty)
        c = self.conn()
        c.execute("INSERT INTO rcv_scan(sid,uid,who,bc,qty,ts) VALUES(?,?,?,?,?,?)", (sid, u["id"], self.label_of(u), bc, q, now()))
        c.commit()
        r = self._rcv_one(sid, bc)
        if not r["name"]:
            lk = self.lookup(bc)
            r["name"] = lk["name"] if lk and lk.get("found") else ""
        r.update({"bc": bc, "digit_bad": self.check_digits(bc), "added": q})
        return r

    def rcv_delete_last(self, u, sid):
        s = self._rcv_sess(sid)
        if s["status"] != "open":
            raise AppError("마감된 입고검수입니다.")
        c = self.conn()
        r = c.execute("SELECT id,bc,qty FROM rcv_scan WHERE sid=? AND uid=? ORDER BY id DESC LIMIT 1", (sid, u["id"])).fetchone()
        if not r:
            return {"found": False}
        c.execute("DELETE FROM rcv_scan WHERE id=?", (r["id"],))
        c.commit()
        o = self._rcv_one(sid, r["bc"])
        return {"found": True, "bc": r["bc"], "qty": r["qty"], "name": o["name"], "exp": o["exp"], "scn": o["scn"], "status": o["status"]}

    def rcv_scan_delete(self, u, rid):
        c = self.conn()
        r = c.execute("SELECT s.uid, t.status FROM rcv_scan s JOIN rcv_sess t ON t.id=s.sid WHERE s.id=?", (rid,)).fetchone()
        if not r:
            return
        if r["uid"] != u["id"] and u["role"] != "admin":
            raise AppError("다른 사람이 스캔한 내용은 관리자만 지울 수 있습니다.", 403)
        if r["status"] != "open" and u["role"] != "admin":
            raise AppError("마감된 입고검수입니다.")
        c.execute("DELETE FROM rcv_scan WHERE id=?", (rid,))
        c.commit()

    def rcv_exp_update(self, u, eid, field, value):
        r = self.conn().execute("SELECT e.id, t.status FROM rcv_exp e JOIN rcv_sess t ON t.id=e.sid WHERE e.id=?", (eid,)).fetchone()
        if not r:
            raise AppError("줄을 찾지 못했습니다.")
        if field == "qty" or field == "cost":
            if value in (None, ""):
                v = 0 if field == "qty" else None
            elif is_num(value):
                v = to_num(value)
            else:
                raise AppError("숫자로 입력하세요.")
        elif field == "name":
            v = str(value or "").strip()[:200]
        else:
            raise AppError("고칠 수 없는 항목입니다.")
        self.conn().execute("UPDATE rcv_exp SET %s=? WHERE id=?" % field, (v, eid))
        self.conn().commit()

    def rcv_ver(self, sid):
        c = self.conn()
        r = c.execute("SELECT COUNT(*), COALESCE(MAX(id),0), COALESCE(SUM(qty),0) FROM rcv_scan WHERE sid=?", (sid,)).fetchone()
        e = c.execute("SELECT COUNT(*), COALESCE(SUM(qty),0), COALESCE(SUM(cost),0) FROM rcv_exp WHERE sid=?", (sid,)).fetchone()
        s = c.execute("SELECT status FROM rcv_sess WHERE id=?", (sid,)).fetchone()
        return {"ver": "%s|%s|%s|%s|%s|%s" % (r[0], r[1], r[2], e[0], e[1], s["status"] if s else "gone")}

    def _rcv_rows(self, sid):
        c = self.conn()
        exp, scn = self._rcv_totals(sid)
        last = {}
        for bc, m in c.execute("SELECT bc, MAX(id) FROM rcv_scan WHERE sid=? GROUP BY bc", (sid,)):
            k = self._rk(bc); last[k] = max(last.get(k, 0), m)
        rows, seen = [], set()
        for r in c.execute("SELECT * FROM rcv_exp WHERE sid=? ORDER BY ord, id", (sid,)):
            k = self._rk(r["bc"])
            if k in seen:      # 같은 바코드가 두 줄이면 첫 줄에만 합계를 보임
                rows.append({"id": r["id"], "bc": r["bc"], "name": r["name"], "cost": r["cost"], "exp": r["qty"], "scn": None, "diff": None, "status": "(중복줄)", "last": 0, "dup": True})
                continue
            seen.add(k)
            ev, sv = exp.get(k), scn.get(k, 0)
            rows.append({"id": r["id"], "bc": r["bc"], "name": r["name"], "cost": r["cost"], "exp": ev, "scn": sv, "diff": sv - ev,
                         "status": self._rcv_status(ev, sv), "last": last.get(k, 0), "dup": False})
        extra = []
        for bc, q in c.execute("SELECT bc, SUM(qty) FROM rcv_scan WHERE sid=? GROUP BY bc", (sid,)):
            k = self._rk(bc)
            if k in seen or k in {x["k"] for x in extra}:
                continue
            tot = scn.get(k, 0)
            lk = self.lookup(bc)
            extra.append({"k": k, "id": None, "bc": bc, "name": lk["name"] if lk and lk.get("found") else "", "cost": None, "exp": None, "scn": tot, "diff": None, "status": "예정없음", "last": last.get(k, 0), "dup": False})
        for x in extra:
            x.pop("k")
        return rows + extra

    def rcv_view(self, u, sid):
        s = self._rcv_sess(sid)
        c = self.conn()
        rows = self._rcv_rows(sid)
        cnt = {"일치": 0, "부족": 0, "초과": 0, "미스캔": 0, "예정없음": 0}
        for r in rows:
            if r["status"] in cnt:
                cnt[r["status"]] += 1
        eq = sum(r["exp"] or 0 for r in rows if not r["dup"])
        ea = sum((r["exp"] or 0) * (r["cost"] or 0) for r in rows if not r["dup"] and r["exp"] is not None)
        sq = sum(r["scn"] or 0 for r in rows)
        sa = sum((r["scn"] or 0) * (r["cost"] or 0) for r in rows if r["cost"])
        recent = [{"id": r["id"], "ts": r["ts"][11:], "who": r["who"], "bc": r["bc"], "qty": r["qty"], "mine": r["uid"] == u["id"]}
                  for r in c.execute("SELECT * FROM rcv_scan WHERE sid=? ORDER BY id DESC LIMIT 30", (sid,))]
        workers = [{"who": w, "n": n, "qty": q} for w, n, q in c.execute("SELECT who, COUNT(*), SUM(qty) FROM rcv_scan WHERE sid=? GROUP BY uid ORDER BY MAX(id) DESC", (sid,))]
        mine = c.execute("SELECT COUNT(*), COALESCE(SUM(qty),0) FROM rcv_scan WHERE sid=? AND uid=?", (sid, u["id"])).fetchone()
        return {"sess": {"id": s["id"], "name": s["name"], "status": s["status"], "created": s["created"], "src": s["src"], "creator": s["creator"]},
                "rows": rows, "cnt": cnt, "exp_qty": eq, "scn_qty": sq, "exp_amt": ea, "scn_amt": sa, "kinds": sum(1 for r in rows if not r["dup"] and r["exp"] is not None),
                "recent": recent, "workers": workers, "mine_n": mine[0], "mine_qty": mine[1]}

    def rcv_export(self, sid, fmt="xlsx"):
        s = self._rcv_sess(sid)
        rows = self._rcv_rows(sid)
        hdr = ["바코드", "상품명", "단가", "입고수량(업체)", "스캔수량", "차이(스캔-입고)", "상태", "입고금액", "스캔금액"]
        body = [[r["bc"], r["name"], r["cost"], r["exp"], r["scn"], r["diff"], r["status"],
                 (r["exp"] * r["cost"]) if r["exp"] is not None and r["cost"] else None, (r["scn"] * r["cost"]) if r["scn"] and r["cost"] else None]
                for r in rows if not r["dup"]]
        nm = self.clean_name(s["name"]) or "입고검수"
        fn = "입고검수_%s_%s.%s" % (nm, today().replace("-", ""), "csv" if fmt == "csv" else "xlsx")
        if fmt == "csv":
            import csv
            bio = io.StringIO()
            w = csv.writer(bio, lineterminator="\r\n")
            w.writerow(hdr)
            for row in body:
                w.writerow(["" if v is None else (int(v) if isinstance(v, float) and v == int(v) else v) for v in row])
            return fn, ("\ufeff" + bio.getvalue()).encode("utf-8")
        ni = lambda v: int(v) if isinstance(v, float) and v == int(v) else v
        body = [[ni(v) for v in row] for row in body]
        det = [["번호", "일시", "작업자", "바코드", "수량"]] + [[r["id"], r["ts"], r["who"], r["bc"], ni(r["qty"])] for r in self.conn().execute("SELECT * FROM rcv_scan WHERE sid=? ORDER BY id", (sid,))]
        return fn, xlsxio.build_xlsx([{"name": "검수결과", "rows": [hdr] + body, "widths": [22, 34, 10, 14, 12, 16, 10, 14, 14], "text_cols": [0], "header_rows": 1},
                                      {"name": "스캔내역", "rows": det, "widths": [8, 20, 18, 22, 10], "text_cols": [3], "header_rows": 1}])

    def inv_fields(self):
        f = [{"k": k, "t": t, "grp": "재고조사"} for k, t in self.INV_FIELDS]
        f += [{"k": "c:" + c, "t": c, "grp": "DB"} for c in self.db_cols() if c]
        d = json.loads(self.get("inv_export_cols") or "[]")
        keys = {x["k"] for x in f}
        d = [k for k in d if k in keys] or ["__bc", "__qty", "__dbqty", "__diff"]
        return {"fields": f, "default": d}

    def inv_table(self, sid, fields):
        rows, vcols, vidx = self._inv_agg(sid)
        cols = self.db_cols()
        nm = {norm(c): i for i, c in enumerate(cols)}
        labels = dict(self.INV_FIELDS)
        spec, hdr = [], []
        for k in fields:
            if k in labels:
                spec.append((k, -1)); hdr.append(labels[k])
            elif k.startswith("c:") and norm(k[2:]) in nm:
                spec.append((k, nm[norm(k[2:])])); hdr.append(cols[nm[norm(k[2:])]])
        if not spec:
            raise AppError("내보낼 필드를 하나 이상 고르세요.")
        key = {"__bc": "bc", "__qty": "qty", "__dbqty": "dbqty", "__diff": "diff", "__status": "status", "__n": "n", "__zones": "zones", "__workers": "workers"}
        bci = self.col_map()[0]["bc"]
        body = []
        for i, r in enumerate(rows, 1):
            line = []
            for k, ci in spec:
                if k == "__no": line.append(i)
                elif k in key: line.append(r[key[k]])
                else:
                    v = r["row"][ci] if r["row"] and ci < len(r["row"]) else None
                    line.append(cell_text(v) if isinstance(v, str) else v)
            body.append(line)
        text_cols = [j for j, (k, ci) in enumerate(spec) if k == "__bc" or (ci >= 0 and ci == bci)]
        return hdr, body, text_cols

    def inv_export(self, sid, fields, fmt="xlsx", detail=False):
        s = self._inv_sess(sid)
        if detail:
            hdr = ["번호", "일시", "작업자", "구역", "바코드", "상품명", "수량"]
            body = [[r["id"], r["ts"], r["who"], r["zone"], r["bc"], (self.db_find(r["bc"]) or {}).get("name", ""), r["qty"]] for r in self.conn().execute("SELECT * FROM inv_scan WHERE sid=? ORDER BY id", (sid,))]
            text_cols = [4]
        else:
            hdr, body, text_cols = self.inv_table(sid, fields)
        if not body:
            raise AppError("내보낼 스캔 내용이 없습니다.")
        nmx = self.clean_name(s["name"]) or "재고조사"
        fn = "재고조사%s_%s.%s" % ("_상세" if detail else "", nmx, "csv" if fmt == "csv" else "xlsx")
        if fmt == "csv":
            import csv
            bio = io.StringIO()
            w = csv.writer(bio, lineterminator="\r\n")
            w.writerow(hdr)
            for row in body:
                w.writerow(["" if v is None else v for v in row])
            return fn, ("\ufeff" + bio.getvalue()).encode("utf-8")
        widths = [max(8, min(40, len(str(h)) * 2 + 2)) for h in hdr]
        return fn, xlsxio.build_xlsx([{"name": "재고조사", "rows": [hdr] + body, "widths": widths, "text_cols": text_cols, "header_rows": 1}])

    # ------------------------------------------------------------ 표시 필드 / 내보내기 필드 (범용판)
    def view_cols(self):
        """스캔조회·집계결과에 보여 줄 DB 필드 이름들 (DB에 실제로 있는 것만)"""
        cols = self.db_cols()
        have = {norm(c): c for c in cols}
        out = []
        for x in json.loads(self.get("view_cols") or "[]"):
            if norm(x) in have and have[norm(x)] not in out:
                out.append(have[norm(x)])
        return out

    def set_view_cols(self, lst):
        cols = self.db_cols()
        have = {norm(c): c for c in cols}
        out = [have[norm(x)] for x in lst if norm(x) in have]
        self.put("view_cols", json.dumps(out, ensure_ascii=False))
        return out

    def _vals(self, row, idxs):
        out = []
        for i in idxs:
            v = row[i] if row and 0 <= i < len(row) else None
            out.append(cell_text(v) if isinstance(v, str) else v)
        return out

    def _view_idx(self):
        cols = self.db_cols()
        nm = {norm(c): i for i, c in enumerate(cols)}
        vc = self.view_cols()
        return vc, [nm[norm(c)] for c in vc]

    BUILTIN_FIELDS = [("__no", "순번"), ("__bc", "바코드(스캔)"), ("__qty", "수량 합계"), ("__amount", "입고금액"), ("__status", "상태")]

    def export_fields(self):
        """내보내기에서 고를 수 있는 필드: 스캔 결과 항목 + DB 필드"""
        f = [{"k": k, "t": t, "grp": "스캔"} for k, t in self.BUILTIN_FIELDS]
        f += [{"k": "c:" + c, "t": c, "grp": "DB"} for c in self.db_cols() if c]
        default = json.loads(self.get("export_cols") or "[]")
        keys = {x["k"] for x in f}
        default = [k for k in default if k in keys]
        if not default:
            default = ["__bc", "__qty"]
        return {"fields": f, "default": default}

    def set_export_cols(self, lst):
        self.put("export_cols", json.dumps([str(x) for x in lst], ensure_ascii=False))

    def result_table(self, u, fields):
        """집계결과를 고른 필드로 표로 만든다 -> (제목줄, 본문줄들)"""
        r = self.result(u)
        cols = self.db_cols()
        nm = {norm(c): i for i, c in enumerate(cols)}
        spec = []
        hdr = []
        labels = dict(self.BUILTIN_FIELDS)
        for k in fields:
            if k in labels:
                spec.append((k, -1)); hdr.append(labels[k])
            elif k.startswith("c:") and norm(k[2:]) in nm:
                spec.append((k, nm[norm(k[2:])])); hdr.append(cols[nm[norm(k[2:])]])
        if not spec:
            raise AppError("내보낼 필드를 하나 이상 고르세요.")
        body = []
        for x in r["rows"]:
            row = []
            for k, i in spec:
                if k == "__no": row.append(x["no"])
                elif k == "__bc": row.append(x["bc"])
                elif k == "__qty": row.append(x["qty"])
                elif k == "__amount": row.append(x["amount"])
                elif k == "__status": row.append(x["status"])
                else:
                    v = x["_row"][i] if x.get("_row") and i < len(x["_row"]) else None
                    row.append(cell_text(v) if isinstance(v, str) else v)
            body.append(row)
        text_cols = [j for j, (k, i) in enumerate(spec) if k == "__bc" or (i >= 0 and i == self.col_map()[0]["bc"])]
        return r, hdr, body, text_cols

    def export_preview(self, u, fields, limit=200):
        r, hdr, body, _ = self.result_table(u, fields)
        return {"hdr": hdr, "rows": body[:limit], "n": len(body)}

    def result_export(self, u, fields, fmt="xlsx", with_head=False):
        r, hdr, body, text_cols = self.result_table(u, fields)
        if not body:
            raise AppError("내보낼 내용이 없습니다. 먼저 스캔해 주세요.")
        m = r["meta"]
        job = self.clean_name(m["job"])
        if fmt == "csv":
            import csv
            bio = io.StringIO()
            w = csv.writer(bio, lineterminator="\r\n")
            w.writerow(hdr)
            for row in body:
                w.writerow(["" if v is None else v for v in row])
            data = ("\ufeff" + bio.getvalue()).encode("utf-8")
        else:
            head = []
            if with_head:
                head = [["집계결과"], ["작업명", m["job"] or "(작업명 없음)", "작업일자", m["date"], "작업자", m["worker"]],
                        ["상품 종류", r["kinds"], "총 수량", r["qty"], "입고금액 합계", r["amount"]], []]
            widths = [max(8, min(40, len(str(h)) * 2 + 2)) for h in hdr]
            data = xlsxio.build_xlsx([{"name": "집계결과", "rows": head + [hdr] + body, "widths": widths, "text_cols": text_cols, "header_rows": len(head) + 1}])
        fn = ("집계결과" if with_head else "PC업로드") + ("_" + job if job else "") + "_" + (m["date"] or today()).replace("-", "") + "." + ("csv" if fmt == "csv" else "xlsx")
        return fn, data

    # ------------------------------------------------------------ 필드 관리 (DB 에 새 필드 추가·이름 바꾸기·삭제)
    def _jlist(self, k):
        return json.loads(self.get(k) or "[]")

    def field_add(self, name, default=None):
        name = str(name or "").strip()
        if not name:
            raise AppError("필드 이름을 입력하세요.")
        with self.lock:
            cols = self.db_cols()
            if any(norm(c) == norm(name) for c in cols):
                raise AppError("이미 있는 필드 이름입니다: " + name)
            cols.append(name)
            self.put("db_cols", json.dumps(cols, ensure_ascii=False))
            if default not in (None, ""):
                v = to_num(default) if is_num(default) and not str(default).startswith("0") else str(default)
                c = self.conn()
                n = len(cols)
                batch = []
                for rid, raw in c.execute("SELECT id,d FROM db_rows").fetchall():
                    d = json.loads(raw)
                    d = (d + [None] * n)[:n]
                    d[n - 1] = v
                    batch.append((json.dumps(d, ensure_ascii=False), rid))
                c.executemany("UPDATE db_rows SET d=? WHERE id=?", batch)
                c.commit()
        return {"cols": cols}

    def field_rename(self, old, new):
        new = str(new or "").strip()
        if not new:
            raise AppError("새 이름을 입력하세요.")
        with self.lock:
            cols = self.db_cols()
            i = next((j for j, c in enumerate(cols) if c == old), -1)
            if i < 0:
                raise AppError("그런 필드가 없습니다.")
            if any(norm(c) == norm(new) and j != i for j, c in enumerate(cols)):
                raise AppError("이미 있는 필드 이름입니다: " + new)
            cols[i] = new
            self.put("db_cols", json.dumps(cols, ensure_ascii=False))
            for k in ("map_bc", "map_name", "map_spec", "map_cost", "map_price", "map_qty", "dup_col", "price_kind"):
                if norm(self.get(k)) == norm(old):
                    self.put(k, new)
            for k in ("view_cols",):
                self.put(k, json.dumps([new if norm(x) == norm(old) else x for x in self._jlist(k)], ensure_ascii=False))
            self.put("export_cols", json.dumps(["c:" + new if x == "c:" + old else x for x in self._jlist("export_cols")], ensure_ascii=False))
        return {"cols": cols}

    def field_delete(self, name):
        with self.lock:
            cols = self.db_cols()
            i = next((j for j, c in enumerate(cols) if c == name), -1)
            if i < 0:
                raise AppError("그런 필드가 없습니다.")
            cm = self.col_map()[0]
            if i == cm["bc"]:
                raise AppError("바코드 필드는 지울 수 없습니다.")
            c = self.conn()
            batch = []
            for rid, raw in c.execute("SELECT id,d FROM db_rows").fetchall():
                d = json.loads(raw)
                if i < len(d):
                    del d[i]
                batch.append((json.dumps(d, ensure_ascii=False), rid))
            c.executemany("UPDATE db_rows SET d=? WHERE id=?", batch)
            del cols[i]
            self.put("db_cols", json.dumps(cols, ensure_ascii=False))
            for k in ("map_name", "map_spec", "map_cost", "map_price", "map_qty", "dup_col"):
                if norm(self.get(k)) == norm(name):
                    self.put(k, "")
            self.put("view_cols", json.dumps([x for x in self._jlist("view_cols") if norm(x) != norm(name)], ensure_ascii=False))
            self.put("export_cols", json.dumps([x for x in self._jlist("export_cols") if x != "c:" + name], ensure_ascii=False))
            c.commit()
        return {"cols": cols}

    def field_move(self, name, delta):
        """필드 순서 바꾸기 (delta -1: 왼쪽, +1: 오른쪽)"""
        with self.lock:
            cols = self.db_cols()
            i = next((j for j, c in enumerate(cols) if c == name), -1)
            j = i + int(delta)
            if i < 0 or j < 0 or j >= len(cols):
                return {"cols": cols}
            c = self.conn()
            batch = []
            for rid, raw in c.execute("SELECT id,d FROM db_rows").fetchall():
                d = json.loads(raw)
                d = (d + [None] * len(cols))[:len(cols)]
                d[i], d[j] = d[j], d[i]
                batch.append((json.dumps(d, ensure_ascii=False), rid))
            c.executemany("UPDATE db_rows SET d=? WHERE id=?", batch)
            cols[i], cols[j] = cols[j], cols[i]
            self.put("db_cols", json.dumps(cols, ensure_ascii=False))
            c.commit()
        return {"cols": cols}

    # ------------------------------------------------------------ 조회수정 (DB 한 줄을 모든 필드로 고치기)
    def edit_lookup(self, bc):
        bc = bc.strip()
        if not bc:
            raise AppError("바코드를 입력하세요.")
        cols = self.db_cols()
        rows = self.conn().execute("SELECT id,d FROM db_rows WHERE bc=? ORDER BY id", (bc,)).fetchall()
        items = []
        for rid, raw in rows:
            d = (json.loads(raw) + [None] * len(cols))[:len(cols)]
            items.append({"id": rid, "v": [cell_text(x) if isinstance(x, str) else x for x in d]})
        cm = self.col_map()[0]
        # DB_백업에도 같은 바코드가 있으면 함께 보여준다 (DB 필드 이름에 맞춰 값을 채움)
        mv = None
        m = self.master_find(bc)
        if m:
            byrole = {cm["name"]: m["name"], cm["spec"]: m["spec"], cm["cost"]: m["cost"], cm["price"]: m["price"]}
            byname = {"소비자가": m["cons"]}
            byname.update({"판매가%d" % i: m["p%d" % i] for i in range(1, 11)})
            vals = []
            for i, name in enumerate(cols):
                v = byrole.get(i) if i in byrole and i >= 0 else None
                if v in (None, ""):
                    v = byname.get(re.sub(r"\s+", "", name))
                vals.append(v)
            mv = {"v": vals, "name": m["name"], "spec": m["spec"], "cost": m["cost"], "price": m["price"], "cons": m["cons"],
                  "p": [m["p%d" % i] for i in range(1, 11)], "last": m["last_updated"]}
        return {"bc": bc, "digit_bad": self.check_digits(bc), "exists": bool(items), "cols": cols, "items": items, "bc_idx": cm["bc"], "master": mv, "roles": {k: cm[k] for k in ("name", "spec", "cost", "price")}, "mraw": dict(m) if m else None}

    def edit_save(self, d):
        bc = str(d.get("bc", "")).strip()
        if not bc:
            raise AppError("바코드를 입력하세요.")
        cols = self.db_cols()
        if not cols:
            raise AppError("DB에 필드가 없습니다. 먼저 DB 파일을 불러오세요.")
        cm = self.col_map()[0]
        if cm["bc"] < 0:
            raise AppError("바코드 필드를 찾지 못했습니다. 설정에서 바코드 열 이름을 확인하세요.")
        vals = d.get("values") or {}
        c = self.conn()
        rid = d.get("id")
        with self.lock:
            if rid:
                r = c.execute("SELECT d FROM db_rows WHERE id=?", (rid,)).fetchone()
                if not r:
                    raise AppError("고칠 줄을 찾지 못했습니다. 다시 불러오세요.")
                row = (json.loads(r[0]) + [None] * len(cols))[:len(cols)]
            else:
                row = [None] * len(cols)
            for i, name in enumerate(cols):
                if name in vals and i != cm["bc"]:
                    v = vals[name]
                    if v in (None, ""):
                        row[i] = None
                    else:
                        v = str(v).strip()
                        row[i] = to_num(v) if (is_num(v) and i not in (cm["name"], cm["spec"]) and not (len(v) > 1 and v.startswith("0") and not v.startswith("0."))) else v
            row[cm["bc"]] = bc
            if rid:
                c.execute("UPDATE db_rows SET bc=?, d=? WHERE id=?", (bc, json.dumps(row, ensure_ascii=False), rid))
            else:
                c.execute("INSERT INTO db_rows(bc,d) VALUES(?,?)", (bc, json.dumps(row, ensure_ascii=False)))
            c.commit()
        return {"ok": True, "created": not rid}

    # ------------------------------------------------------------ scan (current work, per user)
    def scan_meta(self, u):
        c = self.conn()
        r = c.execute("SELECT * FROM scan_meta WHERE user_id=?", (u["id"],)).fetchone()
        if not r:
            c.execute("INSERT INTO scan_meta(user_id,job,date,worker,mode) VALUES(?,?,?,?,?)", (u["id"], "", today(), self.label_of(u), self.get("lookup_mode")))
            c.commit()
            r = c.execute("SELECT * FROM scan_meta WHERE user_id=?", (u["id"],)).fetchone()
        if r["date"] != today():   # 작업 일자는 항상 이 컴퓨터의 오늘 날짜
            c.execute("UPDATE scan_meta SET date=? WHERE user_id=?", (today(), u["id"]))
            c.commit()
            r = c.execute("SELECT * FROM scan_meta WHERE user_id=?", (u["id"],)).fetchone()
        if u["role"] != "admin" and r["worker"] != self.label_of(u):
            c.execute("UPDATE scan_meta SET worker=? WHERE user_id=?", (self.label_of(u), u["id"]))
            c.commit()
            r = c.execute("SELECT * FROM scan_meta WHERE user_id=?", (u["id"],)).fetchone()
        return dict(r)

    def scan_set_meta(self, u, d):
        self.scan_meta(u)
        c = self.conn()
        for k in ("job", "date", "worker", "mode", "memo"):
            if k == "date" or (k == "worker" and u["role"] != "admin"):
                continue
            if k in d:
                v = str(d[k]).strip()
                if k == "date" and v and not re.fullmatch(r"\d{4}-\d{2}-\d{2}", v):
                    raise AppError("일자는 2026-11-09 형식으로 입력하세요.")
                if k == "memo":
                    v = v[:200]
                if k == "mode" and v not in MODES:
                    raise AppError("조회 자료 선택이 올바르지 않습니다.")
                c.execute("UPDATE scan_meta SET %s=? WHERE user_id=?" % k, (v, u["id"]))
        c.commit()

    def check_digits(self, bc):
        n = int(self.get("digits") or 0)
        return n > 0 and len(bc) != n

    def scan_add(self, u, bc, qty):
        bc = bc.strip()
        if not bc:
            raise AppError("바코드를 입력하세요.")
        q = None
        if qty not in (None, ""):
            if not is_num(qty):
                raise AppError("수량은 숫자로 입력하세요.")
            q = to_num(qty)
        c = self.conn()
        c.execute("INSERT INTO scan_rows(user_id,bc,qty) VALUES(?,?,?)", (u["id"], bc, q))
        c.commit()
        meta = self.scan_meta(u)
        info = self.lookup(bc, meta["mode"])
        dq = to_num(self.get("defqty"), 1)
        tot = cnt = 0
        for (x,) in c.execute("SELECT qty FROM scan_rows WHERE user_id=? AND bc=?", (u["id"], bc)):
            tot += dq if x is None else x
            cnt += 1
        return {"bc": bc, "digit_bad": self.check_digits(bc), "found": info["found"], "name": info["name"], "total": tot, "count": cnt}

    def scan_ver(self, u):
        """다른 기기에서 스캔이 올라왔는지 알아보는 가벼운 값(건수·마지막 번호·수량 합·글자 수·작업명)"""
        cn = self.conn()
        r = cn.execute("SELECT COUNT(*), COALESCE(MAX(id),0), COALESCE(SUM(qty),0), COALESCE(SUM(LENGTH(bc)),0) FROM scan_rows WHERE user_id=?", (u["id"],)).fetchone()
        m = self.scan_meta(u)
        return "%s|%s|%s|%s|%s|%s|%s|%s" % (r[0], r[1], r[2], r[3], m["job"], m["date"], m["worker"], m["mode"])

    def scan_delete(self, u, rid):
        self.conn().execute("DELETE FROM scan_rows WHERE id=? AND user_id=?", (rid, u["id"]))
        self.conn().commit()

    def scan_update(self, u, rid, d):
        c = self.conn()
        if "bc" in d:
            bc = str(d["bc"]).strip()
            if not bc:
                raise AppError("바코드를 비울 수 없습니다.")
            c.execute("UPDATE scan_rows SET bc=? WHERE id=? AND user_id=?", (bc, rid, u["id"]))
        if "qty" in d:
            q = d["qty"]
            if q in (None, ""):
                c.execute("UPDATE scan_rows SET qty=NULL WHERE id=? AND user_id=?", (rid, u["id"]))
            else:
                if not is_num(q):
                    raise AppError("수량은 숫자로 입력하세요.")
                c.execute("UPDATE scan_rows SET qty=? WHERE id=? AND user_id=?", (to_num(q), rid, u["id"]))
        c.commit()

    def scan_clear(self, u, keep_meta=False):
        c = self.conn()
        c.execute("DELETE FROM scan_rows WHERE user_id=?", (u["id"],))
        if not keep_meta:
            c.execute("UPDATE scan_meta SET job='', memo='', date=? WHERE user_id=?", (today(), u["id"]))
        c.commit()

    def _scan_raw(self, u):
        return [(r["id"], r["bc"], r["qty"]) for r in self.conn().execute("SELECT id,bc,qty FROM scan_rows WHERE user_id=? ORDER BY id", (u["id"],))]

    def scan_view(self, u, limit=2000):
        meta = self.scan_meta(u)
        dq = to_num(self.get("defqty"), 1)
        raw = self._scan_raw(u)
        cmap = self.col_map()[0]
        vcols, vidx = self._view_idx()
        tot = {}
        for _, bc, q in raw:
            tot[bc] = tot.get(bc, 0) + (dq if q is None else q)
        cache = {}
        rows = []
        n_missing = n_digit = 0
        for i, (rid, bc, q) in enumerate(raw, 1):
            if bc not in cache:
                cache[bc] = self.lookup(bc, meta["mode"], cmap)
            info = cache[bc]
            bad = self.check_digits(bc)
            status = "자리수" if bad else ("정상" if info["found"] else "자료 없음")
            if bad:
                n_digit += 1
            if not info["found"]:
                n_missing += 1
            diff = None
            if info["src"] == "DB" and is_num(info["qty"]):
                diff = tot[bc] - to_num(info["qty"])
            rows.append({"id": rid, "no": i, "bc": bc, "qty": q, "name": info["name"], "status": status, "dbqty": info["qty"] if info["src"] == "DB" else None,
                         "total": tot[bc], "diff": diff, "price": info["price"], "src": info["src"], "x": self._vals(info["row"], vidx)})
        qty_sum = sum(dq if q is None else q for _, _, q in raw)
        rows.reverse()
        return {"meta": meta, "vcols": vcols, "rows": rows[:limit], "n": len(raw), "kinds": len(tot), "qty": qty_sum, "n_missing": n_missing, "n_digit": n_digit,
                "db_count": self.conn().execute("SELECT COUNT(*) FROM db_rows").fetchone()[0],
                "master_count": self.conn().execute("SELECT COUNT(*) FROM master").fetchone()[0]}

    # ------------------------------------------------------------ result (aggregate)
    def result(self, u):
        meta = self.scan_meta(u)
        dq = to_num(self.get("defqty"), 1)
        cmap = self.col_map()[0]
        vcols, vidx = self._view_idx()
        order = []
        agg = {}
        for _, bc, q in self._scan_raw(u):
            if bc not in agg:
                agg[bc] = 0
                order.append(bc)
            agg[bc] += dq if q is None else q
        rows = []
        tot_amt = 0
        miss = bad_n = 0
        for i, bc in enumerate(order, 1):
            info = self.lookup(bc, meta["mode"], cmap)
            bad = self.check_digits(bc)
            status = "자리수" if bad else ("정상" if info["found"] else "자료 없음")
            cost = to_num(info["cost"], 0) if is_num(info["cost"]) else None
            amt = round(agg[bc] * cost, 2) if cost is not None else 0
            if amt == int(amt):
                amt = int(amt)
            tot_amt += amt
            miss += 0 if info["found"] else 1
            bad_n += 1 if bad else 0
            rows.append({"no": i, "bc": bc, "name": info["name"], "spec": info["spec"], "qty": agg[bc], "cost": info["cost"], "price": info["price"],
                         "amount": amt, "status": status, "found": info["found"], "x": self._vals(info["row"], vidx), "_row": info["row"]})
        return {"meta": meta, "vcols": vcols, "rows": rows, "kinds": len(rows), "qty": sum(r["qty"] for r in rows), "amount": tot_amt, "n_missing": miss, "n_digit": bad_n}

    def result_xlsx(self, u):
        r = self.result(u)
        m = r["meta"]
        head = [["집계결과"], ["작업명", m["job"] or "(작업명 없음)", "작업일자", m["date"], "작업자", m["worker"]],
                ["상품 종류", r["kinds"], "총 수량", r["qty"], "입고금액 합계", r["amount"]], [],
                ["순번", "바코드", "상품명", "규격", "수량 합계", "입고단가", "판매가", "입고금액", "상태"]]
        body = [[x["no"], x["bc"], x["name"], x["spec"], x["qty"], to_num(x["cost"], None) if is_num(x["cost"]) else None,
                 to_num(x["price"], None) if is_num(x["price"]) else None, x["amount"], x["status"]] for x in r["rows"]]
        return xlsxio.build_xlsx([{"name": "집계결과", "rows": head + body, "widths": [7, 20, 36, 14, 10, 12, 12, 14, 12], "text_cols": [1], "header_rows": 5}])

    # ------------------------------------------------------------ upload files (Symphony)
    def clean_name(self, t):
        return re.sub(r'[\\/:*?"<>|]', "", t).strip()

    def upload_preview(self, u):
        r = self.result(u)
        rows = []
        for x in r["rows"]:
            rows.append({"bc": x["bc"], "qty": x["qty"], "cost": x["cost"] if is_num(x["cost"]) else None})
        return {"rows": rows, "n": len(rows)}

    def upload_xlsx(self, u, with_cost):
        r = self.result(u)
        if not r["rows"]:
            raise AppError("업로드할 내용이 없습니다. 먼저 스캔해 주세요.")
        hdr = ["바코드", "수량", "매입가"] if with_cost else ["바코드", "수량"]
        body = []
        for x in r["rows"]:
            row = [x["bc"], x["qty"]]
            if with_cost:
                row.append(to_num(x["cost"], None) if is_num(x["cost"]) else None)
            body.append(row)
        data = xlsxio.build_xlsx([{"name": "심포니업로드", "rows": [hdr] + body, "widths": [22, 10, 12] if with_cost else [22, 10]}])
        m = r["meta"]
        fn = "심포니업로드" + ("_매입가포함" if with_cost else "")
        job = self.clean_name(m["job"])
        if job:
            fn += "_" + job
        fn += "_" + (m["date"] or today()).replace("-", "") + ".xlsx"
        return fn, data

    # ------------------------------------------------------------ save work to storage
    def work_key(self, meta):
        return "%s | %s" % (meta["date"] or today(), meta["job"].strip())

    def save_work(self, u, d):
        meta = self.scan_meta(u)
        res = self.result(u)
        if not res["rows"]:
            raise AppError("저장할 스캔 내용이 없습니다.")
        job = meta["job"].strip()
        if not job:
            raise AppError("작업명을 먼저 입력하세요.")
        dt = meta["date"] or today()
        key = "%s | %s" % (dt, job)
        wk = meta["worker"].strip()
        c = self.conn()
        exists = c.execute("SELECT 1 FROM worklist WHERE wkey=?", (key,)).fetchone()
        if exists and not d.get("replace"):
            return {"need": "replace", "message": "'%s' 작업이 이미 저장되어 있습니다. 바꿔서 저장할까요?\n(이전 내용은 보관함 수량에서 빼고 새로 저장합니다)" % key}
        if res["n_missing"] and not d.get("ok_unreg"):
            return {"need": "unreg", "message": "자료에 없는 바코드가 %d종류 있습니다. 그대로 저장할까요?" % res["n_missing"]}
        overwrite = (self.get("store_mode") == "덮어쓰기")
        team = name = pos = ""
        for usr in c.execute("SELECT * FROM users"):
            if self.label_of(usr) == wk:
                team, name, pos = usr["team"], usr["name"], usr["pos"]
        with self.lock:
            if exists:
                self._remove_work(key, overwrite)
            logs = []
            tq = ta = 0
            for x in res["rows"]:
                nm = x["name"] if x["found"] else ""
                cost = to_num(x["cost"], None) if is_num(x["cost"]) else None
                price = to_num(x["price"], None) if is_num(x["price"]) else None
                amt = x["amount"]
                tq += x["qty"]
                ta += amt
                logs.append((key, dt, job, x["bc"], nm, x["spec"], x["qty"], cost, price, amt, wk))
                r = c.execute("SELECT * FROM store WHERE bc=?", (x["bc"],)).fetchone()
                if r:
                    newtot = x["qty"] if overwrite else to_num(r["total_qty"], 0) + x["qty"]
                    c.execute("UPDATE store SET name=?, spec=?, cost=?, price=?, total_qty=?, last_qty=?, last_date=?, last_job=?, cnt=? WHERE bc=?",
                              (nm or r["name"], x["spec"] or r["spec"], cost if cost is not None else r["cost"], price if price is not None else r["price"],
                               newtot, x["qty"], dt, job, to_num(r["cnt"], 0) + 1, x["bc"]))
                else:
                    c.execute("INSERT INTO store VALUES(?,?,?,?,?,?,?,?,?,?,?)", (x["bc"], nm, x["spec"], cost, price, x["qty"], x["qty"], dt, job, 1, dt))
            c.executemany("INSERT INTO worklog(wkey,date,job,bc,name,spec,qty,cost,price,amount,worker) VALUES(?,?,?,?,?,?,?,?,?,?,?)", logs)
            c.execute("INSERT INTO worklist(%s) VALUES(%s)" % (",".join(LIST_FIELDS), ",".join("?" * len(LIST_FIELDS))),
                      (key, dt, job, res["kinds"], tq, ta, len(logs), now(), team, name, pos, wk, (meta.get("memo") or "").strip()))
            c.commit()
            if d.get("clear"):
                self.scan_clear(u)
        return {"ok": True, "key": key, "n": len(logs), "store_total": c.execute("SELECT COUNT(*) FROM store").fetchone()[0]}

    def _remove_work(self, key, overwrite):
        """take a saved work out of the storage totals (the work log lines of that work are the source of truth)"""
        c = self.conn()
        lines = c.execute("SELECT bc, qty, date FROM worklog WHERE wkey=?", (key,)).fetchall()
        for ln in lines:
            r = c.execute("SELECT * FROM store WHERE bc=?", (ln["bc"],)).fetchone()
            if not r:
                continue
            cnt = to_num(r["cnt"], 0) - 1
            if cnt <= 0:
                c.execute("DELETE FROM store WHERE bc=?", (ln["bc"],))
                continue
            if overwrite:
                # latest remaining work decides
                prev = c.execute("SELECT qty,date,job FROM worklog WHERE bc=? AND wkey<>? ORDER BY date DESC, id DESC LIMIT 1", (ln["bc"], key)).fetchone()
                if prev:
                    c.execute("UPDATE store SET total_qty=?, last_qty=?, last_date=?, last_job=?, cnt=? WHERE bc=?", (prev["qty"], prev["qty"], prev["date"], prev["job"], cnt, ln["bc"]))
                else:
                    c.execute("UPDATE store SET cnt=? WHERE bc=?", (cnt, ln["bc"]))
            else:
                prev = c.execute("SELECT qty,date,job FROM worklog WHERE bc=? AND wkey<>? ORDER BY date DESC, id DESC LIMIT 1", (ln["bc"], key)).fetchone()
                tq = to_num(r["total_qty"], 0) - to_num(ln["qty"], 0)
                if prev:
                    c.execute("UPDATE store SET total_qty=?, last_qty=?, last_date=?, last_job=?, cnt=? WHERE bc=?", (tq, prev["qty"], prev["date"], prev["job"], cnt, ln["bc"]))
                else:
                    c.execute("UPDATE store SET total_qty=?, cnt=? WHERE bc=?", (tq, cnt, ln["bc"]))
        c.execute("DELETE FROM worklog WHERE wkey=?", (key,))
        c.execute("DELETE FROM worklist WHERE wkey=?", (key,))
        c.commit()

    def work_list(self, worker=None, kw=""):
        where, a = [], []
        if worker:
            where.append("worker=?")
            a.append(worker)
        kw = (kw or "").strip()
        if kw:
            like = "%" + kw.replace("%", "").replace("_", "") + "%"
            where.append("(job LIKE ? OR memo LIKE ? OR wkey LIKE ?)")
            a += [like] * 3
        q = "SELECT * FROM worklist" + (" WHERE " + " AND ".join(where) if where else "") + " ORDER BY date DESC, saved_at DESC"
        return [dict(r) for r in self.conn().execute(q, a)]

    def work_cal(self, month, worker=None):
        """달력용: 한 달(YYYY-MM) 동안 저장된 작업 목록"""
        month = str(month or "").strip()
        if not re.match(r"^\d{4}-\d{2}$", month):
            month = today()[:7]
        where, a = ["date LIKE ?"], [month + "-%"]
        if worker:
            where.append("worker=?")
            a.append(worker)
        q = "SELECT wkey,date,job,kinds,total_qty,total_amt,worker,memo,saved_at FROM worklist WHERE " + " AND ".join(where) + " ORDER BY date, saved_at"
        return {"month": month, "rows": [dict(r) for r in self.conn().execute(q, a)]}

    def work_tags(self):
        """저장된 메모에 들어 있는 #해시태그 모음 (많이 쓴 순)"""
        cnt = {}
        for (m,) in self.conn().execute("SELECT memo FROM worklist WHERE memo<>''"):
            for t in re.findall(r"#[^\s#]+", m or ""):
                cnt[t] = cnt.get(t, 0) + 1
        return [{"tag": t, "n": n} for t, n in sorted(cnt.items(), key=lambda x: (-x[1], x[0]))][:60]

    def work_memo_set(self, u, key, memo):
        w = self.conn().execute("SELECT * FROM worklist WHERE wkey=?", (key,)).fetchone()
        if not w:
            raise AppError("선택한 작업을 찾을 수 없습니다.")
        if u["role"] != "admin" and (w["worker"] or "") != self.label_of(u):
            raise AppError("다른 작업자의 작업 메모는 고칠 수 없습니다. (관리자 또는 작업한 본인만 가능)", 403)
        self.conn().execute("UPDATE worklist SET memo=? WHERE wkey=?", (str(memo or "").strip()[:200], key))
        self.conn().commit()
        return {"ok": True}

    def work_view(self, key):
        c = self.conn()
        w = c.execute("SELECT * FROM worklist WHERE wkey=?", (key,)).fetchone()
        if not w:
            raise AppError("선택한 작업을 찾을 수 없습니다.")
        rows = [dict(r) for r in c.execute("SELECT bc,name,spec,qty,cost,price,amount FROM worklog WHERE wkey=? ORDER BY id", (key,))]
        return {"work": dict(w), "rows": rows}

    def load_work(self, u, key, replace_ok=False):
        v = self.work_view(key)
        n = self.conn().execute("SELECT COUNT(*) FROM scan_rows WHERE user_id=?", (u["id"],)).fetchone()[0]
        if n and not replace_ok:
            return {"need": "replace", "message": "스캔입력에 이미 %d줄이 있습니다. 지우고 '%s' 작업을 불러올까요?" % (n, key)}
        c = self.conn()
        c.execute("DELETE FROM scan_rows WHERE user_id=?", (u["id"],))
        c.executemany("INSERT INTO scan_rows(user_id,bc,qty) VALUES(?,?,?)", [(u["id"], r["bc"], r["qty"]) for r in v["rows"]])
        self.scan_meta(u)
        w = v["work"]
        c.execute("UPDATE scan_meta SET job=?, date=?, worker=?, memo=? WHERE user_id=?", (w["job"], w["date"], w["worker"], w["memo"] or "", u["id"]))
        c.commit()
        return {"ok": True, "n": len(v["rows"])}

    def delete_work(self, u, key):
        w = self.conn().execute("SELECT * FROM worklist WHERE wkey=?", (key,)).fetchone()
        if not w:
            raise AppError("선택한 작업을 찾을 수 없습니다.")
        if u["role"] != "admin" and (w["worker"] or "") != self.label_of(u):
            raise AppError("다른 작업자의 작업은 삭제할 수 없습니다. (관리자 또는 작업한 본인만 삭제 가능)", 403)
        with self.lock:
            self._remove_work(key, self.get("store_mode") == "덮어쓰기")
        return {"ok": True}

    # ------------------------------------------------------------ searches
    def search_store(self, kw, limit=300):
        kw = kw.strip()
        if not kw:
            return {"rows": [], "count": 0, "qty": 0}
        like = "%" + kw.replace("%", "").replace("_", "") + "%"
        c = self.conn()
        rows = c.execute("SELECT * FROM store WHERE bc LIKE ? OR name LIKE ? OR spec LIKE ? ORDER BY bc LIMIT ?", (like, like, like, limit)).fetchall()
        cnt = c.execute("SELECT COUNT(*), COALESCE(SUM(total_qty),0) FROM store WHERE bc LIKE ? OR name LIKE ? OR spec LIKE ?", (like, like, like)).fetchone()
        return {"rows": [dict(r) for r in rows], "count": cnt[0], "qty": cnt[1]}

    def search_log(self, kw="", d1="", d2="", worker="", limit=1000):
        kw = kw.strip()
        if not (kw or d1 or d2 or worker):
            raise AppError("검색어·기간·작업자 중 하나 이상을 정하세요.")
        where, a = [], []
        if kw:
            like = "%" + kw + "%"
            where.append("(bc LIKE ? OR name LIKE ? OR job LIKE ? OR spec LIKE ? OR wkey IN (SELECT wkey FROM worklist WHERE memo LIKE ?))")
            a += [like] * 5
        if d1:
            where.append("date >= ?")
            a.append(d1)
        if d2:
            where.append("date <= ?")
            a.append(d2)
        if worker:
            where.append("worker = ?")
            a.append(worker)
        w = " AND ".join(where)
        c = self.conn()
        rows = c.execute("SELECT worklog.*, (SELECT memo FROM worklist WHERE worklist.wkey=worklog.wkey) AS memo FROM worklog WHERE %s ORDER BY date DESC, id DESC LIMIT ?" % w, a + [limit]).fetchall()
        cnt = c.execute("SELECT COUNT(*), COALESCE(SUM(qty),0) FROM worklog WHERE %s" % w, a).fetchone()
        return {"rows": [dict(r) for r in rows], "count": cnt[0], "qty": cnt[1]}

    # ------------------------------------------------------------ edit product (DB_backup) / price lookup
    def price_lookup(self, bc, kind=None):
        bc = bc.strip()
        if not bc:
            raise AppError("바코드를 입력하세요.")
        cols = self.db_cols()
        kind = kind if kind in cols else (self.get("price_kind") if self.get("price_kind") in cols else self.get("map_price"))
        out = {"bc": bc, "digit_bad": self.check_digits(bc), "found": False, "name": "", "price": None, "kind": kind, "src": ""}
        cm, cols = self.col_map()
        info = self.db_find(bc, cm)
        if info:
            out.update(found=True, name=info["name"], src="DB", dups=info.get("dups", 1))
            rl = self.dup_rule()
            if info.get("dups", 1) > 1 and 0 <= rl[0] < len(info["row"]):
                out["dup_val"] = cell_text(info["row"][rl[0]])
            j = next((i for i, c in enumerate(cols) if norm(c) == norm(kind)), -1)
            out["price"] = info["row"][j] if 0 <= j < len(info["row"]) else None
            vc, vi = self._view_idx()
            out["extra"] = [{"t": c, "v": v} for c, v in zip(vc, self._vals(info["row"], vi))]
        if out["price"] in (None, "") and self.get("lookup_mode") != MODES[1]:
            m = self.master_find(bc)
            if m:
                if not out["found"]:
                    out.update(found=True, name=m["name"] or "", src="백업")
                mm = re.fullmatch(r"판매가\s*(\d{1,2})", kind.strip())
                key = {"입고단가": "cost", "판매가": "price", "소비자가": "cons"}.get(kind) or ("p" + mm.group(1) if mm and 1 <= int(mm.group(1)) <= 10 else "")
                out["price"] = m.get(key) if key else None
        return out

    # ------------------------------------------------------------ grids (editable tables)
    def grid_def(self, table):
        if table == "db":
            return self.db_cols(), None
        if table == "master":
            return MASTER_COLS, MASTER_FIELDS
        if table == "store":
            return STORE_COLS, STORE_FIELDS
        if table == "log":
            return LOG_COLS, LOG_FIELDS
        if table == "list":
            return LIST_COLS, LIST_FIELDS
        raise AppError("알 수 없는 표입니다.")

    def grid_page(self, table, q="", page=1, size=100, sort=None, desc=False):
        c = self.conn()
        cols, fields = self.grid_def(table)
        q = (q or "").strip()
        size = max(10, min(int(size), 500))
        page = max(1, int(page))
        off = (page - 1) * size
        like = "%" + q.replace("%", "").replace("_", "") + "%"
        if table == "db":
            w = " WHERE d LIKE ?" if q else ""
            a = [like] if q else []
            total = c.execute("SELECT COUNT(*) FROM db_rows" + w, a).fetchone()[0]
            rows = [{"id": r["id"], "v": json.loads(r["d"])} for r in c.execute("SELECT id,d FROM db_rows%s ORDER BY id LIMIT ? OFFSET ?" % w, a + [size, off])]
            ncol = len(cols)
            for r in rows:
                r["v"] = (r["v"] + [None] * ncol)[:ncol]
            return {"cols": cols, "rows": rows, "total": total, "page": page, "size": size}
        tbl = {"master": "master", "store": "store", "log": "worklog", "list": "worklist"}[table]
        keycol = {"master": "bc", "store": "bc", "log": "id", "list": "wkey"}[table]
        sel = ",".join(fields)
        where, a = "", []
        if q:
            sc = {"master": ["bc", "name", "spec"], "store": ["bc", "name", "spec", "last_job"], "log": ["wkey", "bc", "name", "worker"], "list": ["wkey", "worker"]}[table]
            where = " WHERE " + " OR ".join("%s LIKE ?" % x for x in sc)
            a = [like] * len(sc)
        order = {"master": "rowid", "store": "rowid", "log": "id DESC", "list": "date DESC, saved_at DESC"}[table]
        if sort in fields:
            order = "%s %s" % (sort, "DESC" if desc else "ASC")
        total = c.execute("SELECT COUNT(*) FROM %s%s" % (tbl, where), a).fetchone()[0]
        rows = [{"id": r["__k"], "v": [r[f] for f in fields]} for r in
                c.execute("SELECT %s, %s AS __k FROM %s%s ORDER BY %s LIMIT ? OFFSET ?" % (sel, keycol, tbl, where, order), a + [size, off])]
        return {"cols": cols, "rows": rows, "total": total, "page": page, "size": size}

    def grid_update(self, table, updates, u):
        """updates: [{id, col(index), value}]"""
        c = self.conn()
        cols, fields = self.grid_def(table)
        if table in ("store", "log", "list") and u["role"] != "admin":
            raise AppError("이 표는 관리자만 고칠 수 있습니다.", 403)
        if table == "list":
            raise AppError("작업목록은 직접 고칠 수 없습니다. 작업 삭제 기능을 이용하세요.")
        n = 0
        with self.lock:
            if table == "db":
                cm = self.col_map()[0]
                touched = {}
                for up in updates:
                    rid, ci, val = up["id"], int(up["col"]), up["value"]
                    if ci < 0 or ci >= len(cols):
                        continue
                    if rid not in touched:
                        r = c.execute("SELECT d FROM db_rows WHERE id=?", (rid,)).fetchone()
                        if not r:
                            continue
                        d = json.loads(r[0])
                        d = (d + [None] * len(cols))[:len(cols)]
                        touched[rid] = d
                    v2 = self._cellval(val)
                    if isinstance(v2, str) and ci not in (cm["bc"], cm["name"], cm["spec"]) and is_num(v2) and not (len(v2) > 1 and v2.startswith("0") and not v2.startswith("0.")):
                        v2 = to_num(v2)
                    touched[rid][ci] = v2
                for rid, d in touched.items():
                    bc = bc_text(d[cm["bc"]]) if cm["bc"] >= 0 else ""
                    if cm["bc"] >= 0:
                        d[cm["bc"]] = bc
                    c.execute("UPDATE db_rows SET bc=?, d=? WHERE id=?", (bc, json.dumps(d, ensure_ascii=False), rid))
                    n += 1
            else:
                tbl = {"master": "master", "store": "store", "log": "worklog"}[table]
                keycol = {"master": "bc", "store": "bc", "log": "id"}[table]
                numeric = {"master": {"cost", "price", "cons"} | {"p%d" % i for i in range(1, 11)}, "store": {"cost", "price", "total_qty", "last_qty", "cnt"},
                           "log": {"qty", "cost", "price", "amount"}}[table]
                for up in updates:
                    ci = int(up["col"])
                    if ci < 0 or ci >= len(fields):
                        continue
                    f = fields[ci]
                    val = up["value"]
                    if table == "master" and f in ("first_saved", "last_updated"):
                        continue
                    if f in numeric:
                        if val in (None, ""):
                            val = None
                        elif not is_num(val):
                            raise AppError("'%s' 칸에는 숫자만 입력할 수 있습니다." % cols[ci])
                        else:
                            val = to_num(val)
                    else:
                        val = "" if val is None else str(val).strip()
                    if table == "master" and f == "bc":
                        if not val:
                            raise AppError("바코드를 비울 수 없습니다.")
                        if c.execute("SELECT 1 FROM master WHERE bc=? AND bc<>?", (val, up["id"])).fetchone():
                            raise AppError("이미 있는 바코드입니다: " + val)
                    c.execute("UPDATE %s SET %s=? WHERE %s=?" % (tbl, f, keycol), (val, up["id"]))
                    if table == "master" and f != "bc":
                        c.execute("UPDATE master SET last_updated=? WHERE bc=?", (today(), up["id"]))
                    n += 1
            c.commit()
        return {"updated": n}

    def _cellval(self, v):
        if v is None:
            return None
        if isinstance(v, (int, float)):
            return v
        s = str(v)
        if s == "":
            return None
        return s

    def grid_add(self, table, u):
        c = self.conn()
        if table == "db":
            cols = self.db_cols()
            if not cols:
                raise AppError("DB에 열(제목)이 없습니다. 먼저 [엑셀 파일 불러오기]나 붙여넣기로 제목줄이 있는 자료를 넣으세요.")
            cur = c.execute("INSERT INTO db_rows(bc,d) VALUES('',?)", (json.dumps([None] * len(cols)),))
            c.commit()
            return {"id": cur.lastrowid}
        if table == "master":
            k = "__new__%d" % int(datetime.datetime.now().timestamp() * 1000)
            c.execute("INSERT INTO master(bc, first_saved, last_updated) VALUES(?,?,?)", (k, today(), today()))
            c.commit()
            return {"id": k}
        raise AppError("이 표에는 줄을 추가할 수 없습니다.")

    def grid_delete(self, table, ids, u):
        c = self.conn()
        if table in ("store", "log", "list") and u["role"] != "admin":
            raise AppError("이 표는 관리자만 고칠 수 있습니다.", 403)
        if table == "list":
            raise AppError("작업목록은 [작업 삭제]로 지우세요.")
        tbl = {"db": ("db_rows", "id"), "master": ("master", "bc"), "store": ("store", "bc"), "log": ("worklog", "id")}[table]
        c.executemany("DELETE FROM %s WHERE %s=?" % tbl, [(i,) for i in ids])
        c.commit()
        return {"deleted": len(ids)}

    # ------------------------------------------------------------ DB import (paste / xlsx)
    def _hdr_row(self, rows):
        """pick the header row (first 10 rows) with the most known names; returns index"""
        known = {norm(x) for x in self.db_cols()} | {norm(self.get("map_" + k)) for k in ("bc", "name", "spec", "cost", "price", "qty")} | {norm(x) for x in MASTER_COLS}
        best, bi = 0, 0
        for i, r in enumerate(rows[:10]):
            n = sum(1 for x in r if x not in (None, "") and norm(x) in known)
            if norm(self.get("map_bc")) in [norm(x) for x in r if x not in (None, "")]:
                n += 1000
            if n > best:
                best, bi = n, i
        if best < 1000 and best < 2:
            raise AppError("제목줄에서 '%s' 열을 찾지 못했습니다. 엑셀의 제목줄(바코드, 상품명 …)부터 선택해서 붙여넣으세요." % self.get("map_bc"))
        return bi

    def db_import_rows(self, hdr, rows_iter, mode="add", add_new_cols=True):
        """hdr: list of header texts; rows_iter: iterable of lists. mode add|replace"""
        c = self.conn()
        with self.lock:
            cols = self.db_cols()
            if mode == "replace" or not cols:
                c.execute("DELETE FROM db_rows")
                cols = [str(h).strip() if h not in (None, "") else "" for h in hdr]
                # drop trailing empty headers
                while cols and not cols[-1]:
                    cols.pop()
                tgt = list(range(len(cols)))
                badcols = []
                self.put("db_cols", json.dumps(cols, ensure_ascii=False))
            else:
                idx = {norm(x): i for i, x in enumerate(cols)}
                tgt = []
                badcols = []
                for h in hdr:
                    k = norm(h)
                    if not k:
                        tgt.append(-1)
                    elif k in idx:
                        tgt.append(idx[k])
                    elif add_new_cols:
                        cols.append(str(h).strip())
                        idx[k] = len(cols) - 1
                        tgt.append(idx[k])
                        badcols.append(str(h).strip())
                    else:
                        tgt.append(-1)
                        badcols.append(str(h).strip())
                if len(cols) != len(self.db_cols()):
                    self.put("db_cols", json.dumps(cols, ensure_ascii=False))
                    # widen existing rows lazily (grid pads missing cells)
            cm = self.col_map()[0]
            ncol = len(cols)
            bci = cm["bc"]
            if bci < 0:
                raise AppError("DB 제목에서 '%s' 열을 찾지 못했습니다. 설정에서 바코드 열 이름을 확인하세요." % self.get("map_bc"))
            added = skipped = 0
            batch = []
            for r in rows_iter:
                d = [None] * ncol
                for j, v in enumerate(r):
                    if j < len(tgt) and tgt[j] >= 0 and v not in (None, ""):
                        d[tgt[j]] = v if isinstance(v, (int, float)) else str(v)
                bc = bc_text(d[bci])
                if not bc:
                    skipped += 1
                    continue
                d[bci] = bc
                batch.append((bc, json.dumps(d, ensure_ascii=False)))
                added += 1
                if len(batch) >= 20000:
                    c.executemany("INSERT INTO db_rows(bc,d) VALUES(?,?)", batch)
                    batch = []
            if batch:
                c.executemany("INSERT INTO db_rows(bc,d) VALUES(?,?)", batch)
            c.commit()
        return {"added": added, "skipped": skipped, "new_cols": badcols, "cols": cols}

    def db_import_paste(self, text, mode="add"):
        lines = [ln for ln in text.replace("\r\n", "\n").replace("\r", "\n").split("\n")]
        rows = [[(x if x != "" else None) for x in ln.split("\t")] for ln in lines if ln.strip()]
        if len(rows) < 2:
            raise AppError("붙여넣은 내용이 없습니다. 제목줄을 포함해서 복사해 붙여넣으세요.")
        hi = self._hdr_row(rows)
        return self.db_import_rows(rows[hi], (self._numify(r) for r in rows[hi + 1:]), mode)

    def _numify(self, r):
        out = []
        for v in r:
            if isinstance(v, str):
                s = v.replace(",", "").strip()
                if re.fullmatch(r"-?\d+(\.\d+)?", s) and not (len(s) > 1 and s.startswith("0") and not s.startswith("0.")) and len(s) < 12:
                    v = to_num(s)
            out.append(v)
        return out

    def db_import_xlsx(self, src, sheet=None, mode="add"):
        wb = xlsxio.Workbook(src)
        try:
            names = wb.sheet_names()
            sheet = sheet if sheet in names else names[0]
            head = []
            gen = wb.rows(sheet)
            for rn, r in gen:
                head.append(r)
                if len(head) >= 10:
                    break
            hi = self._hdr_row(head)

            def rest():
                for r in head[hi + 1:]:
                    yield r
                for rn, r in gen:
                    yield r
            return self.db_import_rows(head[hi], rest(), mode)
        finally:
            wb.close()

    def db_clear(self):
        c = self.conn()
        c.execute("DELETE FROM db_rows")
        c.commit()

    def db_export(self, inline=True):
        cols = self.db_cols()

        def gen():
            yield cols
            for r in self.conn().execute("SELECT d FROM db_rows ORDER BY id"):
                d = json.loads(r[0])
                yield [(cell_text(x) if isinstance(x, str) else x) for x in d]
        return {"name": "DB", "rows": gen(), "inline": True, "text_cols": [self.col_map()[0]["bc"]], "header_rows": 1}

    def db_export_bytes(self, fields, fmt="xlsx"):
        """DB 를 고른 필드(없으면 전부)로 xlsx/csv 바이트로 만든다"""
        cols = self.db_cols()
        idx = [i for i, c in enumerate(cols) if not fields or c in fields]
        if fields:
            idx = [cols.index(f) for f in fields if f in cols]
        if not idx:
            raise AppError("내보낼 필드를 하나 이상 고르세요.")
        bci = self.col_map()[0]["bc"]
        hdr = [cols[i] for i in idx]
        c = self.conn()

        def gen():
            for r in c.execute("SELECT d FROM db_rows ORDER BY id"):
                d = json.loads(r[0])
                yield [((cell_text(d[i]) if isinstance(d[i], str) else d[i]) if i < len(d) else None) for i in idx]
        if fmt == "csv":
            import csv
            bio = io.StringIO()
            w = csv.writer(bio, lineterminator="\r\n")
            w.writerow(hdr)
            for row in gen():
                w.writerow(["" if v is None else v for v in row])
            return ("\ufeff" + bio.getvalue()).encode("utf-8")
        return xlsxio.build_xlsx([{"name": "DB", "rows": [hdr] + list(gen()), "text_cols": [j for j, i in enumerate(idx) if i == bci], "header_rows": 1}])

    # ------------------------------------------------------------ master (DB_backup)
    def db_to_master(self):
        """[DB_백업에 저장]: DB rows -> master (same barcode updated, new added)"""
        cm, cols = self.col_map()
        if cm["bc"] < 0:
            raise AppError("DB에 '%s' 열이 없습니다." % self.get("map_bc"))
        nm = {norm(x): i for i, x in enumerate(cols)}
        pi = [nm.get(norm(x), -1) for x in PRICE_NAMES]
        c = self.conn()
        t = today()
        n = new = 0
        before = c.execute("SELECT COUNT(*) FROM master").fetchone()[0]
        batch = []
        skip = self.dup_skip_ids()
        for r in c.execute("SELECT d,id FROM db_rows ORDER BY id"):
            if r[1] in skip:
                continue
            d = json.loads(r[0])

            def g(i):
                if i < 0 or i >= len(d):
                    return None
                v = d[i]
                return None if v in (None, "") else v
            bc = bc_text(g(cm["bc"]))
            if not bc:
                continue

            def num(i):
                v = g(i)
                return to_num(v) if v is not None and is_num(v) else None
            row = [bc, cell_text(g(cm["name"])) or None, cell_text(g(cm["spec"])) or None, num(cm["cost"]), num(cm["price"]), t, t] + [num(i) for i in pi]
            batch.append(row)
            n += 1
            if len(batch) >= 20000:
                self._upsert_master(batch)
                batch = []
        if batch:
            self._upsert_master(batch)
        after = c.execute("SELECT COUNT(*) FROM master").fetchone()[0]
        return {"rows": n, "new": after - before, "updated": n - (after - before), "total": after}

    def master_edit_save(self, d):
        """상품 조회수정에서 DB_백업 한 줄을 고치거나 새로 등록 (없으면 추가, 있으면 입력한 항목만 갱신)"""
        bc = bc_text(str(d.get("bc", "")).strip())
        if not bc:
            raise AppError("바코드를 입력하세요.")
        vals = d.get("values") or {}
        keys = ["name", "spec", "cost", "price", "cons"] + ["p%d" % i for i in range(1, 11)]
        c = self.conn()
        with self.lock:
            old = c.execute("SELECT * FROM master WHERE bc=?", (bc,)).fetchone()
            new = {}
            for k in keys:
                if k not in vals:
                    continue
                v = str(vals[k]).strip() if vals[k] is not None else ""
                if k in ("name", "spec"):
                    new[k] = v or None
                elif v == "":
                    new[k] = None
                elif is_num(v):
                    new[k] = to_num(v)
                else:
                    raise AppError("숫자가 아닌 값이 있습니다: %s" % v)
            t = today()
            if old:
                if new:
                    sets = ",".join("%s=?" % k for k in new) + ",last_updated=?"
                    c.execute("UPDATE master SET %s WHERE bc=?" % sets, list(new.values()) + [t, bc])
            else:
                row = {k: new.get(k) for k in keys}
                c.execute("INSERT INTO master(bc,name,spec,cost,price,first_saved,last_updated,cons,p1,p2,p3,p4,p5,p6,p7,p8,p9,p10) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                          [bc, row["name"], row["spec"], row["cost"], row["price"], t, t, row["cons"]] + [row["p%d" % i] for i in range(1, 11)])
            c.commit()
        return {"ok": True, "created": not old}

    def _upsert_master(self, batch):
        c = self.conn()
        c.executemany("""INSERT INTO master(bc,name,spec,cost,price,first_saved,last_updated,cons,p1,p2,p3,p4,p5,p6,p7,p8,p9,p10)
            VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
            ON CONFLICT(bc) DO UPDATE SET name=COALESCE(excluded.name,name), spec=COALESCE(excluded.spec,spec), cost=COALESCE(excluded.cost,cost),
              price=COALESCE(excluded.price,price), last_updated=excluded.last_updated, cons=COALESCE(excluded.cons,cons),
              p1=COALESCE(excluded.p1,p1),p2=COALESCE(excluded.p2,p2),p3=COALESCE(excluded.p3,p3),p4=COALESCE(excluded.p4,p4),p5=COALESCE(excluded.p5,p5),
              p6=COALESCE(excluded.p6,p6),p7=COALESCE(excluded.p7,p7),p8=COALESCE(excluded.p8,p8),p9=COALESCE(excluded.p9,p9),p10=COALESCE(excluded.p10,p10)""", batch)
        c.commit()

    def master_import_rows(self, hdr, rows_iter, mode="merge"):
        idx = {norm(x): i for i, x in enumerate(MASTER_COLS)}
        tgt = [idx.get(norm(h), -1) for h in hdr]
        if 0 not in tgt:
            raise AppError("제목줄에 '바코드' 열이 없습니다.")
        c = self.conn()
        if mode == "replace":
            c.execute("DELETE FROM master")
        t = today()
        batch = []
        added = skipped = 0
        before = c.execute("SELECT COUNT(*) FROM master").fetchone()[0]
        for r in rows_iter:
            vals = [None] * 18
            for j, v in enumerate(r):
                if j < len(tgt) and tgt[j] >= 0 and v not in (None, ""):
                    vals[tgt[j]] = v
            bc = bc_text(vals[0])
            if not bc:
                skipped += 1
                continue

            def num(v):
                return to_num(v) if v is not None and is_num(v) else None
            row = [bc, cell_text(vals[1]) or None, cell_text(vals[2]) or None, num(vals[3]), num(vals[4]),
                   cell_text(vals[5]) or t, cell_text(vals[6]) or t, num(vals[7])] + [num(vals[8 + i]) for i in range(10)]
            batch.append(row)
            added += 1
            if len(batch) >= 20000:
                self._upsert_master(batch)
                batch = []
        if batch:
            self._upsert_master(batch)
        after = c.execute("SELECT COUNT(*) FROM master").fetchone()[0]
        return {"rows": added, "skipped": skipped, "new": after - before if mode != "replace" else after, "total": after}

    def master_import_xlsx(self, src, sheet=None, mode="merge"):
        wb = xlsxio.Workbook(src)
        try:
            names = wb.sheet_names()
            if sheet not in names:
                sheet = "DB_백업" if "DB_백업" in names else names[0]
            gen = wb.rows(sheet)
            head = None
            for rn, r in gen:
                if any(norm(x) == "바코드" or "바코드" in norm(x) for x in r if x not in (None, "")):
                    head = r
                    break
            if head is None:
                raise AppError("제목줄에 '바코드' 열이 없습니다.")
            head = [("바코드" if "바코드" in norm(x) else x) for x in head]
            return self.master_import_rows(head, gen_vals(gen), mode)
        finally:
            wb.close()

    def master_dedup(self):
        return {"removed": 0, "note": "DB_백업은 바코드가 기본키라서 중복이 생기지 않습니다."}

    def master_export(self):
        def gen():
            yield MASTER_COLS
            for r in self.conn().execute("SELECT " + ",".join(MASTER_FIELDS) + " FROM master ORDER BY rowid"):
                yield list(r)
        return {"name": "DB_백업", "rows": gen(), "inline": True, "text_cols": [0], "header_rows": 1}

    def master_clear(self):
        self.conn().execute("DELETE FROM master")
        self.conn().commit()

    def master_sort(self, key="bc"):
        """rebuild master ordered by barcode"""
        c = self.conn()
        with self.lock:
            rows = c.execute("SELECT * FROM master ORDER BY %s" % ("bc" if key == "bc" else "name")).fetchall()
            c.execute("DELETE FROM master")
            c.executemany("INSERT INTO master VALUES(%s)" % ",".join("?" * 18), [tuple(r) for r in rows])
            c.commit()
        return {"total": len(rows)}

    # ------------------------------------------------------------ mobile file (for the phone app) / import from phone
    def mobile_xlsx(self, include_master=True, dest=None):
        cm, cols = self.col_map()
        nm = {norm(x): i for i, x in enumerate(cols)}
        extra = ["매입사"] + PRICE_NAMES
        ei = [nm.get(norm(x), -1) for x in extra]
        base = [cm[k] for k in ("bc", "name", "spec", "cost", "price", "qty")]
        hdb = ["바코드", "상품명", "규격", "입고단가", "판매가", "입고수량"]
        use_extra = [(h, i) for h, i in zip(extra, ei) if i >= 0]
        hdb += [h for h, _ in use_extra]
        idxs = base + [i for _, i in use_extra]
        n_db = self.conn().execute("SELECT COUNT(*) FROM db_rows").fetchone()[0] - len(self.dup_skip_ids())
        n_bk = self.conn().execute("SELECT COUNT(*) FROM master").fetchone()[0] if include_master else 0
        if n_db + n_bk == 0:
            raise AppError("DB와 DB_백업에 자료가 없어서 모바일용 파일을 만들 수 없습니다.")

        def dbgen():
            yield hdb
            skip = self.dup_skip_ids()
            for r in self.conn().execute("SELECT d,id FROM db_rows ORDER BY id"):
                if r[1] in skip:
                    continue
                d = json.loads(r[0])
                out = []
                for k, i in enumerate(idxs):
                    v = d[i] if 0 <= i < len(d) else None
                    if k in (0, 1, 2):
                        v = cell_text(v)
                    out.append(v)
                if out[0]:
                    yield out

        def bkgen():
            yield ["바코드", "상품명", "규격", "입고단가", "판매가", "소비자가"] + ["판매가 %d" % i for i in range(1, 11)]
            for r in self.conn().execute("SELECT bc,name,spec,cost,price,cons,p1,p2,p3,p4,p5,p6,p7,p8,p9,p10 FROM master ORDER BY rowid"):
                yield list(r)
        scan = [["모바일 스캔 (PC 재고관리에서 생성)"], ["작업명", "", "일자", today(), "작업자", ""], ["※ [바코드] 칸에 스캔(입력)하세요. 작업이 끝나면 PC 재고관리의 [모바일 다운로드]로 읽습니다."],
                ["번호", "바코드 (여기에 입력)", "수량"]]
        sheets = [{"name": "스캔", "rows": scan, "widths": [6, 24, 8], "text_cols": [1], "header_rows": 4},
                  {"name": "DB", "rows": dbgen(), "inline": True, "text_cols": [0, 1, 2], "widths": [16, 30, 11, 11, 11, 11]}]
        if include_master:
            sheets.append({"name": "DB_백업", "rows": bkgen(), "inline": True, "text_cols": [0, 1, 2], "widths": [16, 30, 11, 11, 11, 11]})
        data = xlsxio.build_xlsx(sheets, dest)
        return data, n_db, n_bk

    # ---- 모바일 파일 자동 저장 (예약) ----
    def auto_get(self):
        return {k: self.get(k) for k in ("auto_on", "auto_time", "auto_dir", "auto_prefix", "auto_keep", "auto_master", "auto_last", "auto_msg")}

    def auto_save(self, d):
        t = str(d.get("auto_time", self.get("auto_time"))).strip()
        if not re.match(r"^([01]?\d|2[0-3]):[0-5]\d$", t):
            raise AppError("시간은 06:30 처럼 입력하세요. (24시간 형식)")
        h, m = t.split(":")
        pre = re.sub(r'[\\/:*?"<>|]', "", str(d.get("auto_prefix", "")).strip()) or "재고관리Python_auto"
        keep = str(d.get("auto_keep", "7")).strip()
        if not keep.isdigit():
            raise AppError("보관 개수는 숫자(0 = 지우지 않음)로 입력하세요.")
        dr = str(d.get("auto_dir", "")).strip()
        on = "1" if str(d.get("auto_on", "0")) in ("1", "true", "True") else "0"
        if on == "1":
            if not dr:
                raise AppError("저장할 폴더를 정하세요.")
            try:
                os.makedirs(dr, exist_ok=True)
                tp = os.path.join(dr, ".w%s.tmp" % secrets.token_hex(3))
                open(tp, "wb").close()
                os.remove(tp)
            except OSError as e:
                raise AppError("이 폴더에는 저장할 수 없습니다: %s" % e)
        for k, v in (("auto_on", on), ("auto_time", "%02d:%s" % (int(h), m)), ("auto_dir", dr), ("auto_prefix", pre),
                     ("auto_keep", keep), ("auto_master", "1" if str(d.get("auto_master", "1")) in ("1", "true", "True") else "0")):
            self.put(k, v)
        return self.auto_get()

    def auto_run(self, manual=False):
        """예약 시간이 되었거나 [지금 저장]을 눌렀을 때 모바일 파일을 폴더에 저장. 결과 메시지 반환"""
        dr = self.get("auto_dir")
        today = datetime.date.today().strftime("%Y%m%d")
        try:
            if not dr:
                raise AppError("저장 폴더가 정해지지 않았습니다.")
            os.makedirs(dr, exist_ok=True)
            pre = self.get("auto_prefix") or "재고관리Python_auto"
            dest = os.path.join(dr, "%s_%s.xlsx" % (pre, today))
            tmp = dest + ".part"
            _, n_db, n_bk = self.mobile_xlsx(self.get("auto_master") == "1", tmp)
            os.replace(tmp, dest)
            keep = int(self.get("auto_keep") or 0)
            if keep > 0:
                pat = re.compile("^" + re.escape(pre) + r"_\d{8}\.xlsx$")
                old = sorted(f for f in os.listdir(dr) if pat.match(f))
                for f in old[:-keep]:
                    try:
                        os.remove(os.path.join(dr, f))
                    except OSError:
                        pass
            msg = "%s 저장 완료: %s (DB %s줄, DB_백업 %s줄)" % (now(), dest, format(n_db, ","), format(n_bk, ","))
            ok = True
        except Exception as e:
            msg = "%s 실패: %s" % (now(), getattr(e, "msg", None) or e)
            ok = False
        self.put("auto_msg", msg)
        if ok or not manual:
            self.put("auto_last", datetime.date.today().isoformat())
        return {"ok": ok, "msg": msg}

    # ------------------------------------------------------------ 자료 파일 자동 백업 (매일 지정 시각, NAS·USB 폴더 등)
    def bk_get(self):
        return {k: self.get(k) for k in ("bk_on", "bk_time", "bk_dir", "bk_keep", "bk_last", "bk_msg")}

    def bk_save(self, d):
        t = str(d.get("bk_time", self.get("bk_time"))).strip()
        if not re.match(r"^([01]?\d|2[0-3]):[0-5]\d$", t):
            raise AppError("시간은 18:30 처럼 입력하세요. (24시간 형식)")
        h, m = t.split(":")
        keep = str(d.get("bk_keep", "14")).strip()
        if not keep.isdigit():
            raise AppError("보관 개수는 숫자(0 = 지우지 않음)로 입력하세요.")
        dr = str(d.get("bk_dir", "")).strip()
        on = "1" if str(d.get("bk_on", "0")) in ("1", "true", "True") else "0"
        if on == "1":
            if not dr:
                raise AppError("백업을 저장할 폴더를 정하세요.")
            if os.path.normcase(os.path.abspath(dr)) == os.path.normcase(os.path.abspath(os.path.dirname(self.path))):
                raise AppError("자료 폴더 자체에는 백업할 수 없습니다. 다른 폴더를 고르세요.")
            try:
                os.makedirs(dr, exist_ok=True)
                tp = os.path.join(dr, ".w%s.tmp" % secrets.token_hex(3))
                open(tp, "wb").close()
                os.remove(tp)
            except OSError as e:
                raise AppError("이 폴더에는 저장할 수 없습니다: %s" % e)
        for k, v in (("bk_on", on), ("bk_time", "%02d:%s" % (int(h), m)), ("bk_dir", dr), ("bk_keep", keep)):
            self.put(k, v)
        return self.bk_get()

    BK_PAT = re.compile(r"^재고관리_자동백업_\d{8}_\d{4}\.db$")

    def bk_run(self, manual=False):
        dr = self.get("bk_dir")
        try:
            if not dr:
                raise AppError("백업 폴더가 정해지지 않았습니다.")
            os.makedirs(dr, exist_ok=True)
            dest = os.path.join(dr, "재고관리_자동백업_%s.db" % time.strftime("%Y%m%d_%H%M"))
            part = dest + ".part"
            if os.path.exists(part):
                os.remove(part)
            self.backup_db_file(part)               # SQLite 정식 복사: 쓰는 중에도 항상 온전한 상태로 만들어짐
            chk = sqlite3.connect(part)
            try:
                ok = chk.execute("PRAGMA quick_check").fetchone()[0]
                n = chk.execute("SELECT COUNT(*) FROM db_rows").fetchone()[0]
                m = chk.execute("SELECT COUNT(*) FROM master").fetchone()[0]
            finally:
                chk.close()
            if ok != "ok":
                os.remove(part)
                raise AppError("백업 파일 검사에서 문제가 발견되어 저장하지 않았습니다. 자료 파일이 손상됐을 수 있습니다.")
            os.replace(part, dest)
            keep = int(self.get("bk_keep") or 0)
            if keep > 0:
                for f in sorted(f for f in os.listdir(dr) if self.BK_PAT.match(f))[:-keep]:
                    try:
                        os.remove(os.path.join(dr, f))
                    except OSError:
                        pass
            msg = "%s 백업 완료: %s (DB %s줄, DB_백업 %s줄)" % (now(), dest, format(n, ","), format(m, ","))
            good = True
        except Exception as e:
            msg = "%s 백업 실패: %s" % (now(), getattr(e, "msg", None) or e)
            good = False
        self.put("bk_msg", msg)
        if good or not manual:
            self.put("bk_last", datetime.date.today().isoformat())
        return {"ok": good, "msg": msg}

    def bk_due(self):
        if self.get("bk_on") != "1":
            return False
        n = datetime.datetime.now()
        if self.get("bk_last") == n.date().isoformat():
            return False
        return n.strftime("%H:%M") >= self.get("bk_time")

    def auto_due(self):
        if self.get("auto_on") != "1":
            return False
        n = datetime.datetime.now()
        if self.get("auto_last") == n.date().isoformat():
            return False
        return n.strftime("%H:%M") >= self.get("auto_time")

    @staticmethod
    def job_from_filename(name):
        """스캐너앱 파일 이름 '작업명_20261125_2.xlsx' → (작업명, 'YYYY-MM-DD').  해당 모양이 아니면 ('', '')"""
        base = os.path.basename(str(name or ""))
        base = re.sub(r"\.(xlsx|csv|tsv|txt)$", "", base, flags=re.I).strip()
        m = re.match(r"^(.+?)_(\d{8})_(\d{1,3})$", base)
        if not m:
            return "", ""
        d = m.group(2)
        try:
            datetime.date(int(d[:4]), int(d[4:6]), int(d[6:]))
        except ValueError:
            return "", ""
        return m.group(1).strip(), "%s-%s-%s" % (d[:4], d[4:6], d[6:])

    def scan_import_xlsx(self, u, src, sheet=None, mode="replace", fname=""):
        """read barcodes (+quantity) from a file made by the phone app / Symphony upload file / mobile work file"""
        wb = xlsxio.Workbook(src)
        try:
            names = wb.sheet_names()
            order = ([sheet] if sheet in names else []) + (["스캔"] if "스캔" in names else []) + [n for n in names if n not in ("스캔",)]
            for nm in order:
                got = self._scan_from_sheet(wb, nm)
                if got:
                    break
            else:
                got = []
        finally:
            wb.close()
        if not got:
            raise AppError("가져올 바코드가 없습니다. (파일에서 '바코드' 제목 칸 아래에 바코드가 있어야 합니다)")
        c = self.conn()
        self.scan_meta(u)
        if mode == "replace":
            c.execute("DELETE FROM scan_rows WHERE user_id=?", (u["id"],))
        c.executemany("INSERT INTO scan_rows(user_id,bc,qty) VALUES(?,?,?)", [(u["id"], b, q) for b, q in got["rows"]])
        fjob, fdate = self.job_from_filename(fname)
        job = got.get("job") or fjob                   # 파일 안의 작업명이 우선, 없으면 파일 이름의 작업명
        meta = self.scan_meta(u)
        if job and (mode == "replace" or not (meta["job"] or "").strip()):
            c.execute("UPDATE scan_meta SET job=? WHERE user_id=?", (job, u["id"]))
        c.commit()
        return {"n": len(got["rows"]), "sheet": got["sheet"], "job": job}

    def _scan_from_sheet(self, wb, name):
        rows = []
        for rn, r in wb.rows(name):
            rows.append(r)
            if len(rows) >= 15:
                break
        hr = cb = cq = None
        for i, r in enumerate(rows):
            for j, x in enumerate(r[:12]):
                if x not in (None, "") and "바코드" in str(x):
                    hr, cb = i, j
                    break
            if cb is not None:
                break
        if cb is None:
            if name != "스캔":
                return None
            hr, cb, cq = 3, 1, 2
        else:
            for j in range(cb + 1, min(len(rows[hr]), 12)):
                t = str(rows[hr][j] or "")
                if "수량" in t and "DB" not in t and "누적" not in t:
                    cq = j
                    break
            if cq is None:
                cq = cb + 1
        # data rows: use the full sheet from the header row on
        data = []
        for rn, r in wb.rows(name):
            data.append(r)
        # sanity: barcode column must hold long values, else use the column that does
        samp = data[hr + 1:hr + 31]
        cnt = [0] * 6
        for r in samp:
            for j in range(min(6, len(r))):
                if r[j] not in (None, "") and len(bc_text(r[j])) >= 8:
                    cnt[j] += 1
        if cb < 6 and cnt[cb] == 0 and max(cnt) > 0:
            cb = cnt.index(max(cnt))
            if cq <= cb:
                cq = cb + 1
        out = []
        for r in data[hr + 1:]:
            b = bc_text(r[cb]) if cb < len(r) else ""
            if not b:
                continue
            q = r[cq] if cq < len(r) else None
            out.append((b, to_num(q) if is_num(q) else None))
        if not out:
            return None
        job = ""
        if hr == 3 and cb == 1 and len(data) > 1 and data[1] and len(data[1]) > 1:
            job = str(data[1][1] or "").strip() if name == "스캔" else ""
        return {"rows": out, "sheet": name, "job": job}

    # ------------------------------------------------------------ whole-data backup / restore, reset
    def data_export(self, dest=None):
        def g_store():
            yield STORE_COLS
            for r in self.conn().execute("SELECT %s FROM store" % ",".join(STORE_FIELDS)):
                yield list(r)

        def g_log():
            yield LOG_COLS
            for r in self.conn().execute("SELECT %s FROM worklog ORDER BY id" % ",".join(LOG_FIELDS)):
                yield list(r)

        def g_list():
            yield LIST_COLS
            for r in self.conn().execute("SELECT %s FROM worklist ORDER BY date, saved_at" % ",".join(LIST_FIELDS)):
                yield list(r)
        sheets = [self.db_export(), {"name": "보관함", "rows": g_store(), "inline": True, "text_cols": [0, 1, 2]},
                  {"name": "작업기록", "rows": g_log(), "inline": True, "text_cols": [0, 2, 3, 4, 5]},
                  {"name": "작업목록", "rows": g_list(), "inline": True, "text_cols": [0, 2]}, self.master_export()]
        return xlsxio.build_xlsx(sheets, dest)

    def data_import(self, src):
        wb = xlsxio.Workbook(src)
        out = {}
        c = self.conn()
        try:
            names = wb.sheet_names()
            with self.lock:
                if "DB" in names:
                    rows = wb.rows("DB")
                    try:
                        _, hdr = next(rows)
                    except StopIteration:
                        hdr = None
                    if hdr:
                        out["DB"] = self.db_import_rows(hdr, (r for _, r in rows), "replace")["added"]
                if "DB_백업" in names:
                    rows = wb.rows("DB_백업")
                    _, hdr = next(rows, (0, None))
                    if hdr:
                        out["DB_백업"] = self.master_import_rows(hdr, (r for _, r in rows), "replace")["rows"]
                for nm, tbl, fields in (("보관함", "store", STORE_FIELDS), ("작업기록", "worklog", LOG_FIELDS), ("작업목록", "worklist", LIST_FIELDS)):
                    if nm in names:
                        c.execute("DELETE FROM %s" % tbl)
                        rows = wb.rows(nm)
                        next(rows, None)
                        batch = []
                        for _, r in rows:
                            r = (list(r) + [None] * len(fields))[:len(fields)]
                            batch.append([cell_text(x) if (isinstance(x, (int, float)) and f in ("bc", "wkey", "date", "job", "name", "spec", "worker", "last_date", "last_job", "first_date", "saved_at", "team", "pos")) else x
                                          for f, x in zip(fields, r)])
                        c.executemany("INSERT OR REPLACE INTO %s(%s) VALUES(%s)" % (tbl, ",".join(fields), ",".join("?" * len(fields))), batch)
                        out[nm] = len(batch)
                c.commit()
        finally:
            wb.close()
        if not out:
            raise AppError("이 파일에서 DB·보관함·작업기록·작업목록·DB_백업 시트를 찾지 못했습니다.")
        return out

    def reset_all(self, include_db):
        c = self.conn()
        with self.lock:
            for t in ("store", "worklog", "worklist", "scan_rows"):
                c.execute("DELETE FROM " + t)
            if include_db:
                c.execute("DELETE FROM db_rows")
                c.execute("DELETE FROM master")
            c.commit()
        return {"ok": True}

    BUNDLE_KEYS = ["db_cols", "map_bc", "map_name", "map_spec", "map_cost", "map_price", "map_qty", "view_cols", "export_cols",
                   "dup_col", "dup_order", "dup_tie", "price_kind", "lookup_mode"]

    def bundle_export(self, dest, with_db=True, with_master=True):
        """DB 와 DB_백업만 담은 '이동 파일'(.stockdb) 만들기 -> 다른 PC 의 프로그램에서 불러올 수 있다"""
        if not (with_db or with_master):
            raise AppError("DB 또는 DB_백업 중 하나는 골라야 합니다.")
        if os.path.exists(dest):
            os.remove(dest)
        src = self.conn()
        out = sqlite3.connect(dest)
        try:
            out.executescript("""CREATE TABLE meta(k TEXT PRIMARY KEY, v);
                CREATE TABLE settings(k TEXT PRIMARY KEY, v TEXT);
                CREATE TABLE db_rows(id INTEGER PRIMARY KEY, bc TEXT, d TEXT);
                CREATE TABLE master(bc TEXT PRIMARY KEY, name TEXT, spec TEXT, cost, price, first_saved TEXT, last_updated TEXT, cons,
                    p1,p2,p3,p4,p5,p6,p7,p8,p9,p10);""")
            n_db = n_ms = 0
            if with_db:
                cur = src.execute("SELECT id,bc,d FROM db_rows ORDER BY id")
                while True:
                    rows = cur.fetchmany(20000)
                    if not rows:
                        break
                    out.executemany("INSERT INTO db_rows(id,bc,d) VALUES(?,?,?)", [tuple(r) for r in rows])
                    n_db += len(rows)
                for k in self.BUNDLE_KEYS:
                    r = src.execute("SELECT v FROM settings WHERE k=?", (k,)).fetchone()
                    if r:
                        out.execute("INSERT INTO settings(k,v) VALUES(?,?)", (k, r[0]))
            if with_master:
                cur = src.execute("SELECT * FROM master")
                while True:
                    rows = cur.fetchmany(20000)
                    if not rows:
                        break
                    out.executemany("INSERT INTO master VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)", [tuple(r) for r in rows])
                    n_ms += len(rows)
            for k, v in (("app", "stockgeneric-bundle"), ("version", 1), ("saved", now()), ("has_db", int(with_db)), ("has_master", int(with_master)), ("n_db", n_db), ("n_master", n_ms)):
                out.execute("INSERT INTO meta(k,v) VALUES(?,?)", (k, v))
            out.commit()
        finally:
            out.close()
        return {"db": n_db, "master": n_ms}

    @staticmethod
    def bundle_info(path):
        try:
            b = sqlite3.connect(path)
            try:
                m = dict(b.execute("SELECT k,v FROM meta").fetchall())
                cols = b.execute("SELECT v FROM settings WHERE k='db_cols'").fetchone()
            finally:
                b.close()
        except sqlite3.Error:
            raise AppError("이동 파일(.stockdb)이 아니거나 읽을 수 없는 파일입니다.")
        if m.get("app") != "stockgeneric-bundle":
            raise AppError("이 프로그램에서 만든 이동 파일(.stockdb)이 아닙니다.")
        return {"saved": m.get("saved"), "has_db": bool(m.get("has_db")), "has_master": bool(m.get("has_master")),
                "n_db": m.get("n_db", 0), "n_master": m.get("n_master", 0), "cols": json.loads(cols[0]) if cols else []}

    def bundle_import(self, path, with_db, master_mode):
        """이동 파일 불러오기. DB 는 덮어쓰기, DB_백업은 'replace'(덮어쓰기) 또는 'merge'(같은 바코드 갱신·새 바코드 추가)"""
        info = self.bundle_info(path)
        with_db = bool(with_db) and info["has_db"]
        if master_mode not in ("replace", "merge"):
            master_mode = None
        if master_mode and not info["has_master"]:
            master_mode = None
        if not with_db and not master_mode:
            raise AppError("불러올 내용이 없습니다.")
        c = self.conn()
        res = {}
        with self.lock:
            c.commit()
            c.execute("ATTACH DATABASE ? AS bnd", (path,))
            try:
                if with_db:
                    c.execute("DELETE FROM db_rows")
                    c.execute("INSERT INTO db_rows(bc,d) SELECT bc,d FROM bnd.db_rows ORDER BY id")
                    for k, v in c.execute("SELECT k,v FROM bnd.settings").fetchall():
                        c.execute("INSERT INTO settings(k,v) VALUES(?,?) ON CONFLICT(k) DO UPDATE SET v=excluded.v", (k, v))
                    res["db"] = c.execute("SELECT COUNT(*) FROM db_rows").fetchone()[0]
                if master_mode == "replace":
                    c.execute("DELETE FROM master")
                    c.execute("INSERT INTO master SELECT * FROM bnd.master")
                elif master_mode == "merge":
                    c.execute("""INSERT INTO master SELECT * FROM bnd.master WHERE true
                        ON CONFLICT(bc) DO UPDATE SET name=COALESCE(excluded.name,name), spec=COALESCE(excluded.spec,spec),
                        cost=COALESCE(excluded.cost,cost), price=COALESCE(excluded.price,price), last_updated=excluded.last_updated,
                        cons=COALESCE(excluded.cons,cons), p1=COALESCE(excluded.p1,p1), p2=COALESCE(excluded.p2,p2), p3=COALESCE(excluded.p3,p3),
                        p4=COALESCE(excluded.p4,p4), p5=COALESCE(excluded.p5,p5), p6=COALESCE(excluded.p6,p6), p7=COALESCE(excluded.p7,p7),
                        p8=COALESCE(excluded.p8,p8), p9=COALESCE(excluded.p9,p9), p10=COALESCE(excluded.p10,p10)""")
                if master_mode:
                    res["master"] = c.execute("SELECT COUNT(*) FROM master").fetchone()[0]
                c.commit()
            finally:
                c.execute("DETACH DATABASE bnd")
        return res

    def backup_db_file(self, dest_path):
        src = self.conn()
        dst = sqlite3.connect(dest_path)
        src.backup(dst)
        dst.close()

    def counts(self):
        c = self.conn()
        return {t: c.execute("SELECT COUNT(*) FROM %s" % t).fetchone()[0] for t in ("db_rows", "master", "store", "worklog", "worklist", "users")}


def gen_vals(gen):
    for rn, r in gen:
        yield r
