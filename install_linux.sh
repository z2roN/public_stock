#!/bin/bash
# 재고관리 프로그램 - 리눅스 설치 도우미
#   ./install_linux.sh            : 실행 권한 설정 + 응용프로그램 메뉴/바탕화면 아이콘 만들기
#   ./install_linux.sh --service  : 위 내용 + 부팅 때 자동 실행(서버 모드, 같은 네트워크의 다른 PC 접속 가능)
#   ./install_linux.sh --uninstall: 아이콘/자동 실행 설정 지우기 (자료 폴더는 지우지 않음)
set -e
cd "$(dirname "$0")"
DIR="$(pwd)"
PY=python3; command -v python3 >/dev/null || PY=python
APPS="$HOME/.local/share/applications"
UNIT="$HOME/.config/systemd/user/stockmanager.service"

if [ "$1" = "--uninstall" ]; then
  rm -f "$APPS/stockmanager.desktop" "$HOME/Desktop/stockmanager.desktop" "$HOME/바탕화면/stockmanager.desktop"
  systemctl --user disable --now stockmanager.service 2>/dev/null || true
  rm -f "$UNIT"
  echo "아이콘과 자동 실행 설정을 지웠습니다. (자료 폴더는 그대로입니다)"
  exit 0
fi

if ! $PY -c 'import sys; sys.exit(0 if sys.version_info >= (3,9) else 1)' 2>/dev/null; then
  echo "[오류] Python 3.9 이상이 필요합니다. 설명서의 '준비' 장을 보세요."
  exit 1
fi
echo "Python: $($PY --version)"
chmod +x run.sh run_bg.sh build_linux.sh install_linux.sh 2>/dev/null || true

mkdir -p "$APPS"
cat > "$APPS/stockmanager.desktop" <<EOF
[Desktop Entry]
Type=Application
Name=재고관리
Comment=바코드 재고관리 프로그램
Exec=bash "$DIR/run_bg.sh"
Path=$DIR
Terminal=false
Categories=Office;
EOF
chmod +x "$APPS/stockmanager.desktop"
for D in "$HOME/Desktop" "$HOME/바탕화면"; do
  if [ -d "$D" ]; then cp "$APPS/stockmanager.desktop" "$D/stockmanager.desktop"; chmod +x "$D/stockmanager.desktop"; fi
done
echo "응용프로그램 메뉴(재고관리)와 바탕화면에 실행 아이콘을 만들었습니다."
echo "(바탕화면 아이콘이 '신뢰하지 않음'으로 보이면 아이콘을 오른쪽 클릭 → '실행 허용'을 누르세요)"

if [ "$1" = "--service" ]; then
  mkdir -p "$(dirname "$UNIT")"
  cat > "$UNIT" <<EOF
[Unit]
Description=Stock Manager (재고관리)
After=network.target

[Service]
WorkingDirectory=$DIR
ExecStart=$(command -v $PY) $DIR/app.py --host 0.0.0.0 --no-browser
Restart=on-failure

[Install]
WantedBy=default.target
EOF
  systemctl --user daemon-reload
  systemctl --user enable --now stockmanager.service
  echo "자동 실행을 켰습니다. 부팅 후 로그인 없이도 켜지게 하려면 한 번만:  sudo loginctl enable-linger $USER"
  echo "접속 주소:  http://$(hostname -I 2>/dev/null | awk '{print $1}'):8765/"
fi
echo "완료."
