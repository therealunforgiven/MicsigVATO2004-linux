#!/usr/bin/env bash
export PATH="$HOME/micsig2004-driver-gemini/prefix/bin:$PATH"
export LD_LIBRARY_PATH="$HOME/micsig2004-driver-gemini/prefix/lib${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}"
cd "$HOME/micsig2004-driver-gemini/ui" || exit 1
exec python3 main.py
