#!/bin/bash
# Linux 용 단독 실행 파일을 만듭니다. (한 번만 실행, 인터넷 필요)
cd "$(dirname "$0")"
python3 -m pip install --user pyinstaller
python3 -m PyInstaller --noconfirm --onefile --noconsole --name jaego --add-data "static:static" app.py
echo "완료: dist/jaego"
