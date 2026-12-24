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

target = '''\tif ((ver & 0xff) >= 6) {
\t\tsr_err("FX2 low byte %u means the LS08D1500 ADC. The only "
\t\t\t"init sequence we have is from version 0x0105. "
\t\t\t"Refusing to upload or send commands. A bitstream for "
\t\t\t"that ADC would be installed as %s.",
\t\t\tver & 0xff, VTO_FW_TOP7);
\t\tgoto err;
\t}'''

fast_open = target + '''

\tif (st[2] == 2 && st[3] == 2) {
\t\tsr_info("FPGA already configured (B3 2/2); skipping upload and init.");
\t\tdevc->r240_next = 0x50;
\t\tif (send_r240(sdi, 0x11, 0) != SR_OK)
\t\t\tgoto err;
\t\tdrain_in(hdl, VTO_EP_DATA, "EP6");
\t\tdrain_in(hdl, VTO_EP_STATUS, "EP4");
\t\tdevc->ready = 1;
\t\treturn SR_OK;
\t}'''

assert target in txt, "Target block not found in protocol.c"
if "FPGA already configured (B3 2/2)" not in txt:
    txt = txt.replace(target, fast_open)
    open(p, "w").write(txt)
    print("Patched protocol.c with fast B3 check!")
else:
    print("Already patched!")
