import os

sb_p = os.path.expanduser("~/micsig2004-driver-gemini/ui/scope_backend.py")
sb = open(sb_p).read()

old_block = '''        if mode in ("Normal", "Single"):
            cmd += [
                "--config", f"triggersource={self.settings['triggersource']}",
                "--config", f"triggerslope={self.settings['triggerslope']}",
                "--config", f"triggerlevel={self.settings['triggerlevel']:.3f}",
                "--config", f"device_mode={mode}",
            ]'''

new_block = '''        if mode == "No Trigger (Free-Run)":
            cmd += ["--config", "device_mode=Auto"]
        elif mode in ("Normal", "Single"):
            cmd += [
                "--config", f"triggersource={self.settings['triggersource']}",
                "--config", f"triggerslope={self.settings['triggerslope']}",
                "--config", f"triggerlevel={self.settings['triggerlevel']:.3f}",
                "--config", f"device_mode={mode}",
            ]'''

assert old_block in sb, "old_block not found"
sb = sb.replace(old_block, new_block)
open(sb_p, "w").write(sb)
print("No Trigger (Free-Run) updated!")
