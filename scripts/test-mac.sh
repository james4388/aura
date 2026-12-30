#!/bin/bash
# Tries Aura on this Mac and writes one report.
#
# Everything happens in a new throwaway folder: its own Python, its own packages, its own Chrome profile.
# It installs nothing for the Mac, changes no settings, uses no AI model, and opens only its own two windows
# (a small practice window, and a hidden browser). The report has versions, times and results, and no names,
# paths, window titles or files of yours.
#
# It works the mouse for about a minute, so leave the Mac alone until it is done.
#
# macOS asks you to let the app you run this from (Terminal) use Accessibility and Screen Recording. Only you
# can say yes. Without them the desktop parts can't work, and the rest still runs.
#
#     bash scripts/test-mac.sh
set -euo pipefail
source_dir="$(cd "$(dirname "$0")/.." && pwd)"
report="$source_dir/aura-report-mac.json"
box="$(mktemp -d "${TMPDIR:-/tmp}/aura-test-XXXXXXXX")"
case "$box" in */aura-test-*) ;; *) echo "No throwaway folder could be made."; exit 1 ;; esac
trap 'if [ "${1:-}" = "--keep" ]; then echo "Left in place: $box"; else rm -rf "${box:?}"; echo "The throwaway folder is gone."; fi' EXIT

export UV_CACHE_DIR="$box/cache" UV_PYTHON_INSTALL_DIR="$box/python" UV_UNMANAGED_INSTALL="$box/uv" UV_NO_CONFIG=1 UV_PYTHON_PREFERENCE=only-managed
export AURA_HOME="$box/home" AURA_WORKSPACE="$box/work"
unset PYTHONPATH PYTHONHOME VIRTUAL_ENV

uv="$(command -v uv || true)"
echo "This test downloads about 200 MB into a throwaway folder and deletes it at the end:"
[ -n "$uv" ] || echo "  - uv, which fetches the rest (from astral.sh)"
echo "  - Python 3.14, and the packages Aura uses"
echo "Nothing is installed for the Mac itself."
found=""
for app in "Google Chrome" "Microsoft Edge" "Chromium" "Brave Browser"; do
  if [ -d "/Applications/$app.app" ] || [ -d "$HOME/Applications/$app.app" ]; then found="$app"; break; fi
done
if [ -n "$found" ]; then echo "The browser jobs use $found, in a window and profile of their own."
else echo "Missing: Chrome, Edge, Brave or Chromium. The browser jobs will be skipped; the rest still runs."; fi
if [ -t 0 ]; then read -r -p "Press Return to start, or Ctrl+C to stop. " _; fi

echo "Setting up..."
if [ -z "$uv" ]; then
  curl -LsSf https://astral.sh/uv/install.sh -o "$box/get-uv.sh"
  sh "$box/get-uv.sh" >/dev/null 2>&1
  uv="$box/uv/uv"
fi
UV_PROJECT_ENVIRONMENT="$box/env" "$uv" sync --quiet --frozen --no-dev --no-editable --python 3.14 --project "$source_dir"

missing="$("$box/env/bin/python" -m aura check --permissions 2>/dev/null)" && missing=""
if [ -n "$missing" ]; then
  echo
  echo "macOS hasn't allowed this yet for the app you run this from (Terminal):"
  echo "$missing" | sed 's/^/  - /'
  echo "Turn it on under System Settings, Privacy & Security. If macOS says to quit and reopen Terminal, do that and run this test again."
  if [ -t 0 ]; then read -r -p "Press Return when it's on, or to go on without it. " _; fi
fi

echo "Testing. Please leave the mouse and keyboard alone until it says it's done."
nice -n 10 "$box/env/bin/python" -m aura check --report "$report" || true
echo
echo "Report: $report"
echo "You can open it to see what is in it before you send it."
