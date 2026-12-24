import os


def _driver_dir():
    here = os.path.dirname(os.path.abspath(__file__))
    rel = os.path.abspath(os.path.join(here, "..", "..", "src", "hardware", "micsig-vto2004"))
    if os.path.isdir(rel):
        return rel
    home = os.path.expanduser("~/MicsigVATO2004-linux/src/hardware/micsig-vto2004")
    return home if os.path.isdir(home) else rel


p = os.path.join(_driver_dir(), "protocol.c")
txt = open(p).read()

old_fast = '''\tif (st[2] == 2 && st[3] == 2) {
\t\tsr_info("FPGA already configured (B3 2/2); skipping upload and init.");
\t\tdevc->r240_next = 0x50;
\t\tif (send_r240(sdi, 0x11, 0) != SR_OK)
\t\t\tgoto err;
\t\tdrain_in(hdl, VTO_EP_DATA, "EP6");
\t\tdrain_in(hdl, VTO_EP_STATUS, "EP4");
\t\tdevc->ready = 1;
\t\treturn SR_OK;
\t}'''

new_fast = '''\tif (st[2] == 2 && st[3] == 2) {
\t\tsr_info("FPGA already configured (B3 2/2); skipping bitstream upload.");
\t\tgoto init_regs;
\t}'''

assert old_fast in txt, "old_fast block not found"
txt = txt.replace(old_fast, new_fast)
txt = txt.replace('\tif (replay_init(sdi) != SR_OK)', 'init_regs:\n\tif (replay_init(sdi) != SR_OK)')
open(p, "w").write(txt)
print("Updated B3 fast-open to keep replay_init!")
