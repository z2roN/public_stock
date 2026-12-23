#!/bin/bash
# Run in the background (no terminal needed). Stop with the "program exit" button in the program.
cd "$(dirname "$0")"
PY=python3; command -v python3 >/dev/null || PY=python
nohup $PY app.py >/dev/null 2>&1 &
