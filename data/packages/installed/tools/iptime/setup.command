#!/bin/zsh
set -eu
cd -- "${0:A:h}"
exec ../../../../../.venv/bin/python3 -E -s iptime_setup.py
