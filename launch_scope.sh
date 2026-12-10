#!/usr/bin/env bash
# Launch the diagnostic scope from this repo. A clean upstream fast-forward
# is applied first, with a short timeout, so this process runs the new code.
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
if [[ -d "$ROOT/prefix/bin" ]]; then
  PREFIX="$ROOT/prefix"
elif [[ -d "$HOME/micsig2004-driver-gemini/prefix/bin" ]]; then
  PREFIX="$HOME/micsig2004-driver-gemini/prefix"
else
  PREFIX="$ROOT/prefix"
fi
export PATH="$PREFIX/bin:$PATH"
export LD_LIBRARY_PATH="$PREFIX/lib${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}"

NO_UPDATE=0
if [[ "${MICSIG_NO_UPDATE:-}" == "1" ]]; then
  NO_UPDATE=1
fi
ARGS=()
for arg in "$@"; do
  if [[ "$arg" == "--no-update" ]]; then
    NO_UPDATE=1
  else
    ARGS+=("$arg")
  fi
done

if [[ "$NO_UPDATE" != "1" ]]; then
  shell_out="$(python3 "$ROOT/ui/update_check.py" --repo "$ROOT" --shell 2>/dev/null || true)"
  if [[ -n "$shell_out" ]]; then
    eval "$shell_out"
  fi
fi

cd "$ROOT/ui" || exit 1
exec python3 main.py "${ARGS[@]}"
