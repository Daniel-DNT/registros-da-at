#!/bin/sh
# Instala na primeira vez (precisa de internet) e liga o servidor.
cd "$(dirname "$0")" || exit 1
if ! venv/bin/python -c "import flask, waitress, segno" 2>/dev/null; then
    python3 -m venv venv && venv/bin/python -m pip install -r requirements.txt || exit 1
fi
exec venv/bin/python iniciar.py
