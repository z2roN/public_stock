#!/bin/bash
# 재고관리 프로그램 실행 (Linux / Mac)
cd "$(dirname "$0")"
PY=python3; command -v python3 >/dev/null || PY=python
exec $PY app.py "$@"
