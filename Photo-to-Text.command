#!/bin/zsh
set -eu
cd "${0:A:h}"
if [[ ! -x .venv/bin/photo-text ]]; then
    print "Подготовьте окружение в папке проекта по инструкции из README.md"
    exit 1
fi
exec .venv/bin/photo-text gui
