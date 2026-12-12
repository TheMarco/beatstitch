#!/bin/zsh
cd "${0:A:h}" || exit 1
exec .venv/bin/python desktop_app.py --data-dir "$PWD/outputs/preview" "$@"
