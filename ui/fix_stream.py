import os
p = os.path.expanduser("~/micsig2004-driver-gemini/ui/scope_backend.py")
txt = open(p).read()
txt = txt.replace('cmd = ["sigrok-cli", "-d", self.driver]', 'cmd = ["stdbuf", "-o0", "sigrok-cli", "-d", self.driver]')
txt = txt.replace('self._proc.stdout.read(65536)', 'self._proc.stdout.read1(65536)')
open(p, "w").write(txt)
print("Unbuffered streaming enabled!")
