#!/bin/zsh -f
set -eu
cd -- "${0:A:h}"
unset PYTHONHOME PYTHONPATH
export PYTHONNOUSERSITE=1
for python in .venv/bin/python ../.venv/bin/python; do
  if [[ -x "$python" ]]; then
    exec "$python" -B studio.py
  fi
done
print -u2 '请先按照 README.md 建立 Python 3.13 环境。'
exit 1
