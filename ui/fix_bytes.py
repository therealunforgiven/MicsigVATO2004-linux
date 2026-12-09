import os
p = os.path.expanduser("~/micsig2004-driver-gemini/ui/scope_backend.py")
txt = open(p).read()
txt = txt.replace("frame_bytes = frame_samples * 4 * 4", "frame_bytes = frame_samples * 4")
txt = txt.replace("arr = np.frombuffer(raw, dtype='<f4').reshape(frame_samples, 4)", "arr = np.frombuffer(raw, dtype='<f4')")
txt = txt.replace('arr = np.frombuffer(raw, dtype="<f4").reshape(frame_samples, 4)', 'arr = np.frombuffer(raw, dtype="<f4")')
txt = txt.replace('traces = {f"CH{i+1}": arr[:, i].copy() for i in range(4)}', 'traces = {"CH1": arr.copy()}')
open(p, "w").write(txt)
print("Fixed binary frame size (400 KB)!")
