#!/usr/bin/env bash
# Launch the diagnostic scope from this repo. A clean upstream fast-forward
# is applied first, with a short timeout, so this process runs the new code.
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
if [[ -d "$ROOT/prefix/bin" ]]; then
  PREFIX="$ROOT/prefix"
elif [[ -d "$HOME/MicsigVATO2004-linux/prefix/bin" ]]; then
  PREFIX="$HOME/MicsigVATO2004-linux/prefix"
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

# The UI can move ahead of the installed driver. Live V/div changes need the
# rebuilt library; an older prefix keeps the previous restart path.
driver_src="$ROOT/src/hardware/micsig-vto2004/protocol.c"
driver_lib=""
for candidate in "$PREFIX/lib/libsigrok.so" "$PREFIX/lib/"libsigrok.so.*; do
  if [[ -f "$candidate" ]]; then
    driver_lib="$candidate"
    break
  fi
done
if [[ -f "$driver_src" && -n "$driver_lib" && "$driver_src" -nt "$driver_lib" ]]; then
  if [[ "${MICSIG_REBUILD_DRIVER:-}" == "1" && -f "$ROOT/scripts/build-libsigrok.sh" ]]; then
    echo "Driver source is newer than $driver_lib. Rebuilding." >&2
    PREFIX="$PREFIX" bash "$ROOT/scripts/build-libsigrok.sh" >&2 || \
      echo "Driver rebuild failed. Live setting changes will restart capture." >&2
  else
    echo "Driver source is newer than $driver_lib." >&2
    echo "Rebuild with: PREFIX=\"$PREFIX\" bash scripts/build-libsigrok.sh" >&2
    echo "Until then, V/div and timebase changes restart capture instead of applying live." >&2
    export MICSIG_UPDATE_NOTICE="Driver library is older than the UI. Rebuild the driver so live setting changes apply without a capture restart."
  fi
fi

cd "$ROOT/ui" || exit 1
exec python3 main.py "${ARGS[@]}"
