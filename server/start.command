#!/bin/zsh
cd -- "${0:A:h:h}" || exit 1
export PYTHONPYCACHEPREFIX=/tmp/kiloray-pycache
exec /usr/bin/python3 server/server.py "$@"
