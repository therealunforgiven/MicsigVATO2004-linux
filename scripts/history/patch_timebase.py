import os


def _driver_dir():
    here = os.path.dirname(os.path.abspath(__file__))
    rel = os.path.abspath(os.path.join(here, "..", "..", "src", "hardware", "micsig-vto2004"))
    if os.path.isdir(rel):
        return rel
    home = os.path.expanduser("~/MicsigVATO2004-linux/src/hardware/micsig-vto2004")
    return home if os.path.isdir(home) else rel


base = _driver_dir()

# 1. Update api.c timebases table and config_set
api_p = os.path.join(base, "api.c")
api = open(api_p).read()

old_tb = '''static const uint64_t timebases[][2] = {
\t{ 200, 1000000 },
};'''

new_tb = '''static const uint64_t timebases[][2] = {
\t{ 200, 1000000 },
\t{ 1, 1000 },
\t{ 2, 1000 },
\t{ 5, 1000 },
\t{ 10, 1000 },
\t{ 20, 1000 },
};'''

api = api.replace(old_tb, new_tb)
api = api.replace(
'''\tcase SR_CONF_TIMEBASE:
\t\tif (devc->depth_want == VTO_DEPTH_CONFIRMED) {
\t\t\t*data = g_variant_new("(tt)",
\t\t\t\t\ttimebases[0][0], timebases[0][1]);
\t\t} else {''',
'''\tcase SR_CONF_TIMEBASE:
\t\tif (devc->tb_idx >= 0 && devc->tb_idx < (int)ARRAY_SIZE(timebases)) {
\t\t\t*data = g_variant_new("(tt)",
\t\t\t\t\ttimebases[devc->tb_idx][0], timebases[devc->tb_idx][1]);
\t\t} else {'''
)
api = api.replace(
'''\tcase SR_CONF_TIMEBASE:
\t\tif (std_u64_tuple_idx(data, ARRAY_AND_SIZE(timebases)) < 0)
\t\t\treturn SR_ERR_ARG;
\t\tdevc->depth_want = VTO_DEPTH_CONFIRMED;
\t\tbreak;''',
'''\tcase SR_CONF_TIMEBASE:
\t\tidx = std_u64_tuple_idx(data, ARRAY_AND_SIZE(timebases));
\t\tif (idx < 0)
\t\t\treturn SR_ERR_ARG;
\t\tdevc->tb_idx = idx;
\t\tdevc->depth_want = VTO_DEPTH_CONFIRMED;
\t\tbreak;'''
)
open(api_p, "w").write(api)

# 2. Add tb_idx and r7_div_prog to protocol.h
ph_p = os.path.join(base, "protocol.h")
ph = open(ph_p).read()
ph = ph.replace("\tuint64_t depth_prog;", "\tuint64_t depth_prog;\n\tint tb_idx;\n\tuint32_t r7_div_prog;")
open(ph_p, "w").write(ph)

# 3. Update protocol.c to write Register 7 divider and scale reported_rate
pc_p = os.path.join(base, "protocol.c")
pc = open(pc_p).read()

pc = pc.replace("\tdevc->depth_prog = VTO_DEPTH_CONFIRMED;", "\tdevc->depth_prog = VTO_DEPTH_CONFIRMED;\n\tdevc->tb_idx = 0;\n\tdevc->r7_div_prog = 1;")

r7_fn = '''
static uint32_t tb_div_for_idx(int idx)
{
\tstatic const uint32_t divs[6] = { 1, 5, 10, 25, 50, 100 };
\tif (idx < 0 || idx > 5)
\t\treturn 1;
\treturn divs[idx];
}

static int prog_timebase(const struct sr_dev_inst *sdi)
{
\tstruct dev_context *devc = sdi->priv;
\tuint32_t div = tb_div_for_idx(devc->tb_idx);
\tuint32_t r7[2] = { div, div };
\tif (div == devc->r7_div_prog)
\t\treturn SR_OK;
\tif (send_fpga(sdi, 7, r7, 2) != SR_OK)
\t\treturn SR_ERR_IO;
\tdevc->r7_div_prog = div;
\tsr_info("Timebase divider R7 = {%u, %u} (effective sample clock %llu Hz).",
\t\tdiv, div, (unsigned long long)(VTO_ACQ_HZ / div));
\treturn SR_OK;
}
'''

pc = pc.replace("static int prog_depth(const struct sr_dev_inst *sdi)", r7_fn + "\nstatic int prog_depth(const struct sr_dev_inst *sdi)")
pc = pc.replace("\tret = prog_depth(sdi);", "\tret = prog_timebase(sdi);\n\tif (ret != SR_OK)\n\t\treturn ret;\n\tret = prog_depth(sdi);")
pc = pc.replace(
    "rate = vto_delivered_hz(VTO_ACQ_HZ, (uint32_t)devc->depth_prog,\n\t\t\tinfo.wave_len);",
    "rate = vto_delivered_hz(VTO_ACQ_HZ / (devc->r7_div_prog ? devc->r7_div_prog : 1u), (uint32_t)devc->depth_prog,\n\t\t\tinfo.wave_len);"
)
open(pc_p, "w").write(pc)
print("Patched C driver for hardware timebase R7!")
