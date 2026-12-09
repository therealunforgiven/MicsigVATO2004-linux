import os

sb_p = os.path.expanduser("~/micsig2004-driver-gemini/ui/scope_backend.py")
sb = open(sb_p).read()

sb = sb.replace(
    'if mode in ("Auto", "Normal", "Single"):',
    'if mode in ("Normal", "Single"):'
)
open(sb_p, "w").write(sb)
print("Fixed Auto & Free-Run sweep across all timebases!")
