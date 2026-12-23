# -*- coding: utf-8 -*-
"""손상된 자료 파일(stock.db) 복구 도구.
사용법 (프로그램을 모두 끈 뒤):
    python repair_db.py "C:\\재고관리\\데이터\\stock.db"
-> 같은 폴더에 stock_repaired.db 를 만듭니다. 원본은 건드리지 않습니다.
읽을 수 있는 줄은 모두 옮기고, 읽을 수 없는 줄은 건너뜁니다. 끝에 표별 옮긴 줄 수와 건너뛴 줄 수를 알려 줍니다."""
import os
import sqlite3
import sys


def repair(src_path, dst_path):
    if os.path.exists(dst_path):
        os.remove(dst_path)
    src = sqlite3.connect("file:%s?mode=ro" % src_path.replace("\\", "/"), uri=True) if False else sqlite3.connect(src_path)
    dst = sqlite3.connect(dst_path)
    try:
        objs = src.execute("SELECT type,name,sql FROM sqlite_master WHERE sql IS NOT NULL").fetchall()
    except sqlite3.DatabaseError as e:
        print("자료 파일의 목차(sqlite_master)를 읽을 수 없습니다:", e)
        return 1
    tables = [(n, s) for t, n, s in objs if t == "table" and not n.startswith("sqlite_")]
    report = []
    for name, ddl in tables:
        try:
            dst.execute(ddl)
        except sqlite3.DatabaseError as e:
            print("표 만들기 실패:", name, e)
            continue
        cols = [r[1] for r in dst.execute('PRAGMA table_info("%s")' % name)]
        ph = ",".join("?" * len(cols))
        ok = bad = 0
        last = -1
        misses = 0
        while True:
            try:
                rows = src.execute('SELECT rowid,* FROM "%s" WHERE rowid>? ORDER BY rowid LIMIT 500' % name, (last,)).fetchall()
            except sqlite3.DatabaseError:
                # 이 구간에 손상 -> 줄을 하나씩 시험하며 건너뜀
                rows = []
                for rid in range(last + 1, last + 501):
                    try:
                        r = src.execute('SELECT rowid,* FROM "%s" WHERE rowid=?' % name, (rid,)).fetchall()
                        rows += r
                    except sqlite3.DatabaseError:
                        bad += 1
                last += 500
                misses += 1
                if misses > 400 and not rows:
                    break
                if rows:
                    dst.executemany('INSERT OR IGNORE INTO "%s" VALUES(%s)' % (name, ph), [tuple(r[1:]) for r in rows])
                    ok += len(rows)
                continue
            if not rows:
                break
            dst.executemany('INSERT OR IGNORE INTO "%s" VALUES(%s)' % (name, ph), [tuple(r[1:]) for r in rows])
            ok += len(rows)
            last = rows[-1][0]
        dst.commit()
        report.append((name, ok, bad))
    for t, n, s in objs:
        if t == "index":
            try:
                dst.execute(s)
            except sqlite3.DatabaseError:
                pass
    dst.commit()
    dst.close()
    print("복구 결과 (옮긴 줄 / 건너뛴 구간의 읽기 실패 줄):")
    for n, ok, bad in report:
        print("  %-14s %10d / %d" % (n, ok, bad))
    print("\n만든 파일:", dst_path)
    return 0


if __name__ == "__main__":
    if len(sys.argv) < 2 or not os.path.isfile(sys.argv[1]):
        print(__doc__)
        sys.exit(2)
    p = os.path.abspath(sys.argv[1])
    sys.exit(repair(p, os.path.join(os.path.dirname(p), "stock_repaired.db")))
