#!/bin/bash
# Tries Aura on this Mac and writes one report.
#
# Everything happens in a new throwaway folder: its own Python, its own packages, its own Chrome profile.
# It installs nothing for the Mac, changes no settings, uses no AI model, and opens only its own two windows
# (a small practice window, and a hidden browser). The report has versions, times and results, and no names,
# paths, window titles or files of yours.
#
# macOS asks once to let the app you run this from (Terminal) use Accessibility and Screen Recording. Without
# them the desktop parts are reported as failed and the rest still runs.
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

echo "Setting up in a throwaway folder (about 200 MB)..."
uv="$(command -v uv || true)"
if [ -z "$uv" ]; then
  curl -LsSf https://astral.sh/uv/install.sh -o "$box/get-uv.sh"
  sh "$box/get-uv.sh" >/dev/null 2>&1
  uv="$box/uv/uv"
fi
"$uv" venv --quiet --python 3.12 "$box/env"
"$uv" pip install --quiet --python "$box/env/bin/python" "$source_dir"

nice -n 10 "$box/env/bin/python" -m aura check --report "$report" || true
echo
echo "Report: $report"
echo "You can open it to see what is in it before you send it."
