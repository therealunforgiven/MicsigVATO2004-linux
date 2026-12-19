import os


def _driver_dir():
    here = os.path.dirname(os.path.abspath(__file__))
    rel = os.path.abspath(os.path.join(here, "..", "..", "src", "hardware", "micsig-vto2004"))
    if os.path.isdir(rel):
        return rel
    home = os.path.expanduser("~/MicsigVATO2004-linux/src/hardware/micsig-vto2004")
    return home if os.path.isdir(home) else rel


base = _driver_dir()

# 1. Patch api.c: add dual/either edge ("e")
with open(os.path.join(base, "api.c"), "r") as f:
    api = f.read()

api = api.replace(
'''static const char *trigger_slopes[] = {
\t"r", "f",
};''',
'''static const char *trigger_slopes[] = {
\t"r", "f", "e",
};'''
)
api = api.replace(
'''\tcase SR_CONF_TRIGGER_SLOPE:
\t\t*data = g_variant_new_string(
\t\t\t\tdevc->slope_want ? "f" : "r");
\t\tbreak;''',
'''\tcase SR_CONF_TRIGGER_SLOPE:
\t\t*data = g_variant_new_string(
\t\t\t\ttrigger_slopes[devc->slope_want]);
\t\tbreak;'''
)
with open(os.path.join(base, "api.c"), "w") as f:
    f.write(api)

# 2. Patch frame.h: declare vto_r55_level_code and update comment
with open(os.path.join(base, "frame.h"), "r") as f:
    fh = f.read()

fh = fh.replace(
'''SR_PRIV void vto_trigger_regs(uint32_t out[4], int source, int slope_fall,
\t\tint normal);''',
'''SR_PRIV void vto_trigger_regs(uint32_t out[4], int source, int slope_mode,
\t\tint normal);
SR_PRIV uint16_t vto_r55_level_code(double volts, double vdiv, double probe);'''
)
with open(os.path.join(base, "frame.h"), "w") as f:
    f.write(fh)

# 3. Patch frame.c: add calibrated R55 level calculation
with open(os.path.join(base, "frame.c"), "r") as f:
    fc = f.read()

r55_fn = '''
SR_PRIV uint16_t vto_r55_level_code(double volts, double vdiv, double probe)
{
\tdouble counts, code;
\tlong ic;

\tif (vdiv <= 0.0 || probe <= 0.0)
\t\treturn 0x5b4bu;
\tcounts = (volts / (vdiv * probe)) * (double)VTO_PX_PER_DIV;
\t/* Calibrated at 1 V/div: 0 counts = 0x5b4b (23371), 42.67 codes/count. */
\tcode = 23371.0 + counts * (128.0 / 3.0);
\tif (code < 0.0)
\t\tcode = 0.0;
\tif (code > 65535.0)
\t\tcode = 65535.0;
\tic = (long)(code + 0.5);
\treturn (uint16_t)ic;
}
'''
if "vto_r55_level_code" not in fc:
    fc = fc + r55_fn
with open(os.path.join(base, "frame.c"), "w") as f:
    f.write(fc)

# 4. Patch protocol.h: add settle_drop counter
with open(os.path.join(base, "protocol.h"), "r") as f:
    ph = f.read()

ph = ph.replace(
'''\tint frames_got;''',
'''\tint frames_got;
\tint settle_drop;'''
)
with open(os.path.join(base, "protocol.h"), "w") as f:
    f.write(ph)

# 5. Patch protocol.c: hysteresis 0x80, calibrated R55, settle_drop
with open(os.path.join(base, "protocol.c"), "r") as f:
    pc = f.read()

pc = pc.replace(
'''\tdevc->r55[3] = 0x2be52de5u;''',
'''\tdevc->r55[3] = 0x80e580e5u;'''
)

old_prog_level = '''static int prog_level(const struct sr_dev_inst *sdi)
{
\tstruct dev_context *devc;
\tdouble vdiv, probe, px;
\tint ipx, neg, mag, src;
\tuint32_t words[5];
\tuint16_t half;

\tdevc = sdi->priv;
\tif (!devc->level_set)
\t\treturn SR_OK;
\tif (devc->level_prog_set && devc->level_want == devc->level_prog &&
\t\t\tdevc->src_want == devc->src_prog)
\t\treturn SR_OK;
\tif (!devc->level_warned) {
\t\tsr_warn("Trigger-level volts are encoded as an untested "
\t\t\t"15-bit pixel code in R55. Leave triggerlevel unset "
\t\t\t"to keep the recorded level.");
\t\tdevc->level_warned = 1;
\t}
\tsrc = devc->src_want;
\tif (src < 0 || src > 3)
\t\tsrc = 0;
\tvdiv = vdiv_volts(devc->want[src].vdiv_idx);
\tprobe = (double)devc->want[src].probe;
\tpx = 0;
\tif (vdiv > 0 && probe > 0)
\t\tpx = devc->level_want / (vdiv * probe) * (double)VTO_PX_PER_DIV;
\tif (px >= 0)
\t\tipx = (int)(px + 0.5);
\telse
\t\tipx = (int)(px - 0.5);
\tneg = ipx < 0;
\tmag = neg ? -ipx : ipx;
\tif (mag > 0x7fff)
\t\tmag = 0x7fff;
\thalf = (uint16_t)((neg ? 0x8000 : 0) | mag);
\tmemcpy(words, devc->r55, sizeof(words));
\twords[src] = (words[src] & 0xffff0000u) | half;
\tif (send_fpga(sdi, 55, words, 5) != SR_OK)
\t\treturn SR_ERR_IO;
\tmemcpy(devc->r55, words, sizeof(words));
\treturn SR_OK;
}'''

new_prog_level = '''static int prog_level(const struct sr_dev_inst *sdi)
{
\tstruct dev_context *devc;
\tdouble vdiv, probe;
\tint src;
\tuint32_t words[5];
\tuint16_t code;

\tdevc = sdi->priv;
\tif (!devc->level_set && devc->slope_want == devc->slope_prog &&
\t\t\tdevc->mode_want == devc->mode_prog)
\t\treturn SR_OK;
\tif (devc->level_prog_set && devc->level_want == devc->level_prog &&
\t\t\tdevc->src_want == devc->src_prog &&
\t\t\tdevc->want[devc->src_want].vdiv_idx == devc->prog[devc->src_want].vdiv_idx &&
\t\t\tdevc->want[devc->src_want].probe == devc->prog[devc->src_want].probe)
\t\treturn SR_OK;
\tsrc = devc->src_want;
\tif (src < 0 || src > 3)
\t\tsrc = 0;
\tvdiv = vdiv_volts(devc->want[src].vdiv_idx);
\tprobe = (double)devc->want[src].probe;
\tcode = vto_r55_level_code(devc->level_set ? devc->level_want : 0.0, vdiv, probe);
\tmemcpy(words, devc->r55, sizeof(words));
\twords[src] = (words[src] & 0xffff0000u) | code;
\twords[3] = 0x80e580e5u;
\tsr_info("Trigger level %.3f V (vdiv %.1f V, probe %lux) -> R55[%d]=0x%04x, hyst=0x%08x.",
\t\tdevc->level_want, vdiv, (unsigned long)devc->want[src].probe,
\t\tsrc, code, words[3]);
\tif (send_fpga(sdi, 55, words, 5) != SR_OK)
\t\treturn SR_ERR_IO;
\tmemcpy(devc->r55, words, sizeof(words));
\treturn SR_OK;
}'''

assert old_prog_level in pc, "prog_level block not found"
pc = pc.replace(old_prog_level, new_prog_level)

# Add settle_drop initialization and frame drop check
pc = pc.replace(
'''\tdevc->frames_got = 0;''',
'''\tdevc->frames_got = 0;
\tdevc->settle_drop = 3;'''
)

pc = pc.replace(
'''\tif (!info.wave_valid || info.wave_len == 0) {
\t\tsr_warn("Frame has no samples (flags 0x%04x, wave_len %u).",
\t\t\tinfo.flags, info.wave_len);
\t\treturn SR_OK;
\t}''',
'''\tif (!info.wave_valid || info.wave_len == 0) {
\t\tsr_warn("Frame has no samples (flags 0x%04x, wave_len %u).",
\t\t\tinfo.flags, info.wave_len);
\t\treturn SR_OK;
\t}
\tif (devc->settle_drop > 0) {
\t\tdevc->settle_drop--;
\t\tsr_info("Dropping a frame taken while settings settle.");
\t\treturn SR_OK;
\t}'''
)

with open(os.path.join(base, "protocol.c"), "w") as f:
    f.write(pc)

print("Patch applied successfully!")
