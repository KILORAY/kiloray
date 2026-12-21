#!/bin/zsh
cd -- "${0:A:h:h}" || exit 1
if [[ -d desktop/artifacts/KILORAY.app ]]; then
  exec /usr/bin/open "$PWD/desktop/artifacts/KILORAY.app"
fi
unset ELECTRON_RUN_AS_NODE
exec ./desktop/node_modules/.bin/electron "$PWD/desktop"
