#!/bin/bash
# Aura's practice jobs on this Mac: first the tools alone, then a real model on the same jobs.
#
#   bash scripts/try-model-mac.sh                       Claude, paid by use
#   bash scripts/try-model-mac.sh --at that-computer.local  a model on another computer of yours (Ollama or LM Studio), free
#
# The first part costs nothing. Before the second it says what it may cost and waits for your yes, and it stops by
# itself before the limit: $3 unless you add --limit 5. A key is typed at a prompt that shows nothing and is kept in
# your Mac's Keychain, never in a file, a command or the report.
#
# Do every job three times, and then other jobs with and without the newest change to Aura, with:
#   --repeats 3 --prove
#
# See in 40 minutes whether a model does as well when it thinks less, with:
#   --repeats 0 --prove think-less --minutes 40
#
# Aura and its Python go in this folder (.venv). Its settings and results go in ~/.aura, so that models can be
# compared later. Ctrl+C stops it: what is done is kept, and the same command goes on from there.
# The jobs work the mouse now and then, so leave the Mac alone until it says that the mouse is yours again. The Mac stays awake until it's done.
set -euo pipefail
here="$(cd "$(dirname "$0")/.." && pwd)"
cd "$here"
unset PYTHONPATH PYTHONHOME VIRTUAL_ENV

uv="$(command -v uv || true)"
[ -n "$uv" ] || { [ -x "$here/.tools/uv" ] && uv="$here/.tools/uv"; } || true
if [ -z "$uv" ]; then
  echo "uv, which fetches Aura's Python and packages, isn't on this Mac. It can go in this folder only, from astral.sh."
  read -r -p "Get it? y or n: " yes
  case "$yes" in y|Y|yes) ;; *) echo "Nothing was changed."; exit 1 ;; esac
  get="$(mktemp)"
  curl -LsSf https://astral.sh/uv/install.sh -o "$get"
  UV_UNMANAGED_INSTALL="$here/.tools" sh "$get" >/dev/null 2>&1
  rm -f "$get"
  uv="$here/.tools/uv"
fi
echo "Setting up Aura in this folder..."
"$uv" sync --quiet --frozen --no-dev --python 3.14
aura="$here/.venv/bin/aura"

missing="$("$aura" check --permissions 2>/dev/null)" && missing=""
if [ -n "$missing" ]; then
  echo
  echo "macOS hasn't allowed this yet for the app you run this from (Terminal):"
  echo "$missing" | sed 's/^/  - /'
  echo "Turn it on under System Settings, Privacy & Security, then quit that app, open it again and run this once more."
  echo "Without it, the two desktop jobs are left out."
  read -r -p "Press Return to go on without it, or Ctrl+C to stop. " _
fi
caffeinate -di -w $$ &           # it keeps the Mac awake until this is done, and Ctrl+C doesn't reach it
exec "$aura" lab bench --report "$here/aura-bench-$(date +%Y%m%d-%H%M).json" "$@"
