#!/bin/zsh -f
set -eu
cd -- "${0:A:h}"
# A fresh checkout can start the bundled App without Python or developer tools.
version=2.0.1
archive="$PWD/macOS/NERO-Control-$version-macOS-arm64.zip"
app="$PWD/macOS/$version/NERO Control.app"
if [[ ! -x .venv/bin/python && -f "$archive" ]]; then
  if [[ ! -x "$app/Contents/MacOS/NERO Control" ]]; then
    /usr/bin/ditto -x -k "$archive" "${app:h}"
  fi
  exec /usr/bin/open "$app"
fi
for python in .venv/bin/python ../.venv/bin/python /opt/homebrew/Caskroom/miniforge/base/bin/python python3; do
  if [[ -x "$python" ]] || command -v "$python" >/dev/null 2>&1; then
    exec "$python" -B studio.py
  fi
done
print -u2 '请先安装 Python 3.10+ 并安装 requirements.txt 中的依赖。'
exit 1
