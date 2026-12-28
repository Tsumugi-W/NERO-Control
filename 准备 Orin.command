#!/bin/zsh -f
set -eu
exec /usr/bin/ssh -t -o StrictHostKeyChecking=yes -o ForwardAgent=no j@j-agx.local 'cd /home/j/NERO-Control && exec .venv/bin/python -B tools/prepare_orin.py'
