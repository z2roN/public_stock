# -*- coding: utf-8 -*-
"""Barcode stock-check program: local web server + browser window.
Run:  python app.py            (opens the program window)
      python app.py --host 0.0.0.0   (other PCs on the same network can open it too)
"""
import argparse
import json
import mimetypes
import os
import shutil
import socket
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
import traceback
import urllib.parse
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

VERSION = "2.9.1"
# run without a console window (pythonw / --noconsole): stdout/stderr do not exist
for _n in ("stdout", "stderr"):
    if getattr(sys, _n) is None:
        setattr(sys, _n, open(os.devnull, "w", encoding="utf-8"))


def msgbox(text, title="Stock Manager"):
    """show an error message even when there is no console window"""
    if sys.platform.startswith("win"):
        try:
            import ctypes
            ctypes.windll.user32.MessageBoxW(0, text, title, 0x10)
        except Exception:
            pass


HERE = getattr(sys, "_MEIPASS", None) or os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import core  # noqa: E402
import vendorio  # noqa: E402
from core import AppError  # noqa: E402

STATIC = os.path.join(HERE, "static")
CORE = None
TMP = None
SRV = None
DATA_DIR = ""
DEFAULT_DATA = ""
PORT, HOST = 8766, "127.0.0.1"
PENDING_HOST = None
PENDING_PORT = None
ADMIN_ONLY = {"bk_get", "bk_save", "bk_run", "audit_list", "safety_list", "bundle_save", "bundle_info", "bundle_import", "master_edit_save", "syslog_get", "syslog_clear", "autostart_get", "autostart_set", "lan_set", "port_set", "datadir_info", "fs_list", "fs_mkdir", "datadir_set", "settings_save", "auto_get", "auto_save", "auto_run", "users", "user_save", "user_delete", "db_clear", "menu_set", "inv_create", "inv_status", "inv_delete", "field_add", "field_rename", "field_delete", "field_move", "master_clear", "reset_all", "data_import", "db_import", "master_import"}
PUBLIC = {"login", "info"}


def ascii_name(n):
    base, dot, ext = n.rpartition(".")
    s = "".join(c if (c.isascii() and (c.isalnum() or c in "-_")) else "_" for c in (base or n))
    return (s + dot + ext) if dot else s


def json_default(o):
    if isinstance(o, bytes):
        return o.decode("utf-8", "replace")
    raise TypeError(repr(o))


def csv_to_xlsx(src, dest):
    """CSV/TSV/TXT -> xlsx (모든 칸을 문자로 보관해 0으로 시작하는 바코드가 유지됩니다)."""
    import codecs, csv
    with open(src, "rb") as f:
        head = f.read(4 << 20)
    if head.startswith(codecs.BOM_UTF8):
        enc = "utf-8-sig"
    elif head[:2] in (codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE):
        enc = "utf-16"
    else:
        try:
            codecs.getincrementaldecoder("utf-8")("strict").decode(head, final=False)
            enc = "utf-8"
        except UnicodeDecodeError:
            enc = "cp949"
    with open(src, "r", encoding=enc, errors="replace", newline="") as f:
        first = ""
        for line in f:
            if line.strip():
                first = line
                break
    cnt = {d: first.count(d) for d in (",", "\t", ";", "|")}
    delim = max(cnt, key=cnt.get) if max(cnt.values()) else ","
    csv.field_size_limit(1 << 30)

    def gen():
        with open(src, "r", encoding=enc, errors="replace", newline="") as f:
            for row in csv.reader(f, delimiter=delim):
                if any(c.strip() for c in row):
                    yield [c for c in row]
    core.xlsxio.build_xlsx([dict(name="CSV", rows=gen(), inline=True)], dest)


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server_version = "StockPy/1.0"

    def log_message(self, fmt, *a):
        if os.environ.get("STOCKPY_LOG"):
            sys.stderr.write("%s\n" % (fmt % a))

    # --------------------------------------------------------- helpers
    def token(self):
        for part in (self.headers.get("Cookie") or "").split(";"):
            k, _, v = part.strip().partition("=")
            if k == "sid":
                return v
        return ""

    def send_json(self, obj, code=200, headers=None):
        body = json.dumps(obj, ensure_ascii=False, default=json_default).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        for k, v in (headers or {}).items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body)

    def send_file(self, path, name=None, ctype=None, delete=False):
        try:
            size = os.path.getsize(path)
            self.send_response(200)
            self.send_header("Content-Type", ctype or mimetypes.guess_type(path)[0] or "application/octet-stream")
            self.send_header("Content-Length", str(size))
            self.send_header("Cache-Control", "no-store")
            if name:
                self.send_header("Content-Disposition", "attachment; filename=\"%s\"; filename*=UTF-8''%s" % (ascii_name(name), urllib.parse.quote(name)))
            self.end_headers()
            with open(path, "rb") as f:
                shutil.copyfileobj(f, self.wfile, 1 << 20)
        finally:
            if delete:
                try:
                    os.remove(path)
                except OSError:
                    pass

    def send_bytes(self, data, name, ctype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"):
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Content-Disposition", "attachment; filename=\"%s\"; filename*=UTF-8''%s" % (ascii_name(name), urllib.parse.quote(name)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("Connection", "close")
        self.close_connection = True
        self.end_headers()
        self.wfile.write(data)

    def body_json(self):
        n = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(n) if n else b""
        return json.loads(raw.decode("utf-8")) if raw else {}

    # --------------------------------------------------------- routing
    def do_GET(self):
        try:
            u = urllib.parse.urlparse(self.path)
            p = u.path
            if p == "/" or p == "/index.html":
                return self.send_file(os.path.join(STATIC, "index.html"), ctype="text/html; charset=utf-8")
            if p.startswith("/static/"):
                f = os.path.normpath(os.path.join(STATIC, p[8:]))
                if not f.startswith(STATIC) or not os.path.isfile(f):
                    return self.send_json({"error": "not found"}, 404)
                return self.send_file(f)
            if p == "/ping":
                return self.send_json({"app": "stockgeneric", "version": VERSION})
            if p.startswith("/download/"):
                return self.download(p[10:], dict(urllib.parse.parse_qsl(u.query)))
            return self.send_json({"error": "not found"}, 404)
        except (BrokenPipeError, ConnectionResetError):
            pass
        except AppError as e:
            self.send_json({"error": e.msg}, e.code)
        except Exception:
            log_error("GET " + self.path)
            self.send_json({"error": "서버 오류가 발생했습니다. (설정 → 프로그램 로그에서 내용을 확인하세요)"}, 500)

    def do_POST(self):
        try:
            u = urllib.parse.urlparse(self.path)
            p = u.path
            if p == "/upload":
                return self.upload(dict(urllib.parse.parse_qsl(u.query)))
            if not p.startswith("/api/"):
                return self.send_json({"error": "not found"}, 404)
            name = p[5:]
            data = self.body_json()
            user = CORE.user_by_token(self.token())
            if name not in PUBLIC:
                if not user:
                    return self.send_json({"error": "로그인이 필요합니다.", "login": True}, 401)
                if name in ADMIN_ONLY and user["role"] != "admin":
                    return self.send_json({"error": "관리자만 사용할 수 있습니다.", "code": 403}, 403)
            fn = API.get(name)
            if not fn:
                return self.send_json({"error": "알 수 없는 요청: " + name}, 404)
            if name in BACKUP_BEFORE or (name == "import" and data.get("kind") in ("db", "master", "data")):
                try:
                    CORE.safety_backup(name)
                except Exception as e:
                    log_error("직전 백업 실패 " + name)
                    raise AppError("작업 직전 백업을 만들지 못해 중단했습니다. (%s) 디스크 여유 공간을 확인하세요." % e)
            try:
                res = fn(user, data, self)
            except sqlite3.OperationalError as e:
                if "I/O" not in str(e):
                    raise
                log_error("POST %s (disk I/O → 연결을 새로 맺고 한 번 더 시도)" % self.path)
                CORE.recover_io()
                res = fn(user, data, self)
            if user and name in AUDIT:
                CORE.audit_add(user, self.client_address[0], AUDIT[name][0], AUDIT[name][1], _audit_detail(name, data, res))
            if isinstance(res, tuple):
                res, hdr = res
                return self.send_json(res, 200, hdr)
            return self.send_json(res)
        except (BrokenPipeError, ConnectionResetError):
            pass
        except AppError as e:
            self.send_json({"error": e.msg}, e.code)
        except Exception:
            log_error("POST " + self.path)
            self.send_json({"error": "서버 오류가 발생했습니다. (설정 → 프로그램 로그에서 내용을 확인하세요)"}, 500)

    # --------------------------------------------------------- upload / download
    def upload(self, q):
        user = CORE.user_by_token(self.token())
        if not user:
            return self.send_json({"error": "로그인이 필요합니다.", "login": True}, 401)
        n = int(self.headers.get("Content-Length") or 0)
        fid = os.urandom(6).hex()
        if q.get("kind") == "vendor":
            return self.upload_vendor(user, q, n, fid)
        path = os.path.join(TMP, fid + ".xlsx")
        left = n
        if q.get("kind") == "bundle":
            if user["role"] != "admin":
                return self.send_json({"error": "관리자만 사용할 수 있습니다."}, 403)
            with open(path, "wb") as f:
                while left > 0:
                    chunk = self.rfile.read(min(1 << 20, left))
                    if not chunk:
                        break
                    f.write(chunk)
                    left -= len(chunk)
            try:
                info = CORE.bundle_info(path)
            except AppError as e:
                os.remove(path)
                return self.send_json({"error": e.msg}, 400)
            info["id"] = fid
            return self.send_json(info)
        with open(path, "wb") as f:
            while left > 0:
                chunk = self.rfile.read(min(1 << 20, left))
                if not chunk:
                    break
                f.write(chunk)
                left -= len(chunk)
        import zipfile
        fname = urllib.parse.unquote(q.get("name", ""))
        is_csv = False
        try:
            if os.path.getsize(path) == 0:
                raise ValueError("empty")
            with open(path, "rb") as f:
                magic = f.read(4)
            ext = os.path.splitext(fname)[1].lower()
            if magic != b"PK\x03\x04":
                if q.get("kind") == "data":
                    raise ValueError("not xlsx")
                if magic[:4] == b"\xd0\xcf\x11\xe0" or ext in (".xls", ".htm", ".html"):
                    # .xls (예전 엑셀) 등 -> 읽어서 .xlsx 로 바꿔 둔다
                    sheets = vendorio.load_any(path, fname)
                    if not sheets:
                        raise ValueError("no sheets")
                    tmp2 = path + ".conv"
                    core.xlsxio.build_xlsx([dict(name=(sh["name"] or "Sheet%d" % (i + 1))[:31], rows=sh["rows"], inline=False) for i, sh in enumerate(sheets)], tmp2)
                    os.replace(tmp2, path)
                    is_csv = True
                else:
                    if ext not in (".csv", ".txt", ".tsv"):
                        raise ValueError("not xlsx")
                    tmp2 = path + ".conv"
                    csv_to_xlsx(path, tmp2)
                    os.replace(tmp2, path)
                    is_csv = True
            zipfile.ZipFile(path).close()
            wb = core.xlsxio.Workbook(path)
            names = wb.sheet_names()
            wb.close()
        except Exception:
            if os.path.exists(path):
                os.remove(path)
            return self.send_json({"error": "엑셀(.xls · .xlsx) 또는 CSV 파일이 아니거나 읽을 수 없는 파일입니다."}, 400)
        self.send_json({"id": fid, "name": urllib.parse.unquote(q.get("name", "")), "sheets": names, "csv": is_csv})

    def upload_vendor(self, user, q, n, fid):
        """업체 엑셀(xls/xlsx/csv) 올리기 -> 메모리에 읽어 두고 시트 목록을 돌려준다"""
        fname = urllib.parse.unquote(q.get("name", ""))
        if n > 60 << 20:
            return self.send_json({"error": "파일이 너무 큽니다. (60MB 이하)"}, 400)
        path = os.path.join(TMP, fid + ".vendor")
        left = n
        with open(path, "wb") as f:
            while left > 0:
                chunk = self.rfile.read(min(1 << 20, left))
                if not chunk:
                    break
                f.write(chunk)
                left -= len(chunk)
        try:
            sheets = vendorio.load_any(path, fname)
        except vendorio.VendorError as e:
            return self.send_json({"error": str(e)}, 400)
        except Exception:
            traceback.print_exc()
            return self.send_json({"error": "읽을 수 없는 파일입니다. 엑셀에서 열어 .xlsx 로 다시 저장해서 올려 주세요."}, 400)
        finally:
            try:
                os.remove(path)
            except OSError:
                pass
        VENDOR[user["id"]] = {"name": fname, "sheets": sheets}
        self.send_json({"name": fname, "sheets": [s["name"] for s in sheets]})

    def download(self, kind, q):
        user = CORE.user_by_token(self.token())
        if not user:
            return self.send_json({"error": "로그인이 필요합니다.", "login": True}, 401)
        today = core.today().replace("-", "")
        if kind in ("result", "pcdown"):
            fields = [x for x in (q.get("f") or "").split("|") if x]
            fmt = "csv" if q.get("fmt") == "csv" else "xlsx"
            if not fields:
                fields = CORE.export_fields()["default"]
            nm, data = CORE.result_export(user, fields, fmt, with_head=(kind == "result"))
            return self.send_bytes(data, nm, "text/csv; charset=utf-8" if fmt == "csv" else "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
        if kind == "reprice":
            nm, data = CORE.rp_export(user, "csv" if q.get("fmt") == "csv" else "xlsx")
            return self.send_bytes(data, nm, "text/csv; charset=utf-8" if nm.endswith(".csv") else "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
        if kind == "inv":
            fields = [x for x in (q.get("f") or "").split("|") if x] or CORE.inv_fields()["default"]
            nm, data = CORE.inv_export(int(q.get("sid") or 0), fields, "csv" if q.get("fmt") == "csv" else "xlsx", q.get("detail") == "1")
            return self.send_bytes(data, nm, "text/csv; charset=utf-8" if nm.endswith(".csv") else "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
        if kind == "receive":
            nm, data = CORE.rcv_export(int(q.get("sid") or 0), "csv" if q.get("fmt") == "csv" else "xlsx")
            return self.send_bytes(data, nm, "text/csv; charset=utf-8" if nm.endswith(".csv") else "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
        if kind == "vendor":
            nm, data = vendor_file(user, q)
            return self.send_bytes(data, nm)
        if kind == "master":
            tmp = os.path.join(TMP, os.urandom(6).hex() + ".xlsx")
            core.xlsxio.build_xlsx([CORE.master_export()], tmp)
            return self.send_file(tmp, "DB_백업_%s.xlsx" % today, "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", delete=True)
        if kind in ("db", "data"):
            if kind == "data" and user["role"] != "admin":
                raise AppError("관리자만 사용할 수 있습니다.", 403)
            fmt = "csv" if q.get("fmt") == "csv" else "xlsx"
            if kind == "db":
                fields = [x for x in (q.get("f") or "").split("|") if x]
                nm = "DB_%s.%s" % (today, fmt)
                data = CORE.db_export_bytes(fields, fmt)
                return self.send_bytes(data, nm, "text/csv; charset=utf-8" if fmt == "csv" else "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
            tmp = os.path.join(TMP, os.urandom(6).hex() + ".xlsx")
            CORE.data_export(tmp)
            return self.send_file(tmp, "데이터백업_%s.xlsx" % today, "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", delete=True)
        if kind == "bundle":
            if user["role"] != "admin":
                raise AppError("관리자만 사용할 수 있습니다.", 403)
            tmp = os.path.join(TMP, os.urandom(6).hex() + ".stockdb")
            CORE.bundle_export(tmp, q.get("db", "1") == "1", q.get("master", "1") == "1")
            return self.send_file(tmp, _bundle_name(), "application/octet-stream", delete=True)
        if kind == "dbfile":
            if user["role"] != "admin":
                raise AppError("관리자만 사용할 수 있습니다.", 403)
            tmp = os.path.join(TMP, os.urandom(6).hex() + ".db")
            CORE.backup_db_file(tmp)
            return self.send_file(tmp, "재고관리_백업_%s.db" % today, "application/octet-stream", delete=True)
        return self.send_json({"error": "not found"}, 404)


# ------------------------------------------------------------------ API table
def _tmpfile(fid):
    if not fid or not fid.isalnum():
        raise AppError("올린 파일을 찾을 수 없습니다. 다시 올려 주세요.")
    p = os.path.join(TMP, fid + ".xlsx")
    if not os.path.isfile(p):
        raise AppError("올린 파일을 찾을 수 없습니다. 다시 올려 주세요.")
    return p


# 로그인 시도 제한: 같은 접속지(IP)+아이디로 5번 틀리면 5분 잠김(반복하면 15분 → 30분),
# 같은 IP 에서 아이디를 바꿔가며 20번 틀리면 10분 잠김. 로그인에 성공하면 초기화.
LOGIN_FAIL = {}
LOGIN_LOCK = threading.Lock()


def _lock_text(sec):
    m = max(1, int((sec + 59) // 60))
    return "로그인을 너무 많이 틀렸습니다. %d분 뒤에 다시 시도하세요." % m


def _fail(k, limit, secs, now):
    """실패 1회 기록. 한도에 닿으면 잠금 시간(secs 목록, 반복할수록 길어짐)을 걸고 남은 초를 돌려줌"""
    f = LOGIN_FAIL.setdefault(k, {"n": 0, "t": now, "lock": 0, "lv": 0})
    if now - f["t"] > 1800 and f["lock"] < now:
        f["n"], f["lv"] = 0, 0
    f["t"] = now
    f["n"] += 1
    if f["n"] >= limit:
        f["lock"] = now + secs[min(f["lv"], len(secs) - 1)]
        f["lv"] += 1
        f["n"] = 0
    return max(0, f["lock"] - now)


def api_login(u, d, h):
    ip = h.client_address[0]
    name = str(d.get("username", "")).strip().lower()
    k1, k2 = ("u", ip, name), ("ip", ip)
    now = time.time()
    with LOGIN_LOCK:
        for k in (k1, k2):
            f = LOGIN_FAIL.get(k)
            if f and f["lock"] > now:
                raise AppError(_lock_text(f["lock"] - now), 429)
    try:
        tok, user = CORE.login(str(d.get("username", "")), str(d.get("password", "")))
    except AppError as e:
        if e.code != 401:
            raise
        with LOGIN_LOCK:
            left = max(_fail(k1, 5, (300, 900, 1800), now), _fail(k2, 20, (600, 1800), now))
            if len(LOGIN_FAIL) > 5000:
                for k in [k for k, v in LOGIN_FAIL.items() if v["lock"] < now and now - v["t"] > 1800]:
                    LOGIN_FAIL.pop(k, None)
        print("[로그인 실패] %s 아이디=%s" % (ip, name))
        CORE.audit_add(None, ip, "로그인", "로그인 실패", "아이디=" + name[:40], username=name[:40])
        if left > 0:
            raise AppError(_lock_text(left), 429)
        raise
    with LOGIN_LOCK:
        LOGIN_FAIL.pop(k1, None)
    CORE.audit_add(CORE.user_by_token(tok), ip, "로그인", "로그인")
    return {"user": user}, {"Set-Cookie": "sid=%s; Path=/; HttpOnly; SameSite=Strict" % tok}


# ---- 접속·관리 기록 / 직전 자동 백업
BACKUP_BEFORE = {"reset_all", "db_clear", "master_clear", "data_import", "db_import", "master_import", "bundle_import",
                 "field_delete", "grid_delete", "user_delete", "work_delete", "inv_delete", "db_paste", "rcv_delete"}
AUDIT = {  # 요청 이름 -> (구분, 설명)
    "password": ("계정", "비밀번호 변경"), "user_save": ("계정", "계정 저장"), "user_delete": ("계정", "계정 삭제"),
    "settings_save": ("설정", "설정 저장"), "menu_set": ("설정", "메뉴 순서 변경"), "lan_set": ("설정", "내부망 접속 변경"),
    "port_set": ("설정", "포트 변경"), "datadir_set": ("설정", "자료 폴더 변경"), "autostart_set": ("설정", "윈도우 자동실행 변경"),
    "auto_save": ("설정", "자동 저장 설정"), "bk_save": ("설정", "자동 백업 설정"), "bk_run": ("자료", "자동 백업 지금 실행"), "syslog_clear": ("설정", "프로그램 로그 지움"),
    "field_add": ("자료", "DB 필드 추가"), "field_rename": ("자료", "DB 필드 이름 변경"), "field_delete": ("삭제·초기화", "DB 필드 삭제"), "field_move": ("자료", "DB 필드 이동"),
    "import": ("자료", "파일 불러오기"), "db_import": ("자료", "DB 불러오기"), "master_import": ("자료", "DB_백업 불러오기"), "data_import": ("삭제·초기화", "데이터 복원"),
    "bundle_import": ("자료", "이동 파일 불러오기"), "bundle_save": ("자료", "이동 파일 저장"), "db_to_master": ("자료", "DB_백업에 저장"),
    "db_paste": ("자료", "DB 붙여넣기"), "edit_save": ("자료", "상품 수정(DB)"), "master_edit_save": ("자료", "상품 수정(DB_백업)"),
    "grid_update": ("자료", "표에서 값 수정"), "grid_add": ("자료", "표에 줄 추가"), "grid_delete": ("삭제·초기화", "표에서 줄 삭제"),
    "db_clear": ("삭제·초기화", "DB 비우기"), "master_clear": ("삭제·초기화", "DB_백업 비우기"), "reset_all": ("삭제·초기화", "전체 초기화"),
    "master_dedup": ("자료", "DB_백업 중복 정리"), "save_work": ("작업", "작업 저장"), "work_memo_set": ("작업", "작업 메모 수정"), "work_delete": ("삭제·초기화", "보관 작업 삭제"),
    "rcv_create": ("작업", "입고검수 만들기"), "rcv_status": ("작업", "입고검수 상태 변경"), "rcv_delete": ("삭제·초기화", "입고검수 삭제"),
    "inv_create": ("작업", "재고조사 만들기"), "inv_status": ("작업", "재고조사 상태 변경"), "inv_delete": ("삭제·초기화", "재고조사 삭제"),
    "scan_clear": ("삭제·초기화", "스캔 목록 비우기"), "rp_save": ("작업", "가격변경 작업 저장"), "rp_load": ("작업", "가격변경 작업 불러오기"),
    "rp_job_delete": ("삭제·초기화", "가격변경 저장 작업 삭제"), "rp_clear": ("삭제·초기화", "가격변경 목록 비우기"),
}


def _audit_detail(name, d, res):
    try:
        if name in ("user_save", "user_delete"):
            return "아이디=%s 권한=%s" % (d.get("username") or d.get("id"), d.get("role", ""))
        if name == "settings_save":
            return "항목: " + ", ".join(k for k in d.keys())
        if name in ("db_import", "master_import", "data_import", "import"):
            return "방식=%s 결과=%s" % (d.get("mode", ""), json.dumps(res, ensure_ascii=False)[:200]) if isinstance(res, dict) else ""
        if name in ("field_add", "field_delete"):
            return str(d.get("name", ""))
        if name == "field_rename":
            return "%s → %s" % (d.get("old") or d.get("name", ""), d.get("new", ""))
        if name in ("edit_save", "master_edit_save"):
            return "바코드=" + str(d.get("bc", ""))
        if name.startswith("grid_"):
            return "표=%s %s건" % (d.get("table", ""), len(d.get("updates") or d.get("ids") or []) or 1)
        if name == "reset_all":
            return "DB 포함" if d.get("db") else "DB 제외"
        if name in ("port_set", "lan_set", "autostart_set", "datadir_set"):
            return json.dumps({k: v for k, v in d.items() if k != "copy"}, ensure_ascii=False)[:200]
        if name in ("save_work", "work_delete", "inv_delete", "inv_create"):
            return str(d.get("key") or d.get("name") or d.get("id") or "")
        if name == "bundle_import":
            return "DB=%s DB_백업=%s" % (d.get("db"), d.get("master_mode") or "-")
    except Exception:
        pass
    return ""


def api_audit_list(u, d, h):
    return CORE.audit_list(str(d.get("kind", "")), str(d.get("kw", "")).strip(), str(d.get("d1", "")), str(d.get("d2", "")), int(d.get("limit") or 500))


def api_logout(u, d, h):
    CORE.audit_add(u, h.client_address[0], "로그인", "로그아웃")
    CORE.logout(h.token())
    return {"ok": True}, {"Set-Cookie": "sid=; Path=/; Max-Age=0"}


# ---- data folder setting (stored in config.json next to the program)
def _cfg_paths():
    base = os.path.dirname(sys.executable) if getattr(sys, "frozen", False) else os.path.dirname(os.path.abspath(__file__))
    return [os.path.join(base, "config.json"), os.path.join(os.path.expanduser("~"), ".stockgeneric_config.json")]


def cfg_load():
    for p in _cfg_paths():
        try:
            with open(p, encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            pass
    return {}


def cfg_save(d):
    last = None
    for p in _cfg_paths():
        try:
            with open(p, "w", encoding="utf-8") as f:
                json.dump(d, f, ensure_ascii=False, indent=1)
            return p
        except Exception as e:
            last = e
    raise AppError("설정을 저장할 수 없습니다: %s" % last)


def api_datadir_info(u, d, h):
    return {"path": DATA_DIR, "default": DEFAULT_DATA, "configured": cfg_load().get("data_dir", ""), "has_db": os.path.isfile(os.path.join(DATA_DIR, "stock.db")), "network": core.is_network_path(DATA_DIR)}


def auto_loop():
    """모바일 파일 자동 저장: 20초마다 예약 시간을 확인 (프로그램이 켜져 있는 동안만 동작)"""
    while True:
        time.sleep(20)
        try:
            c = CORE
            if c is not None and c.auto_due():
                c.auto_run()
            if c is not None and c.bk_due():
                r = c.bk_run()
                if not r["ok"]:
                    print(r["msg"])
        except Exception:
            traceback.print_exc()


def api_fs_list(u, d, h):
    p = str(d.get("path") or "").strip()
    if not p:
        p = os.path.dirname(DATA_DIR) or os.path.expanduser("~")
    p = os.path.abspath(os.path.expanduser(p))
    while not os.path.isdir(p):
        n = os.path.dirname(p)
        if n == p:
            break
        p = n
    dirs = []
    try:
        for n in sorted(os.listdir(p), key=str.lower):
            if n.startswith(".") or n.startswith("$"):
                continue
            if os.path.isdir(os.path.join(p, n)):
                dirs.append(n)
    except OSError:
        pass
    parent = os.path.dirname(p)
    drives = []
    if sys.platform.startswith("win"):
        import string
        drives = [c + ":\\" for c in string.ascii_uppercase if os.path.exists(c + ":\\")]
    return {"path": p, "parent": parent if parent != p else "", "dirs": dirs, "drives": drives, "home": os.path.expanduser("~"),
            "has_db": os.path.isfile(os.path.join(p, "stock.db")), "network": core.is_network_path(p)}


def api_fs_mkdir(u, d, h):
    parent = str(d.get("parent") or "")
    name = str(d.get("name") or "").strip()
    if not name or any(c in name for c in '\\/:*?"<>|') or name in (".", ".."):
        raise AppError("폴더 이름에 사용할 수 없는 글자가 있거나 비어 있습니다.  (\\ / : * ? \" < > | 불가)")
    if not os.path.isdir(parent):
        raise AppError("위치를 찾을 수 없습니다.")
    full = os.path.join(parent, name)
    try:
        os.makedirs(full, exist_ok=True)
    except OSError as e:
        raise AppError("폴더를 만들 수 없습니다: %s" % e)
    return {"path": full}


def switch_data(path, copy):
    """use another folder for all data (live switch; everybody has to log in again)"""
    global CORE, TMP, DATA_DIR
    path = os.path.abspath(path)
    try:
        os.makedirs(path, exist_ok=True)
        t = os.path.join(path, ".write_test")
        with open(t, "w") as f:
            f.write("x")
        os.remove(t)
    except OSError as e:
        raise AppError("이 폴더에는 저장할 수 없습니다 (권한/위치 확인): %s" % e)
    target = os.path.join(path, "stock.db")
    if os.path.abspath(path) == os.path.abspath(DATA_DIR):
        return "same"
    existed = os.path.isfile(target)
    if not existed and copy:
        CORE.backup_db_file(target)
    new = core.Core(target)
    TMP = os.path.join(path, "tmp")
    shutil.rmtree(TMP, ignore_errors=True)
    os.makedirs(TMP, exist_ok=True)
    CORE = new
    DATA_DIR = path
    return "existing" if existed else ("copied" if copy else "new")


def api_datadir_set(u, d, h):
    path = str(d.get("path") or "").strip()
    if not path:
        raise AppError("폴더를 선택하세요.")
    r = switch_data(path, bool(d.get("copy", True)))
    c = cfg_load()
    c["data_dir"] = "" if os.path.abspath(path) == os.path.abspath(DEFAULT_DATA) else os.path.abspath(path)
    cfg_save(c)
    return {"ok": True, "result": r, "path": DATA_DIR}


def api_lan_set(u, d, h):
    """내부망(같은 네트워크의 폰·PC) 접속 켜기/끄기: 설정을 저장하고 서버를 새 주소로 바로 다시 엽니다 (로그인 유지)"""
    global PENDING_HOST
    on = bool(d.get("on"))
    c = cfg_load()
    c["lan"] = on
    cfg_save(c)
    PENDING_HOST = "0.0.0.0" if on else "127.0.0.1"
    threading.Timer(0.5, lambda: SRV.shutdown()).start()
    return {"ok": True, "on": on}


def api_port_set(u, d, h):
    """접속 포트 바꾸기: 비어 있는 포트인지 확인하고 저장한 뒤, 서버를 새 포트로 바로 다시 엽니다"""
    global PENDING_HOST, PENDING_PORT
    try:
        p = int(d.get("port"))
    except (TypeError, ValueError):
        raise AppError("포트는 숫자로 입력하세요. (1024 ~ 65535)")
    if not 1024 <= p <= 65535:
        raise AppError("포트는 1024 ~ 65535 사이 숫자로 입력하세요.")
    if p != PORT:
        s = socket.socket()
        try:
            if not sys.platform.startswith("win"):
                s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            s.bind((HOST, p))
        except OSError:
            raise AppError("%d 번 포트는 다른 프로그램이 이미 사용 중입니다. 다른 번호를 입력하세요." % p)
        finally:
            s.close()
    c = cfg_load()
    c["port"] = p
    cfg_save(c)
    if p != PORT:
        PENDING_HOST, PENDING_PORT = HOST, p
        threading.Timer(0.5, lambda: SRV.shutdown()).start()
    return {"ok": True, "port": p, "changed": p != PORT}


AUTOSTART_NAME = "재고관리범용판_자동실행.vbs"


def log_error(where=""):
    """오류 내용을 화면(콘솔)과 파일(데이터 폴더의 program.log)에 함께 남긴다"""
    tb = traceback.format_exc()
    try:
        traceback.print_exc()
    except Exception:
        pass
    try:
        p = os.path.join(DATA_DIR, "program.log")
        if os.path.isfile(p) and os.path.getsize(p) > 1000000:
            os.replace(p, p + ".old")
        with open(p, "a", encoding="utf-8") as f:
            f.write("[%s] %s\n%s\n" % (time.strftime("%Y-%m-%d %H:%M:%S"), where, tb))
    except Exception:
        pass


def api_syslog(setting, clear=False):
    p = os.path.join(DATA_DIR, "program.log")
    if setting and clear:
        for f in (p, p + ".old"):
            if os.path.isfile(f):
                os.remove(f)
    text = ""
    if os.path.isfile(p):
        with open(p, "rb") as f:
            f.seek(0, 2)
            n = f.tell()
            f.seek(max(0, n - 60000))
            text = f.read().decode("utf-8", "replace")
    return {"path": p, "text": text}


def startup_dir():
    """윈도우 '시작프로그램' 폴더 (윈도우가 아니면 None. 시험용으로 STOCK_STARTUP_DIR 환경변수 사용 가능)"""
    t = os.environ.get("STOCK_STARTUP_DIR")
    if t:
        return t
    if sys.platform.startswith("win") and os.environ.get("APPDATA"):
        return os.path.join(os.environ["APPDATA"], "Microsoft", "Windows", "Start Menu", "Programs", "Startup")
    return None


def autostart_vbs():
    if getattr(sys, "frozen", False):
        base = os.path.dirname(sys.executable)
        cmd = '"%s" --no-browser' % sys.executable
    else:
        base = os.path.dirname(os.path.abspath(__file__))
        py = sys.executable
        pw = os.path.join(os.path.dirname(py), "pythonw.exe")
        if os.path.isfile(pw):
            py = pw
        cmd = '"%s" "%s" --no-browser' % (py, os.path.join(base, "app.py"))
    q = lambda t: t.replace('"', '""')
    return ('Set sh = CreateObject("WScript.Shell")\r\nsh.CurrentDirectory = "%s"\r\nsh.Run "%s", 0, False\r\n' % (q(base), q(cmd)))


def api_autostart(setting, on=False):
    """윈도우를 켤 때 프로그램을 자동으로 실행 (시작프로그램 폴더에 작은 실행 파일을 만들거나 지움)"""
    d = startup_dir()
    if not d:
        return {"supported": False, "enabled": False}
    f = os.path.join(d, AUTOSTART_NAME)
    if setting:
        try:
            if on:
                os.makedirs(d, exist_ok=True)
                with open(f, "w", encoding="utf-16") as fh:
                    fh.write(autostart_vbs())
            elif os.path.isfile(f):
                os.remove(f)
        except OSError as e:
            log_error("autostart")
            raise AppError("시작프로그램 폴더에 쓸 수 없습니다: %s" % e)
    return {"supported": True, "enabled": os.path.isfile(f), "path": f}


def api_quit(u, d, h):
    # only the administrator, or someone using the PC that runs the program, may stop it
    if h.client_address[0] not in ("127.0.0.1", "::1") and u["role"] != "admin":
        raise AppError("프로그램 종료는 관리자만 할 수 있습니다.", 403)
    threading.Timer(0.4, lambda: SRV.shutdown()).start()
    return {"ok": True}


def lan_ips():
    ips = []
    try:
        so = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        so.connect(("10.255.255.255", 1))
        ips.append(so.getsockname()[0])
        so.close()
    except Exception:
        pass
    try:
        for ip in socket.gethostbyname_ex(socket.gethostname())[2]:
            if ip not in ips:
                ips.append(ip)
    except Exception:
        pass
    return [i for i in ips if not i.startswith("127.") and not i.startswith("169.254.")]


def api_net_info(u, d, h):
    return {"ips": lan_ips(), "port": PORT, "lan": HOST in ("0.0.0.0", ""), "here": h.client_address[0] in ("127.0.0.1", "::1")}


def api_info(u, d, h):
    user = CORE.user_by_token(h.token())
    return {"title": CORE.get("app_title"), "user": CORE.user_public(user) if user else None, "sound": CORE.get("sound") == "1",
            "digits": int(CORE.get("digits") or 0), "modes": core.MODES, "version": VERSION, "skin": CORE.get("skin"), "menu_order": json.loads(CORE.get("menu_order") or "[]")}


def _bundle_name():
    return "재고DB_이동파일_%s.stockdb" % time.strftime("%Y%m%d_%H%M")


def api_bundle_save(u, d, h):
    """DB·DB_백업 이동 파일을 이 PC 의 지정 폴더에 저장"""
    folder = str(d.get("folder") or "").strip()
    if not folder or not os.path.isdir(folder):
        raise AppError("저장할 폴더를 찾을 수 없습니다.")
    dest = os.path.join(folder, _bundle_name())
    try:
        r = CORE.bundle_export(dest, bool(d.get("db")), bool(d.get("master")))
    except OSError as e:
        raise AppError("폴더에 저장하지 못했습니다: %s" % e)
    r["path"] = dest
    return r


def api_bundle_info(u, d, h):
    return CORE.bundle_info(_tmpfile(d.get("id")))


def api_bundle_import(u, d, h):
    p = _tmpfile(d.get("id"))
    try:
        return CORE.bundle_import(p, bool(d.get("db")), d.get("master_mode"))
    finally:
        try:
            os.remove(p)
        except OSError:
            pass


def api_import(u, d, h):
    p = _tmpfile(d.get("id"))
    kind = d.get("kind")
    try:
        if kind == "db":
            return CORE.db_import_xlsx(p, d.get("sheet"), d.get("mode", "add"))
        if kind == "master":
            return CORE.master_import_xlsx(p, d.get("sheet"), d.get("mode", "merge"))
        if kind == "scan":
            return CORE.scan_import_xlsx(u, p, d.get("sheet"), d.get("mode", "replace"), d.get("name", ""))
        if kind == "reprice":
            return CORE.rp_import_xlsx(u, p, d.get("sheet"), d.get("mode", "append"))
        if kind == "data":
            return CORE.data_import(p)
        raise AppError("알 수 없는 불러오기 종류입니다.")
    finally:
        try:
            os.remove(p)
        except OSError:
            pass


def api_edit_pw(u, d, h):
    CORE.change_password(u, str(d.get("old", "")), str(d.get("new", "")))
    return {"ok": True}


def api_work_delete(u, d, h):
    return CORE.delete_work(u, d.get("key", ""))


VENDOR = {}          # 사용자별로 마지막에 올린 업체 파일 (메모리)


def _vendor_state(user, d):
    st = VENDOR.get(user["id"])
    if not st:
        raise AppError("업체 파일을 먼저 올려 주세요.")
    sheets = st["sheets"]
    name = d.get("sheet")
    sh = next((s for s in sheets if s["name"] == name), sheets[0])
    return st, sh


def _vendor_cols(sh, d):
    auto_h, auto_c = vendorio.detect(sh)
    hrow = d.get("hrow")
    hrow = auto_h if hrow in (None, "") else int(hrow)
    cols = dict(auto_c)
    given = d.get("cols")
    if isinstance(given, dict):
        for k in vendorio.KINDS:
            if k in given and given[k] not in (None, ""):
                cols[k] = int(given[k])
    return auto_h, auto_c, hrow, cols


def _vendor_excl(v):
    """삭제한 줄 번호 목록 -> set (리스트 또는 '1,2,3' 문자열)"""
    if v in (None, ""):
        return set()
    if isinstance(v, str):
        v = v.split(",")
    out = set()
    for x in v:
        try:
            out.add(int(x))
        except (TypeError, ValueError):
            pass
    return out


def vendor_reset(user, d):
    VENDOR.pop(user["id"], None)
    return {"ok": True}


def vendor_map(user, d):
    st, sh = _vendor_state(user, d)
    auto_h, auto_c, hrow, cols = _vendor_cols(sh, d)
    digits = int(CORE.get("digits") or 0)
    rows, rns = sh["rows"], sh["rn"]
    width = max((len(r) for r in rows[:300]), default=0)
    hdr = next((r for r, n in zip(rows, rns) if n == hrow), None) if hrow else None
    headers = []
    for i in range(width):
        t = "" if not hdr or i >= len(hdr) or hdr[i] is None else str(hdr[i]).strip()
        headers.append("%s열%s" % (core.xlsxio.col_name(i + 1), (" · " + t) if t else ""))
    head_rows = [[rn] + [("" if x is None else str(x))[:30] for x in r[:width]] for r, rn in list(zip(rows, rns))[:12]]
    res = {"name": st["name"], "sheets": [s["name"] for s in st["sheets"]], "sheet": sh["name"], "hrow": hrow, "auto_hrow": auto_h,
           "cols": cols, "auto": auto_c, "headers": headers, "head_rows": head_rows, "n_rows": len(rows), "digits": digits}
    try:
        ex = vendorio.extract(sh, hrow, cols, bool(d.get("merge", True)), digits)
    except vendorio.VendorError as e:
        res.update({"problem": str(e), "n_deleted": 0, "items": [], "skipped": [], "n_items": 0, "n_lines": 0, "n_dup": 0, "n_skipped": 0, "n_warn": 0, "sum_qty": 0})
        return res
    excl = _vendor_excl(d.get("excl"))
    allit = ex["items"]
    items = [i for i in allit if i["rn"] not in excl]
    n_del = len(allit) - len(items)
    del_lines = sum(i.get("lines", 1) for i in allit if i["rn"] in excl)
    res.update({"n_deleted": n_del, "items": items[:500], "n_items": len(items), "n_lines": ex["n_lines"] - del_lines, "n_dup": ex["n_dup"] - (del_lines - n_del),
                "skipped": ex["skipped"][:40], "n_skipped": len(ex["skipped"]),
                "n_warn": sum(1 for i in items if i["warn"]), "sum_qty": sum(i["qty"] for i in items)})
    if not items:
        res["problem"] = "변환할 줄이 없습니다. " + ("삭제한 줄을 되돌리거나 " if n_del else "") + "제목 줄 번호와 열을 확인하세요."
    return res


def vendor_file(user, q):
    st, sh = _vendor_state(user, q)
    cols = {k: (int(q[k]) if q.get(k, "") not in ("", None) else -1) for k in vendorio.KINDS}
    hrow = int(q.get("hrow") or 0)
    ex = vendorio.extract(sh, hrow, cols, q.get("merge", "1") == "1", 0)
    excl = _vendor_excl(q.get("excl"))
    items = [i for i in ex["items"] if i["rn"] not in excl]
    if not items:
        raise AppError("변환할 줄이 없습니다. 제목 줄 번호와 열을 확인하세요.")
    fmt = q.get("fmt", "sym")
    if fmt == "full":
        hdr, body, w, tag = ["바코드", "상품명", "단가", "수량"], [[i["bc"], i["name"], i["cost"], i["qty"]] for i in items], [22, 36, 12, 10], "업체추출"
    elif fmt == "cost":
        hdr, body, w, tag = ["바코드", "수량", "매입가"], [[i["bc"], i["qty"], i["cost"]] for i in items], [22, 10, 12], "심포니업로드_매입가포함"
    else:
        hdr, body, w, tag = ["바코드", "수량"], [[i["bc"], i["qty"]] for i in items], [22, 10], "심포니업로드"
    data = core.xlsxio.build_xlsx([{"name": "심포니업로드" if fmt != "full" else "업체추출", "rows": [hdr] + body, "widths": w}])
    stem = os.path.splitext(os.path.basename(st["name"] or "업체파일"))[0]
    stem = CORE.clean_name(stem)[:40] or "업체파일"
    return "%s_%s_%s.xlsx" % (tag, stem, core.today().replace("-", "")), data


def api_rcv_create(u, d, h):
    st, sh = _vendor_state(u, d)
    auto_h, auto_c, hrow, cols = _vendor_cols(sh, d)
    try:
        ex = vendorio.extract(sh, hrow, cols, True, 0)
    except vendorio.VendorError as e:
        raise AppError(str(e))
    excl = _vendor_excl(d.get("excl"))
    items = [i for i in ex["items"] if i["rn"] not in excl]
    return CORE.rcv_create(u, d.get("name"), items, st.get("name", ""))


API = {
    "login": api_login, "logout": api_logout, "info": api_info, "quit": api_quit, "datadir_info": api_datadir_info, "fs_list": api_fs_list, "fs_mkdir": api_fs_mkdir, "datadir_set": api_datadir_set,
    "password": api_edit_pw,
    "dup_info": lambda u, d, h: CORE.dup_info(),
    "settings": lambda u, d, h: CORE.settings(),
    "settings_save": lambda u, d, h: (CORE.save_settings(d), CORE.settings())[1],
    "bk_get": lambda u, d, h: CORE.bk_get(),
    "bk_save": lambda u, d, h: CORE.bk_save(d),
    "bk_run": lambda u, d, h: dict(CORE.bk_run(True), **CORE.bk_get()),
    "auto_get": lambda u, d, h: CORE.auto_get(),
    "auto_save": lambda u, d, h: CORE.auto_save(d),
    "auto_run": lambda u, d, h: dict(CORE.auto_run(True), **CORE.auto_get()),
    "workers": lambda u, d, h: {"workers": CORE.workers(u)},
    "syslog_get": lambda u, d, h: api_syslog(False),
    "syslog_clear": lambda u, d, h: api_syslog(True, True),
    "autostart_get": lambda u, d, h: api_autostart(False),
    "autostart_set": lambda u, d, h: api_autostart(True, bool(d.get("on"))),
    "users": lambda u, d, h: {"users": CORE.users_list()},
    "user_save": lambda u, d, h: (CORE.user_save(d), {"ok": True})[1],
    "user_delete": lambda u, d, h: (CORE.user_delete(d.get("id"), u), {"ok": True})[1],
    # scan
    "scan_view": lambda u, d, h: CORE.scan_view(u),
    "scan_meta": lambda u, d, h: (CORE.scan_set_meta(u, d), {"ok": True})[1],
    "scan_ver": lambda u, d, h: {"v": CORE.scan_ver(u)},
    "scan_recent": lambda u, d, h: (lambda v: {"rows": v["rows"], "n": v["n"], "kinds": v["kinds"], "qty": v["qty"], "meta": v["meta"]})(CORE.scan_view(u, int(d.get("n") or 10))),
    "net_info": api_net_info,
    "lan_set": api_lan_set,
    "port_set": api_port_set,
    "scan_add": lambda u, d, h: CORE.scan_add(u, str(d.get("bc", "")), d.get("qty")),
    "scan_delete": lambda u, d, h: (CORE.scan_delete(u, d.get("id")), {"ok": True})[1],
    "scan_update": lambda u, d, h: (CORE.scan_update(u, d.get("id"), d), {"ok": True})[1],
    "rp_view": lambda u, d, h: CORE.rp_view(u),
    "rp_meta": lambda u, d, h: CORE.rp_set_meta(u, d),
    "rp_add": lambda u, d, h: CORE.rp_add(u, str(d.get("bc", "")), d.get("qty")),
    "rp_update": lambda u, d, h: CORE.rp_update(u, int(d.get("id", 0)), str(d.get("field", "")), d.get("value")),
    "rp_delete": lambda u, d, h: (CORE.rp_delete(u, int(d.get("id", 0))), {"ok": True})[1],
    "rp_delete_last": lambda u, d, h: CORE.rp_delete_last(u),
    "rp_clear": lambda u, d, h: (CORE.rp_clear(u), {"ok": True})[1],
    "rp_refresh": lambda u, d, h: (CORE.rp_refresh(u), {"ok": True})[1],
    "rp_save": lambda u, d, h: CORE.rp_save(u),
    "rp_jobs": lambda u, d, h: {"jobs": CORE.rp_jobs(str(d.get("kw", "")).strip())},
    "rp_load": lambda u, d, h: CORE.rp_load(u, int(d.get("id", 0))),
    "rp_job_delete": lambda u, d, h: (CORE.rp_job_delete(u, int(d.get("id", 0))), {"ok": True})[1],
    "scan_clear": lambda u, d, h: (CORE.scan_clear(u), {"ok": True})[1],
    "result": lambda u, d, h: (lambda r: dict(r, rows=[{k: v for k, v in x.items() if k != "_row"} for x in r["rows"]]))(CORE.result(u)),
    "field_add": lambda u, d, h: CORE.field_add(d.get("name"), d.get("default")),
    "field_rename": lambda u, d, h: CORE.field_rename(d.get("old"), d.get("new")),
    "field_delete": lambda u, d, h: CORE.field_delete(d.get("name")),
    "field_move": lambda u, d, h: CORE.field_move(d.get("name"), d.get("delta", 0)),
    "menu_set": lambda u, d, h: (CORE.put("menu_order", json.dumps(d.get("order") or [], ensure_ascii=False)), {"ok": True})[1],
    "rcv_list": lambda u, d, h: {"sessions": CORE.rcv_sessions()},
    "rcv_create": api_rcv_create,
    "rcv_status": lambda u, d, h: (CORE.rcv_status_set(u, int(d.get("id", 0)), d.get("status")), {"ok": True})[1],
    "rcv_delete": lambda u, d, h: (CORE.rcv_delete(u, int(d.get("id", 0))), {"ok": True})[1],
    "rcv_scan": lambda u, d, h: CORE.rcv_scan(u, int(d.get("sid", 0)), str(d.get("bc", "")), d.get("qty")),
    "rcv_delete_last": lambda u, d, h: CORE.rcv_delete_last(u, int(d.get("sid") or 0)),
    "rcv_scan_delete": lambda u, d, h: (CORE.rcv_scan_delete(u, int(d.get("id", 0))), {"ok": True})[1],
    "rcv_exp_update": lambda u, d, h: (CORE.rcv_exp_update(u, int(d.get("id", 0)), d.get("field"), d.get("value")), {"ok": True})[1],
    "rcv_ver": lambda u, d, h: CORE.rcv_ver(int(d.get("sid", 0))),
    "rcv_view": lambda u, d, h: CORE.rcv_view(u, int(d.get("sid", 0))),
    "inv_list": lambda u, d, h: {"sessions": CORE.inv_sessions()},
    "inv_create": lambda u, d, h: CORE.inv_create(u, d.get("name")),
    "inv_status": lambda u, d, h: (CORE.inv_status(int(d.get("id", 0)), d.get("status")), {"ok": True})[1],
    "inv_delete": lambda u, d, h: (CORE.inv_delete(int(d.get("id", 0))), {"ok": True})[1],
    "inv_scan": lambda u, d, h: CORE.inv_scan(u, int(d.get("sid", 0)), d.get("zone"), str(d.get("bc", "")), d.get("qty")),
    "inv_delete_last": lambda u, d, h: CORE.inv_delete_last(u, int(d.get("sid") or 0)),
    "inv_scan_delete": lambda u, d, h: (CORE.inv_delete_scan(u, int(d.get("id", 0))), {"ok": True})[1],
    "inv_ver": lambda u, d, h: CORE.inv_ver(int(d.get("sid", 0))),
    "inv_view": lambda u, d, h: CORE.inv_view(u, int(d.get("sid", 0))),
    "inv_fields": lambda u, d, h: CORE.inv_fields(),
    "inv_export_set": lambda u, d, h: (CORE.put("inv_export_cols", json.dumps([str(x) for x in d.get("cols") or []], ensure_ascii=False)), {"ok": True})[1],
    "db_to_master": lambda u, d, h: CORE.db_to_master(),
    "master_edit_save": lambda u, d, h: CORE.master_edit_save(d),
    "bundle_save": api_bundle_save, "bundle_info": api_bundle_info, "bundle_import": api_bundle_import,
    "audit_list": api_audit_list,
    "safety_list": lambda u, d, h: CORE.safety_list(),
    "master_clear": lambda u, d, h: (CORE.master_clear(), {"ok": True})[1],
    "master_sort": lambda u, d, h: CORE.master_sort(d.get("key", "bc")),
    "master_dedup": lambda u, d, h: CORE.master_dedup(),
    "view_set": lambda u, d, h: {"view_cols": CORE.set_view_cols(d.get("cols") or [])},
    "export_preview": lambda u, d, h: CORE.export_preview(u, d.get("f") or []),
    "export_fields": lambda u, d, h: CORE.export_fields(),
    "export_set": lambda u, d, h: (CORE.set_export_cols(d.get("cols") or []), {"ok": True})[1],
    "vendor_map": lambda u, d, h: vendor_map(u, d),
    "vendor_reset": lambda u, d, h: vendor_reset(u, d),
    "save_work": lambda u, d, h: CORE.save_work(u, d),
    "work_cal": lambda u, d, h: CORE.work_cal(d.get("month"), d.get("worker") or None),
    "work_list": lambda u, d, h: {"rows": CORE.work_list(d.get("worker") or None, str(d.get("kw", ""))), "tags": CORE.work_tags()},
    "work_memo_set": lambda u, d, h: CORE.work_memo_set(u, str(d.get("key", "")), d.get("memo")),
    "work_view": lambda u, d, h: CORE.work_view(d.get("key", "")),
    "work_load": lambda u, d, h: CORE.load_work(u, d.get("key", ""), bool(d.get("replace"))),
    "work_delete": api_work_delete,
    "search_store": lambda u, d, h: CORE.search_store(str(d.get("kw", ""))),
    "search_log": lambda u, d, h: CORE.search_log(str(d.get("kw", "")), str(d.get("d1", "")), str(d.get("d2", "")), str(d.get("worker", ""))),
    # products
    "edit_lookup": lambda u, d, h: CORE.edit_lookup(str(d.get("bc", ""))),
    "edit_save": lambda u, d, h: CORE.edit_save(d),
    "price_lookup": lambda u, d, h: CORE.price_lookup(str(d.get("bc", "")), d.get("kind")),
    # grids
    "grid": lambda u, d, h: CORE.grid_page(d.get("table"), d.get("q", ""), d.get("page", 1), d.get("size", 100), d.get("sort"), bool(d.get("desc"))),
    "grid_update": lambda u, d, h: CORE.grid_update(d.get("table"), d.get("updates", []), u),
    "grid_add": lambda u, d, h: CORE.grid_add(d.get("table"), u),
    "grid_delete": lambda u, d, h: CORE.grid_delete(d.get("table"), d.get("ids", []), u),
    # db / master
    "db_paste": lambda u, d, h: CORE.db_import_paste(str(d.get("text", "")), d.get("mode", "add")),
    "db_import": api_import, "master_import": api_import, "import": api_import,
    "db_clear": lambda u, d, h: (CORE.db_clear(), {"ok": True})[1],
    "data_import": api_import,
    "reset_all": lambda u, d, h: CORE.reset_all(bool(d.get("db"))),
    "counts": lambda u, d, h: CORE.counts(),
}


# ------------------------------------------------------------------ start
def find_port(host, start):
    for p in range(start, start + 30):
        s = socket.socket()
        try:
            if not sys.platform.startswith("win"):
                s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            s.bind((host, p))
            s.close()
            return p
        except OSError:
            s.close()
    msgbox("No free port was found.")
    raise SystemExit("사용할 수 있는 포트를 찾지 못했습니다.")


def open_window(url):
    """open an app-style window (Chrome / Edge / Chromium) when available, else the default browser"""
    cands = []
    if sys.platform.startswith("win"):
        for base in (os.environ.get("ProgramFiles(x86)"), os.environ.get("ProgramFiles"), os.environ.get("LOCALAPPDATA")):
            if base:
                cands += [os.path.join(base, "Microsoft", "Edge", "Application", "msedge.exe"),
                          os.path.join(base, "Google", "Chrome", "Application", "chrome.exe")]
    else:
        for n in ("google-chrome", "google-chrome-stable", "chromium", "chromium-browser", "microsoft-edge"):
            p = shutil.which(n)
            if p:
                cands.append(p)
    for exe in cands:
        if exe and os.path.isfile(exe):
            try:
                subprocess.Popen([exe, "--app=" + url, "--window-size=1360,860"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                return
            except OSError:
                pass
    webbrowser.open(url)


def main():
    global CORE, TMP, SRV, DATA_DIR, DEFAULT_DATA, PORT, HOST, PENDING_HOST, PENDING_PORT
    ap = argparse.ArgumentParser()
    ap.add_argument("--host", default=None, help="접속을 받을 주소 (기본: 이 PC 만. 내부망 허용은 0.0.0.0 또는 설정 화면)")
    ap.add_argument("--port", type=int, default=None, help="접속 포트 (기본 8766, 설정 화면에서 바꾼 값이 있으면 그 값)")
    base = os.path.dirname(sys.executable) if getattr(sys, "frozen", False) else os.path.dirname(os.path.abspath(__file__))
    DEFAULT_DATA = os.path.join(base, "데이터")
    ap.add_argument("--data", default=None)
    ap.add_argument("--no-browser", action="store_true")
    ap.add_argument("--reset-admin", action="store_true", help="관리자(admin) 비밀번호를 admin 으로 되돌립니다")
    a = ap.parse_args()
    if not a.port:
        try:
            a.port = int(cfg_load().get("port") or 8766)
        except (TypeError, ValueError):
            a.port = 8766
    if not a.host:
        a.host = "0.0.0.0" if cfg_load().get("lan") else "127.0.0.1"
    if not a.data:
        a.data = cfg_load().get("data_dir") or DEFAULT_DATA
        if not os.path.isdir(a.data):
            try:
                os.makedirs(a.data, exist_ok=True)
            except OSError:
                msgbox("The saved data folder is not available:\n%s\nThe default folder is used instead." % a.data)
                a.data = DEFAULT_DATA
    DATA_DIR = a.data
    if not a.reset_admin:
        # already running? then just open another window instead of starting a second copy
        try:
            import urllib.request
            u0 = "http://127.0.0.1:%d/" % a.port
            if json.loads(urllib.request.urlopen(u0 + "ping", timeout=1.5).read().decode()).get("app") == "stockgeneric":
                if not a.no_browser:
                    open_window(u0)
                return
        except Exception:
            pass
    os.makedirs(a.data, exist_ok=True)
    TMP = os.path.join(a.data, "tmp")
    shutil.rmtree(TMP, ignore_errors=True)
    os.makedirs(TMP, exist_ok=True)
    CORE = core.Core(os.path.join(a.data, "stock.db"))
    if a.reset_admin:
        c = CORE.conn()
        salt, h = core.hash_pw("admin")
        r = c.execute("SELECT id FROM users WHERE username='admin'").fetchone()
        if r:
            c.execute("UPDATE users SET salt=?, pw=?, must_change=1, role='admin' WHERE id=?", (salt, h, r[0]))
        else:
            c.execute("INSERT INTO users(username,name,salt,pw,role,must_change,created) VALUES('admin','관리자',?,?,'admin',1,?)", (salt, h, core.now()))
        c.commit()
        print("관리자(admin) 비밀번호를 admin 으로 되돌렸습니다. 로그인하면 새 비밀번호를 정하게 됩니다.")
        return
    threading.Thread(target=auto_loop, daemon=True).start()
    port = find_port(a.host, a.port)
    srv = ThreadingHTTPServer((a.host, port), Handler)
    srv.daemon_threads = True
    SRV = srv
    PORT, HOST = port, a.host
    url = "http://%s:%d/" % ("127.0.0.1" if a.host in ("0.0.0.0", "") else a.host, port)
    print("재고관리 프로그램이 시작되었습니다: %s" % url)
    print("자료 폴더: %s" % a.data)
    print("이 창을 닫으면 프로그램이 종료됩니다. (종료: Ctrl+C)")
    if not a.no_browser:
        threading.Timer(0.6, lambda: open_window(url)).start()
    while True:
        try:
            srv.serve_forever()
        except KeyboardInterrupt:
            PENDING_HOST = None
        try:
            srv.server_close()
        except Exception:
            pass
        if not PENDING_HOST:
            break
        # 내부망 접속 켜기/끄기 -> 같은 포트로 새 주소에서 다시 시작
        nh, PENDING_HOST = PENDING_HOST, None
        np_, PENDING_PORT = (PENDING_PORT or port), None
        new = None
        for _i in range(20):
            try:
                new = ThreadingHTTPServer((nh, np_), Handler)
                break
            except OSError:
                time.sleep(0.3)
        if new is None:
            np_ = port
            new = ThreadingHTTPServer((a.host, port), Handler)
            nh = a.host
        port = PORT = np_
        new.daemon_threads = True
        srv = SRV = new
        HOST = nh
        print("접속 설정을 바꿨습니다: %s, 포트 %d" % ("내부망 허용" if nh == "0.0.0.0" else "이 PC 만", port))
    print("프로그램을 종료했습니다.")


if __name__ == "__main__":
    for _s in (sys.stdout, sys.stderr):
        try:
            _s.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass
    try:
        main()
    except SystemExit:
        raise
    except Exception:
        import traceback
        traceback.print_exc()
        try:
            _base = os.path.dirname(sys.executable) if getattr(sys, "frozen", False) else os.path.dirname(os.path.abspath(__file__))
            with open(os.path.join(_base, "error.log"), "w", encoding="utf-8") as _f:
                traceback.print_exc(file=_f)
        except Exception:
            pass
        print("\n[ERROR] program failed. Send error.log (or this screen) to z2ro@r2view.com")
        msgbox("The program stopped because of an error.\nSee error.log in the program folder and send it to z2ro@r2view.com")
        try:
            input("Press Enter to close...")
        except Exception:
            pass
        sys.exit(1)
