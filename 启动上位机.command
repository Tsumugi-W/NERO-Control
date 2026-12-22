#!/bin/zsh -f
set -eu
cd -- "${0:A:h}"
for python in .venv/bin/python ../.venv/bin/python /opt/homebrew/Caskroom/miniforge/base/bin/python python3; do
  if [[ -x "$python" ]] || command -v "$python" >/dev/null 2>&1; then
    exec "$python" -B studio.py
  fi
done
print -u2 '请先安装 Python 3.10+ 并安装 requirements.txt 中的依赖。'
exit 1
