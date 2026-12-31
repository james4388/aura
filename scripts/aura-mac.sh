#!/bin/bash
# Gives Aura a job of your own on this Mac.
#
#   bash scripts/aura-mac.sh "Put the totals of sales.csv in summary.txt"
#   bash scripts/aura-mac.sh --model 26b "..."            with a certain model from your settings; a part of its name will do
#   bash scripts/aura-mac.sh --at 10.0.0.5 --model 26b "..."   the first time on a computer, with a model on another one: nothing else to set up
#   bash scripts/aura-mac.sh --folder ~/Documents/work "..."   in a folder of yours, instead of ~/Aura
#   bash scripts/aura-mac.sh                              Aura's own window, in your browser
#
# It asks you here before anything risky, like sending, buying or deleting. Ctrl+C lets you tell it something or stop it.
# Aura and its Python go in this folder (.venv); its settings and records are in ~/.aura.
set -euo pipefail
from="$PWD"
. "$(dirname "$0")/setup-mac.inc"
cd "$from"                       # a folder you give is taken from where you are
if [ $# -eq 0 ] && [ ! -f "${AURA_HOME:-$HOME/.aura}/config.toml" ]; then "$aura" setup; fi
missing="$("$aura" check --permissions 2>/dev/null)" && missing=""
if [ -n "$missing" ]; then
  echo
  echo "For jobs in your apps, macOS still has to allow this for the app you run this from (Terminal):"
  echo "$missing" | sed 's/^/  - /'
  echo "It is under System Settings, Privacy & Security. Jobs in the browser and with files work without it."
  echo
fi
caffeinate -i -w $$ &            # the Mac doesn't fall asleep half way through a job
if [ $# -eq 0 ]; then exec "$aura" app; fi
exec "$aura" run "$@"
