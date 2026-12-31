# Read by the other scripts here: gets Aura ready in this folder, and sets $here and $aura.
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
