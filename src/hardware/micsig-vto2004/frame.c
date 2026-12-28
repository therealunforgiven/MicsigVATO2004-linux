/*
 * This file is part of the libsigrok project.
 *
 * Copyright (C) 2026 therealunforgiven <kenny@carcomputerelectric.online>
 *
 * This program is free software: you can redistribute it and/or modify
 * it under the terms of the GNU General Public License as published by
 * the Free Software Foundation, either version 3 of the License, or
 * (at your option) any later version.
 *
 * This program is distributed in the hope that it will be useful,
 * but WITHOUT ANY WARRANTY; without even the implied warranty of
 * MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
 * GNU General Public License for more details.
 *
 * You should have received a copy of the GNU General Public License
 * along with this program.  If not, see <http://www.gnu.org/licenses/>.
 */

#ifndef VTO_FRAME_STANDALONE
#include <config.h>
#include <libsigrok/libsigrok.h>
#endif

#include <string.h>
#include "frame.h"

static uint16_t rd_le16(const uint8_t *p)
{
	return (uint16_t)p[0] | ((uint16_t)p[1] << 8);
}

static uint32_t rd_le32_pair(const uint8_t *p)
{
	return (uint32_t)rd_le16(p) | ((uint32_t)rd_le16(p + 2) << 16);
}

/*
 * Channel-count field. decode_frame.py, confirmed against flags 0x08c7
 * (4 channels): bit 9 is the low bit of the field and bit 11 is the high
 * bit. 0 -> 2 channels, 2 -> 4 channels, anything else -> 1 channel.
 */
static int channel_count(uint16_t flags)
{
	unsigned chsel;

	chsel = ((flags >> 9) & 1u) | ((flags >> 10) & 2u);
	if (chsel == 0)
		return 2;
	if (chsel == 2)
		return 4;
	return 1;
}

SR_PRIV int vto_frame_parse(const uint8_t *buf, size_t len,
		struct vto_frame_info *info)
{
	uint16_t w[32];
	unsigned i;

	if (!buf || !info || len < VTO_FRAME_BYTES)
		return -1;
	if (VTO_WAVE_OFFSET + 4u * VTO_SLOT_BYTES != VTO_FRAME_BYTES)
		return -1;

	for (i = 0; i < 32; i++)
		w[i] = rd_le16(buf + i * 2);

	info->sync = w[0];
	info->flags = w[1];
	info->bitmap_valid = (w[1] & 0x0001) != 0;
	info->wave_valid = (w[1] & 0x0002) != 0;
	info->serial_valid = (w[1] & 0x0004) != 0;
	info->trigger_flag = (w[1] & 0x0040) != 0;
	info->n_ch = channel_count(w[1]);
	info->wave_len = rd_le32_pair(buf + 4);
	info->frame_counter = w[16];
	for (i = 0; i < VTO_CHANNELS; i++) {
		info->adc_min_byte[i] = (uint8_t)(w[6 + i] & 0xff);
		info->adc_max_byte[i] = (uint8_t)(w[6 + i] >> 8);
		info->adc_min[i] = (int)info->adc_min_byte[i] - 128;
		info->adc_max[i] = (int)info->adc_max_byte[i] - 128;
	}

	if (info->wave_len > VTO_MAX_SAMPLES)
		return -1;
	return 0;
}

SR_PRIV int vto_wave_slot(const int enabled[VTO_CHANNELS], int n_ch, int ch)
{
	int enabled_count, slot, i;

	/*
	 * protocol.md: slot k is the k-th sampled channel. A 4-channel frame
	 * keeps CH1..CH4 in slots 0..3 even when some channels are off. When
	 * the header channel count equals the enabled count and that count is
	 * below 4, the enabled channels are packed into the first slots.
	 * CH3 alone must not be read from slot 2 of a 1-channel frame.
	 */
	if (!enabled || ch < 0 || ch >= VTO_CHANNELS || !enabled[ch])
		return -1;
	enabled_count = 0;
	slot = 0;
	for (i = 0; i < VTO_CHANNELS; i++) {
		if (!enabled[i])
			continue;
		if (i < ch)
			slot++;
		enabled_count++;
	}
	if (n_ch == enabled_count && enabled_count < VTO_CHANNELS)
		return slot;
	if (ch >= n_ch)
		return -1;
	return ch;
}

SR_PRIV int vto_frame_read_sample(const uint8_t *buf, size_t len, int slot,
		uint32_t index, uint32_t wave_len, int16_t *out)
{
	size_t off;

	if (!buf || !out || slot < 0 || slot >= VTO_CHANNELS)
		return -1;
	if (wave_len > VTO_MAX_SAMPLES || index >= wave_len)
		return -1;
	off = (size_t)VTO_WAVE_OFFSET + (size_t)slot * VTO_SLOT_BYTES +
		(size_t)index * 2u;
	if (off + 2u > len)
		return -1;
	*out = (int16_t)rd_le16(buf + off);
	return 0;
}

SR_PRIV int16_t vto_frame_sample(const uint8_t *buf, int slot, uint32_t index)
{
	int16_t sample;

	if (vto_frame_read_sample(buf, VTO_FRAME_BYTES, slot, index,
			VTO_MAX_SAMPLES, &sample) != 0)
		return 0;
	return sample;
}

SR_PRIV double vto_sample_to_volts(int16_t sample, double volts_per_div,
		double probe)
{
	return (double)sample * volts_per_div * probe / (double)VTO_PX_PER_DIV;
}

/*
 * FX2 0x0105 (older ADC) front end, from the vendor gain table.
 * relay 0x40 is the low group (5–200 mV); 0x80 is the high group
 * (500 mV–10 V). The idle shift byte ORs both relay bits (0xC0).
 * 1 V / 2 V / 5 V match the hardware capture.
 */
static const struct vto_vdiv_info vto_vdivs[VTO_VDIV_COUNT] = {
	{ 5, 1000, 0x00, 5, 0x40 },
	{ 10, 1000, 0x00, 3, 0x40 },
	{ 20, 1000, 0x00, 1, 0x40 },
	{ 50, 1000, 0x08, 1, 0x40 },
	{ 100, 1000, 0x0c, 3, 0x40 },
	{ 200, 1000, 0x0c, 1, 0x40 },
	{ 500, 1000, 0x00, 3, 0x80 },
	{ 1, 1, 0x00, 1, 0x80 },
	{ 2, 1, 0x04, 1, 0x80 },
	{ 5, 1, 0x0c, 3, 0x80 },
	/*
	 * 10 V keeps the 5 V gain bits (idle 0xEC) and the 200 mV ADC nibble.
	 * Inside each relay group the app repeats the same five steps:
	 * 0xE0/3, 0xE0/1, gain/1, 0xEC/3, 0xEC/1. 10 V is the last of those.
	 * An earlier 10 V trial wrote nibble 1 with no R240 0x220c/0x220a
	 * bracket and the FPGA stopped returning frames. The Dec 2026
	 * capture sends nibble 1 at 20 mV, 200 mV and 1 V inside that bracket.
	 */
	{ 10, 1, 0x0c, 1, 0x80 },
};

/*
 * 4-channel timebases. R7 = 2.5e9 * (time/div) / depth, and the record
 * spans 10 divisions. 200 µs–20 ms are the steps checked on hardware at
 * 500k depth. Faster steps keep R7 = 1 by shortening depth. 50 µs and
 * 100 µs have no R7 = 1 depth in the supported list; the deepest depth
 * that still yields an integer R7 is used.
 */
static const struct vto_tb_step vto_timebases[] = {
	{ 1, 1000000, 1, 2500 },
	{ 2, 1000000, 1, 5000 },
	{ 10, 1000000, 1, 25000 },
	{ 20, 1000000, 1, 50000 },
	{ 50, 1000000, 5, 25000 },
	{ 100, 1000000, 5, 50000 },
	{ 200, 1000000, 1, 500000 },
	{ 1, 1000, 5, 500000 },
	{ 2, 1000, 10, 500000 },
	{ 5, 1000, 25, 500000 },
	{ 10, 1000, 50, 500000 },
	{ 20, 1000, 100, 500000 },
	{ 50, 1000, 250, 500000 },
	{ 100, 1000, 500, 500000 },
};

SR_PRIV unsigned vto_vdiv_count(void)
{
	return VTO_VDIV_COUNT;
}

SR_PRIV const struct vto_vdiv_info *vto_vdiv_get(unsigned idx)
{
	if (idx >= VTO_VDIV_COUNT)
		return NULL;
	return &vto_vdivs[idx];
}

SR_PRIV double vto_vdiv_volts(int vdiv_idx)
{
	const struct vto_vdiv_info *d;

	d = vto_vdiv_get((unsigned)vdiv_idx);
	if (!d || !d->den)
		return 1.0;
	return (double)d->num / (double)d->den;
}

SR_PRIV double vto_vdiv_scale(int vdiv_idx)
{
	/*
	 * The 26 Dec 2026 10 V/div sweep of a 5.0 V square landed near
	 * 29 counts, about 55 counts/div, once this trim was removed.
	 * The old 4/11 and 1/3 factors shrank that unclipped reading.
	 * 5 V/div still needs its own R241 words; a software trim does
	 * not replace them. vdiv_idx is unused while every range is 1.
	 */
	(void)vdiv_idx;
	return 1.0;
}

SR_PRIV int vto_adc_zero_estimate(int adc_min, int adc_max, int raw_min,
		int raw_max, double *zero)
{
	double slope;

	if (!zero || adc_max <= adc_min || raw_max <= raw_min)
		return 0;
	if (raw_min > 0 || raw_max < 0)
		return 0;
	slope = (double)(raw_max - raw_min) / (double)(adc_max - adc_min);
	if (slope < 0.2 || slope > 8.0)
		return 0;
	*zero = (double)adc_min + (0.0 - (double)raw_min) / slope;
	return 1;
}

SR_PRIV int vto_vdiv_find(uint64_t num, uint64_t den)
{
	unsigned i;

	if (!den)
		return -1;
	for (i = 0; i < VTO_VDIV_COUNT; i++) {
		if (vto_vdivs[i].den &&
				num * vto_vdivs[i].den == den * vto_vdivs[i].num)
			return (int)i;
	}
	return -1;
}

SR_PRIV int vto_vdiv_relay_group(int vdiv_idx)
{
	const struct vto_vdiv_info *d;

	d = vto_vdiv_get((unsigned)vdiv_idx);
	if (!d)
		return 1;
	return d->relay == 0x40 ? 0 : 1;
}

SR_PRIV int vto_vdiv_relay_cross(int from_idx, int to_idx)
{
	if (from_idx == to_idx)
		return 0;
	return vto_vdiv_relay_group(from_idx) != vto_vdiv_relay_group(to_idx);
}

SR_PRIV uint8_t vto_relay_pulse_byte(int vdiv_idx)
{
	const struct vto_vdiv_info *d;

	d = vto_vdiv_get((unsigned)vdiv_idx);
	if (!d)
		return 0x80;
	return d->relay;
}

SR_PRIV unsigned vto_timebase_count(void)
{
	return (unsigned)(sizeof(vto_timebases) / sizeof(vto_timebases[0]));
}

SR_PRIV const struct vto_tb_step *vto_timebase_get(unsigned idx)
{
	if (idx >= vto_timebase_count())
		return NULL;
	return &vto_timebases[idx];
}

SR_PRIV int vto_timebase_find(uint64_t num, uint64_t den)
{
	unsigned i;

	for (i = 0; i < vto_timebase_count(); i++) {
		if (vto_timebases[i].num == num && vto_timebases[i].den == den)
			return (int)i;
	}
	return -1;
}

SR_PRIV uint8_t vto_shift_byte(int vdiv_idx, int coupling, int enabled)
{
	const struct vto_vdiv_info *d;
	uint8_t b;

	/* Both relay bits set. A group change pulses before this byte. */
	b = 0xc0;
	d = vto_vdiv_get((unsigned)vdiv_idx);
	if (d)
		b |= d->gain_bits;
	if (coupling == VTO_COUP_DC)
		b |= 0x20;
	if (!enabled)
		b |= 0x02;
	return b;
}

SR_PRIV uint16_t vto_adc_2a(const int vdiv_idx[4])
{
	uint16_t v;
	int ch;

	/*
	 * One nibble per channel, CH1 in the low nibble. The wire byte is
	 * 0x3<nibble> when the other channel in that byte stays at 3, so
	 * CH1 nibble 1 with the others at 3 is 0x3331.
	 */
	v = 0;
	for (ch = 0; ch < VTO_CHANNELS; ch++) {
		const struct vto_vdiv_info *d;
		unsigned nib = 1;

		d = vto_vdiv_get((unsigned)vdiv_idx[ch]);
		if (d)
			nib = d->adc_nibble;
		v |= (uint16_t)(nib << (4 * ch));
	}
	return v;
}

SR_PRIV uint16_t vto_ch1_offset_hi(int vdiv_idx)
{
	/* R164 word 1, high half, from the 5 V -> 2 V -> 1 V capture. */
	if (vdiv_idx == VTO_VDIV_1)
		return 0x7b34;
	if (vdiv_idx == VTO_VDIV_2)
		return 0x769a;
	if (vdiv_idx == VTO_VDIV_5)
		return 0x68a1;
	return 0;
}

SR_PRIV uint32_t vto_ch1_r12_word0(int vdiv_idx)
{
	/* Init-replay words only. The live path does not write register 12. */
	if (vdiv_idx == VTO_VDIV_1)
		return 0x091791ccu;
	if (vdiv_idx == VTO_VDIV_2)
		return 0x090b913bu;
	if (vdiv_idx == VTO_VDIV_5)
		return 0x09079125u;
	return 0;
}

SR_PRIV uint32_t vto_ch1_r12_centered(int vdiv_idx)
{
	uint32_t word;

	/*
	 * a4fba34: R12 bits 15:8 are an unsigned position. 0x91 left byte 0
	 * at count -541. 0x13 left byte 0 at count -827. Increasing the byte
	 * raises the counts by about 2.27 per code. 0x91 as signed -111 is
	 * not the field: 0x13 is +19 and still moved the trace down.
	 * Position 0xff raises the old center from -252.5 to about -3, so
	 * ADC byte 128 lands near count 0. The gain half and the low byte
	 * stay at the captured word. 5 V and 1 V kept the same byte-0 count
	 * when only bits 15:8 matched, so bits 23:16 are not this offset.
	 */
	word = vto_ch1_r12_word0(vdiv_idx);
	if (!word)
		word = 0x091791ccu;
	return (word & ~0x0000ff00u) | (0xffu << 8);
}

SR_PRIV int vto_r164_per_adc(int vdiv_idx)
{
	/*
	 * Live slopes, DAC codes per header-ADC code.
	 * 5 V: 0x68a1 -> 0x889e moved 0 V from byte 230 to byte 73, 52.2.
	 * 10 V: 0x51e2 -> 0x7244 moved 0 V from byte 234 to byte 155, 104.9.
	 * 9f76971 2 V: 0x769a -> 0x8463 moved 0 V from byte 238 to byte 45,
	 * 18.3 codes per ADC code. Slope 32 overshot. 1 V railed at byte 0
	 * with slope 30, so its slope is half the 2 V slope.
	 */
	if (vdiv_idx == VTO_VDIV_1)
		return 9;
	if (vdiv_idx == VTO_VDIV_2)
		return 18;
	if (vdiv_idx == VTO_VDIV_5)
		return 52;
	if (vdiv_idx == VTO_VDIV_10)
		return 105;
	if (vdiv_idx < VTO_VDIV_1)
		return 30;
	return 52;
}

SR_PRIV uint16_t vto_r164_for_midscale(uint16_t code, double zero_header,
		int vdiv_idx)
{
	long next;
	int per_adc;

	/* Increasing R164 lowers the header ADC. Target header zero is 0. */
	per_adc = vto_r164_per_adc(vdiv_idx);
	next = (long)code + (long)(zero_header * (double)per_adc +
			(zero_header >= 0.0 ? 0.5 : -0.5));
	if (next < 0x4000)
		next = 0x4000;
	if (next > 0xc000)
		next = 0xc000;
	return (uint16_t)next;
}

SR_PRIV uint32_t vto_ch1_r12_word(int vdiv_idx, float gain, int have_gain)
{
	(void)vdiv_idx;
	(void)gain;
	(void)have_gain;
	return 0;
}

SR_PRIV int vto_r164_in_range(uint16_t code)
{
	/*
	 * Centre-screen codes from the earlier capture are 0x68a1..0x7b34.
	 * The Dec 2026 capture, at vertical position 165, spans 0x61b6
	 * (200 mV) through 0x7e42 (500 mV). Both sit in this band.
	 */
	return code >= 0x4000 && code <= 0xc000;
}

SR_PRIV void vto_r164_pack(uint16_t ch1, uint32_t out[2])
{
	/*
	 * Word 0 is CH4 (0x8448) and CH3 (0x8e71). Word 1 is CH1 in the
	 * high half. The low half is the CH2 code the 1 V init replay
	 * leaves behind (0x8187), not the 0x7ab1 lane from the later
	 * capture (that session's CH2 was in the low relay group).
	 */
	out[0] = 0x84488e71u;
	out[1] = 0x00008187u | ((uint32_t)ch1 << 16);
}

SR_PRIV int vto_r241_ch1(int vdiv_idx, uint32_t w[3])
{
	/*
	 * Register 241, three words, from the Dec 2026 CH1 steps. The first
	 * word is 0x10 on the low relay group and 0x12 on the high group.
	 * 5 mV, 5 V and 10 V were not in that capture.
	 */
	static const struct {
		int vdiv;
		uint32_t w0, w1, w2;
	} table[] = {
		{ VTO_VDIV_10MV, 0x00000010u, 0x0000016du, 0xfffefde3u },
		{ VTO_VDIV_20MV, 0x00000010u, 0x000000b6u, 0xffff8cf2u },
		{ VTO_VDIV_50MV, 0x00000010u, 0x00000049u, 0xffffe261u },
		{ VTO_VDIV_100MV, 0x00000010u, 0x00000024u, 0xffffff31u },
		{ VTO_VDIV_200MV, 0x00000010u, 0x00000012u, 0x00000d58u },
		{ VTO_VDIV_500MV, 0x00000012u, 0x00000007u, 0x000015f0u },
		{ VTO_VDIV_1, 0x00000012u, 0x00000004u, 0x00001878u },
		{ VTO_VDIV_2, 0x00000012u, 0x00000002u, 0x000019fcu },
	};
	unsigned i;

	if (!w)
		return 0;
	for (i = 0; i < sizeof(table) / sizeof(table[0]); i++) {
		if (table[i].vdiv != vdiv_idx)
			continue;
		w[0] = table[i].w0;
		w[1] = table[i].w1;
		w[2] = table[i].w2;
		return 1;
	}
	return 0;
}

SR_PRIV int vto_r241_words(int ch, int vdiv_idx, uint32_t w[3])
{
	uint32_t base[3];
	int src;

	/*
	 * Init writes one R241 triple per channel: CH1 0x10, CH2 0x20,
	 * CH3 0x40, CH4 0x80, all with the 100 mV coefficients. The live
	 * CH1 capture sets bit 0x02 on the high relay group (0x12).
	 * 5 mV, 5 V and 10 V were not captured. Those ranges reuse the
	 * nearest captured step in the same group so CH2-CH4 do not keep
	 * the 100 mV gain after the analog front end has moved.
	 */
	if (!w || ch < 0 || ch >= VTO_CHANNELS)
		return 0;
	src = vdiv_idx;
	if (!vto_r241_ch1(src, base)) {
		if (vdiv_idx == VTO_VDIV_5MV)
			src = VTO_VDIV_10MV;
		else if (vdiv_idx == VTO_VDIV_5 || vdiv_idx == VTO_VDIV_10)
			src = VTO_VDIV_2;
		else
			return 0;
		if (!vto_r241_ch1(src, base))
			return 0;
	}
	w[0] = (base[0] & 0x0fu) | (0x10u << ch);
	w[1] = base[1];
	w[2] = base[2];
	return 1;
}

static int step_begin(struct vto_io_step *steps, unsigned cap, unsigned *n)
{
	if (*n >= cap)
		return 0;
	memset(&steps[*n], 0, sizeof(steps[*n]));
	return 1;
}

static int step_fpga(struct vto_io_step *steps, unsigned cap, unsigned *n,
		uint16_t reg, unsigned nwords, const uint32_t *w)
{
	unsigned i;

	if (!step_begin(steps, cap, n))
		return 0;
	steps[*n].kind = VTO_STEP_FPGA;
	steps[*n].reg = reg;
	steps[*n].nwords = (uint8_t)nwords;
	for (i = 0; i < nwords && i < 3; i++)
		steps[*n].w[i] = w[i];
	(*n)++;
	return 1;
}

static int step_bytes(struct vto_io_step *steps, unsigned cap, unsigned *n,
		uint32_t cmd, const uint8_t raw[4])
{
	if (!step_begin(steps, cap, n))
		return 0;
	steps[*n].kind = VTO_STEP_BYTES;
	steps[*n].aux = cmd;
	steps[*n].nwords = 4;
	memcpy(steps[*n].raw, raw, 4);
	(*n)++;
	return 1;
}

static int step_wait(struct vto_io_step *steps, unsigned cap, unsigned *n,
		uint32_t usec)
{
	if (!step_begin(steps, cap, n))
		return 0;
	steps[*n].kind = VTO_STEP_WAIT;
	steps[*n].aux = usec;
	(*n)++;
	return 1;
}

SR_PRIV unsigned vto_frontend_steps(const int from_idx[4], const int to_idx[4],
		const uint8_t shift_from[4], const uint8_t shift_to[4],
		uint16_t ch1_dac, int have_ch1_dac, unsigned r240_counter,
		int force_relay, struct vto_io_step *steps, unsigned cap)
{
	unsigned n, ch, seq;
	int cross, shift_diff, vdiv_diff, ch1_diff;
	uint16_t adc_from, adc_to;
	uint8_t pulse[4], adc_raw[4];
	uint32_t word, r241[3];

	if (!from_idx || !to_idx || !shift_from || !shift_to || !steps || !cap)
		return 0;

	adc_from = vto_adc_2a(from_idx);
	adc_to = vto_adc_2a(to_idx);
	cross = force_relay ? 1 : 0;
	shift_diff = 0;
	vdiv_diff = 0;
	for (ch = 0; ch < VTO_CHANNELS; ch++) {
		if (from_idx[ch] != to_idx[ch])
			vdiv_diff = 1;
		if (shift_from[ch] != shift_to[ch])
			shift_diff = 1;
		if (vto_vdiv_relay_cross(from_idx[ch], to_idx[ch]))
			cross = 1;
		pulse[ch] = vto_relay_pulse_byte(to_idx[ch]);
	}
	ch1_diff = from_idx[0] != to_idx[0];
	if (!force_relay && !vdiv_diff && !shift_diff && adc_from == adc_to && !cross)
		return 0;

	n = 0;
	seq = r240_counter;
	if (ch1_diff && have_ch1_dac && vto_r164_in_range(ch1_dac)) {
		uint32_t r164[2];

		vto_r164_pack(ch1_dac, r164);
		if (!step_fpga(steps, cap, &n, 164, 2, r164))
			return 0;
	}
	word = vto_r240_pack(seq++, 0x22, 0x0c);
	if (!step_fpga(steps, cap, &n, 240, 1, &word))
		return 0;
	if (cross) {
		if (!step_bytes(steps, cap, &n, VTO_CMD_SHIFT, pulse))
			return 0;
		if (!step_wait(steps, cap, &n, 3000))
			return 0;
	}
	if (!step_bytes(steps, cap, &n, VTO_CMD_SHIFT, shift_to))
		return 0;
	if (force_relay || adc_from != adc_to) {
		adc_raw[0] = 0x2a;
		adc_raw[1] = (uint8_t)(adc_to >> 8);
		adc_raw[2] = (uint8_t)adc_to;
		adc_raw[3] = 0;
		if (!step_bytes(steps, cap, &n, VTO_CMD_ADC, adc_raw))
			return 0;
	}
	word = vto_r240_pack(seq++, 0x22, 0x0a);
	if (!step_fpga(steps, cap, &n, 240, 1, &word))
		return 0;
	word = vto_r240_pack(seq++, 0x22, 0x0c);
	if (!step_fpga(steps, cap, &n, 240, 1, &word))
		return 0;
	if (vdiv_diff) {
		if (!step_wait(steps, cap, &n, 20000))
			return 0;
		for (ch = 0; ch < VTO_CHANNELS; ch++) {
			if (from_idx[ch] == to_idx[ch])
				continue;
			if (!vto_r241_words((int)ch, to_idx[ch], r241))
				continue;
			if (!step_fpga(steps, cap, &n, 241, 3, r241))
				return 0;
		}
		word = vto_r240_pack(seq++, 0x33, 0);
		if (!step_fpga(steps, cap, &n, 240, 1, &word))
			return 0;
	}
	return n;
}

SR_PRIV unsigned vto_r164_latch_steps(uint16_t ch1_dac, const uint8_t shift[4],
		unsigned r240_counter, struct vto_io_step *steps, unsigned cap)
{
	unsigned n, seq;
	uint32_t r164[2];
	uint32_t r22[2];
	uint32_t word;

	if (!shift || !steps || !cap || !vto_r164_in_range(ch1_dac))
		return 0;

	n = 0;
	seq = r240_counter;
	vto_r164_pack(ch1_dac, r164);
	if (!step_fpga(steps, cap, &n, 164, 2, r164))
		return 0;
	word = vto_r240_pack(seq++, 0x22, 0x0c);
	if (!step_fpga(steps, cap, &n, 240, 1, &word))
		return 0;
	if (!step_bytes(steps, cap, &n, VTO_CMD_SHIFT, shift))
		return 0;
	word = vto_r240_pack(seq++, 0x22, 0x0a);
	if (!step_fpga(steps, cap, &n, 240, 1, &word))
		return 0;
	word = vto_r240_pack(seq++, 0x22, 0x0c);
	if (!step_fpga(steps, cap, &n, 240, 1, &word))
		return 0;
	if (!step_wait(steps, cap, &n, 20000))
		return 0;
	r22[0] = 0;
	r22[1] = 0;
	if (!step_fpga(steps, cap, &n, 22, 2, r22))
		return 0;
	word = vto_r240_pack(seq++, 0x55, 0);
	if (!step_fpga(steps, cap, &n, 240, 1, &word))
		return 0;
	return n;
}

SR_PRIV unsigned vto_depth_commit_steps(uint32_t depth, uint32_t r7,
		struct vto_reg_step *steps, unsigned cap)
{
	uint32_t div, r11;

	if (!steps || cap < 6 || !depth)
		return 0;
	div = r7 ? r7 : 1u;
	r11 = vto_r11_for_depth(depth);
	steps[0].reg = 3;
	steps[0].nwords = 1;
	steps[0].w[0] = depth;
	steps[0].w[1] = 0;
	steps[0].w[2] = 0;
	steps[1].reg = 10;
	steps[1].nwords = 1;
	steps[1].w[0] = 0;
	steps[1].w[1] = 0;
	steps[1].w[2] = 0;
	steps[2].reg = 4;
	steps[2].nwords = 3;
	steps[2].w[0] = depth / 2u;
	steps[2].w[1] = depth / 2u;
	steps[2].w[2] = 0;
	steps[3].reg = 16;
	steps[3].nwords = 3;
	steps[3].w[0] = 0;
	steps[3].w[1] = 0;
	steps[3].w[2] = 0;
	steps[4].reg = 11;
	steps[4].nwords = 1;
	steps[4].w[0] = r11;
	steps[4].w[1] = 0;
	steps[4].w[2] = 0;
	/* R7 last. The init replay writes it after R3/R10/R4, and a new
	 * depth is ignored while R7 keeps the value it had at 500k. */
	steps[5].reg = 7;
	steps[5].nwords = 2;
	steps[5].w[0] = div;
	steps[5].w[1] = div;
	steps[5].w[2] = 0;
	return 6;
}

SR_PRIV uint32_t vto_r11_for_depth(uint32_t depth)
{
	/*
	 * Section 14: depth changes write R11 = depth/20.
	 * The 500k capture instead has R11 = 50000 = depth/10. Keep the
	 * recorded value there.
	 */
	if (depth == VTO_DEPTH_CONFIRMED)
		return VTO_R11_CONFIRMED;
	return depth / 20u;
}

SR_PRIV uint64_t vto_delivered_hz(uint64_t acq_hz, uint32_t depth,
		uint32_t wave_len)
{
	uint32_t expect;

	if (!acq_hz || !depth || !wave_len)
		return 0;
	/*
	 * A committed depth decimates to depth/5 samples, so the sample
	 * rate is the acquisition clock / 5. The soak unit kept wave_len
	 * at 100000 on the short depths. acq * 100000 / depth then
	 * reported 500 MHz and above, and capping that at the clock
	 * reported 50 MHz at 100 us/div. Soak 3 drew a 1 kHz square as
	 * 5 kHz on that label: the 100000 samples were still spaced at
	 * clock/5. Extra samples lengthen the record. They do not raise
	 * the rate above the decimated clock.
	 */
	expect = depth / 5u;
	if (!expect || wave_len > expect)
		return acq_hz / 5u;
	return acq_hz * (uint64_t)wave_len / (uint64_t)depth;
}

SR_PRIV int vto_keep_wave_len(uint32_t wave_len, uint32_t depth,
		uint32_t prev_len, int learned_100k, int *stale_drops,
		int *learned_out)
{
	uint32_t expect;

	if (learned_out)
		*learned_out = learned_100k;
	if (!wave_len || !depth)
		return 1;
	expect = depth / 5u;
	if (!expect || wave_len == expect || wave_len == 1000u) {
		if (stale_drops)
			*stale_drops = 0;
		return 1;
	}
	if (wave_len == 100000u) {
		if (expect == 100000u || learned_100k) {
			if (learned_out && expect != 100000u)
				*learned_out = 1;
			return 1;
		}
		/* One or two leftovers from the previous 500k depth. A third
		 * 100000 frame means this unit delivers that length here. */
		if (prev_len == 100000u && stale_drops && *stale_drops < 2) {
			(*stale_drops)++;
			return 0;
		}
		if (learned_out)
			*learned_out = 1;
		if (stale_drops)
			*stale_drops = 0;
		return 1;
	}
	/* An unfamiliar length is kept. Dropping it could silence a depth
	 * whose delivered count is not depth/5. */
	return 1;
}

SR_PRIV uint32_t vto_r240_pack(unsigned counter, unsigned command,
		unsigned param)
{
	return 0x80000000u
		| ((counter & 0x7fffu) << 16)
		| ((command & 0xffu) << 8)
		| (param & 0xffu);
}

SR_PRIV int vto_ep6_on_frame(size_t nbytes)
{
	return (nbytes % VTO_FRAME_BYTES) == 0;
}

SR_PRIV int vto_ep6_piece_len(int piece)
{
	if (piece < 0 || piece >= VTO_EP6_PIECES)
		return 0;
	if (piece < 30)
		return 65536;
	return 46080;
}

SR_PRIV int vto_next_arm_param(int mode)
{
	/*
	 * Stop takes the FPGA out of the replay's free-running Run.
	 * The following Run arms one frame. Section 21. Single already
	 * re-sent param 2; Auto and Normal re-send param 1.
	 */
	if (mode == VTO_MODE_AUTO || mode == VTO_MODE_NORM)
		return 1;
	if (mode == VTO_MODE_SINGLE)
		return 2;
	return -1;
}

/*
 * Pre-Run writes (acquisition_running == 0) are flushed while the scope
 * is stopped, before Run. The front-end sequence already waits 3 ms on a
 * relay-group crossing and 20 ms after a V/div change, so Frame #1 is
 * taken after those writes. A pre-Run write does not need a drop.
 * A front-end or record-length change applied while Run is already
 * active can still sit in a frame that was in flight.
 */
SR_PRIV int vto_settle_drop_count(int frontend_changed,
		int acquisition_running)
{
	if (!frontend_changed || !acquisition_running)
		return 0;
	/* Soak 3 kept a first frame whose raw counts still belonged to the
	 * previous range. Three drops were not enough on that transition. */
	return 5;
}

SR_PRIV int vto_drop_level_step(int settings_settling, int level_changed)
{
	return settings_settling && level_changed;
}

SR_PRIV int vto_samples_have_level_step(const int16_t *samples, uint32_t n)
{
	int64_t high_first = 0;
	int64_t high_second = 0;
	unsigned high_first_n = 0;
	unsigned high_second_n = 0;
	uint32_t i;
	int first_high, second_high, delta;

	if (!samples || n < 64)
		return 0;
	for (i = 0; i < n; i += 8) {
		int16_t s = samples[i];

		if (s <= 20)
			continue;
		if (i < n / 2) {
			high_first += s;
			high_first_n++;
		} else {
			high_second += s;
			high_second_n++;
		}
	}
	if (high_first_n < 8 || high_second_n < 8)
		return 0;
	first_high = (int)(high_first / (int64_t)high_first_n);
	second_high = (int)(high_second / (int64_t)high_second_n);
	delta = first_high - second_high;
	if (delta < 0)
		delta = -delta;
	return delta > 25;
}

SR_PRIV void vto_trigger_regs(uint32_t out[4], int source, int slope_mode,
		int normal)
{
	uint32_t w1;

	/*
	 * 11 Dec 2026 Bursts 8 and 9, CH1 Auto rising:
	 * 0000f000 00000000 00000000 00000000. Word 0 stays 0x0000f000.
	 * A falling edge written into word 0 bits 0-3 still triggered on
	 * the rising edge. The edge is word 1 bits 20-21.
	 */
	w1 = ((uint32_t)source & 7u) << 12;
	w1 |= ((uint32_t)slope_mode & 0x3u) << 20;
	if (normal)
		w1 |= 1u << 15;
	out[0] = 0x0000f000u;
	out[1] = w1;
	out[2] = 0;
	out[3] = 0;
}

SR_PRIV uint32_t vto_r0_with_gnd(uint32_t base, const int coupling[4])
{
	uint32_t v;
	int ch;

	v = base;
	for (ch = 0; ch < VTO_CHANNELS; ch++) {
		uint32_t bit = 1u << (21 + ch);

		if (coupling[ch] == VTO_COUP_GND)
			v |= bit;
		else
			v &= ~bit;
	}
	return v;
}

SR_PRIV uint16_t vto_r55_level_code(double volts, double vdiv, double probe)
{
	double counts, code;
	long ic;

	/*
	 * volts are probe-tip volts, the same unit as vto_sample_to_volts().
	 * ch_defaults() sets probe to 1, so triggerlevel 1.5 at 1 V/div is
	 * 1.5 V at the BNC. A 1.5 V tip threshold with a 10x probe is
	 * triggerlevel 15, or probe 10 and triggerlevel 1.5.
	 *
	 * 0 pixels = 0x5b4b (23371), then 128/3 codes per pixel (one
	 * division is 2346.667 codes). The 11 Dec capture's upper threshold
	 * at 1 V/div was 0x4002 (16386), 2.977 divisions below this zero.
	 * That word is the idle R55 image, not a new intercept: the earlier
	 * V/div capture stayed near 0x52xx, about one division below 0x5b4b.
	 */
	if (vdiv <= 0.0 || probe <= 0.0)
		return 0x5b4bu;
	counts = (volts / (vdiv * probe)) * (double)VTO_PX_PER_DIV;
	code = 23371.0 + counts * (128.0 / 3.0);
	if (code < 0.0)
		code = 0.0;
	if (code > 65535.0)
		code = 65535.0;
	ic = (long)(code + 0.5);
	return (uint16_t)ic;
}

SR_PRIV uint32_t vto_r55_level_word(uint16_t code)
{
	uint32_t hi, lo;

	/*
	 * Low half is the upper threshold. High half is 0x200 counts below
	 * it (11 Dec 0x3e024002, session 1 0x2be52de5). A code of 0x200 or
	 * less clamps the high half to 0 so the pair cannot wrap.
	 */
	hi = code;
	lo = (code > 0x0200u) ? (uint32_t)code - 0x0200u : 0u;
	return (lo << 16) | hi;
}

/* CRC-16/MODBUS (poly 0xA001, init 0xFFFF). Covers every byte after the CRC. */
static uint16_t cal_crc16(const uint8_t *buf, size_t len)
{
	uint16_t crc = 0xffff;
	size_t i;
	int b;

	for (i = 0; i < len; i++) {
		crc ^= buf[i];
		for (b = 0; b < 8; b++) {
			if (crc & 1)
				crc = (uint16_t)((crc >> 1) ^ 0xa001);
			else
				crc >>= 1;
		}
	}
	return crc;
}

static float rd_f32(const uint8_t *p)
{
	union {
		uint32_t u;
		float f;
	} v;

	v.u = (uint32_t)p[0] | ((uint32_t)p[1] << 8) |
		((uint32_t)p[2] << 16) | ((uint32_t)p[3] << 24);
	return v.f;
}

static int cal_float_ok(float v)
{
	return v == v && v < 1.0e20f && v > -1.0e20f;
}

static int32_t cal_round(double x)
{
	if (x >= 0.0)
		return (int32_t)(x + 0.5);
	return (int32_t)(x - 0.5);
}

SR_PRIV void vto_cal_init_defaults(struct vto_cal *cal)
{
	if (!cal)
		return;
	memset(cal, 0, sizeof(*cal));
	cal->source = VTO_CAL_NONE;
}

/*
 * 4096-byte factory (0x1000) / user (0x2000) block from a 0x0105 unit.
 *
 *   0x000  uint16  CRC-16/MODBUS of bytes [2, 4096)
 *   0x002  uint16  length 0x1000
 *   0x004  uint16  reserved 0
 *   0x006  uint8   channel count 4
 *   0x007  uint8   tag 0x55
 *   0x008  uint16  aux (0x12e0 on the captured unit; not required)
 *   0x00A  float   coef[4][14]   offset DAC coefficient
 *   0x0EA  float   gain[4][14]   R12 gain factor (~2.2)
 *   0x1CA  12 bytes section gap (0x3f, 0x1a on the captured unit)
 *   0x1D6  float   fine_gain[17]
 *   0x21A  float   zero[20][14]  offset-DAC zero; rows 0..3 are CH1..CH4
 *                                and the later rows repeat those four
 *
 * Scale order is 0.5 mV .. 10 V. Centre-screen R164 high half is
 * round(zero + coef * 250). That reproduces the captured CH1 codes
 * 0x7b34 / 0x769a / 0x68a1 at 1 V / 2 V / 5 V. The same cells at
 * position 165 reproduce the Dec 2026 1 V / 2 V codes 0x7cbd / 0x79b2.
 * Driver index 0 is scale 3, so 1 V is scale 10 and 2 V is scale 11.
 */
SR_PRIV int vto_cal_parse(struct vto_cal *cal, const uint8_t *buf, size_t len,
		int source)
{
	struct vto_cal out;
	uint16_t crc, length;
	int ch, range, valid;

	if (!cal || !buf || len < VTO_CAL_BYTES)
		return 0;
	crc = (uint16_t)buf[0] | ((uint16_t)buf[1] << 8);
	if (cal_crc16(buf + 2, VTO_CAL_BYTES - 2) != crc)
		return 0;
	length = (uint16_t)buf[2] | ((uint16_t)buf[3] << 8);
	if (length != VTO_CAL_BYTES || buf[6] != VTO_CHANNELS || buf[7] != 0x55)
		return 0;

	memset(&out, 0, sizeof(out));
	out.source = source;
	valid = 0;
	for (ch = 0; ch < VTO_CHANNELS; ch++) {
		for (range = 0; range < VTO_CAL_RANGES; range++) {
			const uint8_t *coef_p, *gain_p, *zero_p;
			struct vto_cal_point *pt;
			unsigned idx = (unsigned)(ch * VTO_CAL_RANGES + range);

			coef_p = buf + 0x0a + idx * 4u;
			gain_p = buf + 0x0ea + idx * 4u;
			zero_p = buf + 0x21a + idx * 4u;
			pt = &out.ch[ch][range];
			pt->coef = rd_f32(coef_p);
			pt->gain = rd_f32(gain_p);
			pt->zero = rd_f32(zero_p);
			if (!cal_float_ok(pt->coef) || !cal_float_ok(pt->gain) ||
					!cal_float_ok(pt->zero))
				return 0;
			if (pt->zero < 20000.0f || pt->zero > 45000.0f)
				return 0;
			if (pt->gain < 0.5f || pt->gain > 8.0f)
				return 0;
			if (pt->coef < -500.0f || pt->coef > 500.0f)
				return 0;
			pt->valid = 1;
			valid++;
		}
	}
	if (valid != VTO_CHANNELS * VTO_CAL_RANGES)
		return 0;
	*cal = out;
	return 1;
}

SR_PRIV uint16_t vto_cal_r164_pos(const struct vto_cal *cal, int ch,
		int vdiv_idx, int position, int *ok)
{
	int range;
	const struct vto_cal_point *pt;
	int32_t code;
	uint16_t hard;

	if (ok)
		*ok = 0;
	if (ch < 0 || ch >= VTO_CHANNELS)
		return 0;
	range = vdiv_idx + VTO_CAL_DRIVER_BASE;
	if (cal && range >= 0 && range < VTO_CAL_RANGES) {
		pt = &cal->ch[ch][range];
		if (pt->valid) {
			code = cal_round((double)pt->zero +
					(double)pt->coef * (double)position);
			if (code < 0)
				code = 0;
			if (code > 65535)
				code = 65535;
			if (ok)
				*ok = 1;
			return (uint16_t)code;
		}
	}
	/* The three stored codes are the centre-screen measurement. */
	if (ch == 0 && position == VTO_YPOS_CENTER) {
		hard = vto_ch1_offset_hi(vdiv_idx);
		if (hard) {
			if (ok)
				*ok = 1;
			return hard;
		}
	}
	return 0;
}

SR_PRIV uint16_t vto_cal_r164(const struct vto_cal *cal, int ch, int vdiv_idx,
		int *ok)
{
	return vto_cal_r164_pos(cal, ch, vdiv_idx, VTO_YPOS_CENTER, ok);
}

SR_PRIV float vto_cal_gain(const struct vto_cal *cal, int ch, int vdiv_idx,
		int *ok)
{
	int range;

	if (ok)
		*ok = 0;
	if (!cal || ch < 0 || ch >= VTO_CHANNELS)
		return 0.0f;
	range = vdiv_idx + VTO_CAL_DRIVER_BASE;
	if (range < 0 || range >= VTO_CAL_RANGES)
		return 0.0f;
	if (!cal->ch[ch][range].valid)
		return 0.0f;
	if (ok)
		*ok = 1;
	return cal->ch[ch][range].gain;
}

static int cal_block_ready(const struct vto_cal *cal)
{
	int ch, range, n;

	if (!cal || cal->source == VTO_CAL_NONE)
		return 0;
	n = 0;
	for (ch = 0; ch < VTO_CHANNELS; ch++) {
		for (range = 0; range < VTO_CAL_RANGES; range++) {
			if (cal->ch[ch][range].valid)
				n++;
		}
	}
	return n == VTO_CHANNELS * VTO_CAL_RANGES;
}

static int coef_near(float a, float b)
{
	float d;

	d = a - b;
	if (d < 0.0f)
		d = -d;
	return d < 0.02f;
}

static int zero_near(float a, float b)
{
	float d;

	d = a - b;
	if (d < 0.0f)
		d = -d;
	return d < 1.0f;
}

/* Most common coef, and how many cells share it (within coef_near). */
static void coef_mode(const struct vto_cal *cal, float *mode, int *count)
{
	int ch, range, ch2, range2, best;
	float best_c;

	best = 0;
	best_c = 0.0f;
	for (ch = 0; ch < VTO_CHANNELS; ch++) {
		for (range = 0; range < VTO_CAL_RANGES; range++) {
			float c = cal->ch[ch][range].coef;
			int n = 0;

			for (ch2 = 0; ch2 < VTO_CHANNELS; ch2++) {
				for (range2 = 0; range2 < VTO_CAL_RANGES; range2++) {
					if (coef_near(cal->ch[ch2][range2].coef, c))
						n++;
				}
			}
			if (n > best) {
				best = n;
				best_c = c;
			}
		}
	}
	*mode = best_c;
	*count = best;
}

SR_PRIV void vto_cal_merge(struct vto_cal *dst, const struct vto_cal *factory,
		const struct vto_cal *user)
{
	struct vto_cal out;
	float mode;
	int mode_n, ch, range, used_user;
	int f_ok, u_ok;

	if (!dst)
		return;
	f_ok = cal_block_ready(factory);
	u_ok = cal_block_ready(user);
	if (!f_ok && !u_ok)
		return;
	if (f_ok && !u_ok) {
		*dst = *factory;
		return;
	}
	if (!f_ok && u_ok) {
		*dst = *user;
		return;
	}
	coef_mode(user, &mode, &mode_n);
	out = *factory;
	used_user = 0;
	for (ch = 0; ch < VTO_CHANNELS; ch++) {
		for (range = 0; range < VTO_CAL_RANGES; range++) {
			const struct vto_cal_point *u = &user->ch[ch][range];
			const struct vto_cal_point *f = &factory->ch[ch][range];
			int filler;
			float gd;

			/*
			 * Eight or more identical coefs is the filler a
			 * CRC-valid user block uses on ranges nobody
			 * calibrated. Those cells keep the factory coef.
			 */
			filler = mode_n >= 8 && coef_near(u->coef, mode);
			if (filler && (!coef_near(f->coef, mode) ||
					!zero_near(f->zero, u->zero)))
				continue;
			gd = u->gain - f->gain;
			if (gd < 0.0f)
				gd = -gd;
			if (!coef_near(u->coef, f->coef) || !zero_near(u->zero, f->zero) ||
					gd >= 0.001f)
				used_user++;
			out.ch[ch][range] = *u;
		}
	}
	out.source = used_user ? VTO_CAL_USER : factory->source;
	*dst = out;
}

SR_PRIV uint8_t vto_mcu_sum8(const uint8_t *pkt, unsigned n)
{
	unsigned i;
	unsigned sum;

	sum = 0;
	if (!pkt)
		return 0;
	for (i = 0; i < n; i++)
		sum += pkt[i];
	return (uint8_t)sum;
}

SR_PRIV int vto_mcu_checksum_ok(const uint8_t *pkt, unsigned n)
{
	unsigned flen;
	unsigned total;

	if (!pkt || n < 4 || pkt[0] != 0xaa)
		return 0;
	flen = pkt[1];
	total = 2u + flen;
	if (flen < 2 || total > n)
		return 0;
	return vto_mcu_sum8(pkt, total - 1u) == pkt[total - 1u];
}

SR_PRIV int vto_mcu_is_poweroff(const uint8_t *pkt, unsigned n)
{
	if (!pkt || n < 4)
		return 0;
	return pkt[0] == 0xaa && pkt[1] == 0x03 && pkt[2] == 0x01 &&
		pkt[3] == 0x1b;
}

SR_PRIV unsigned vto_mcu_charge_poll(uint8_t *out, unsigned cap)
{
	static const uint8_t pkt[] = { 0xaa, 0x03, 0x01, 0x1d, 0xcb };

	if (!out || cap < sizeof(pkt))
		return 0;
	memcpy(out, pkt, sizeof(pkt));
	return (unsigned)sizeof(pkt);
}

SR_PRIV unsigned vto_mcu_battery_poll(uint8_t *out, unsigned cap)
{
	static const uint8_t pkt[] = { 0xaa, 0x04, 0x51, 0xaa, 0x2c, 0xd5 };

	if (!out || cap < sizeof(pkt))
		return 0;
	memcpy(out, pkt, sizeof(pkt));
	return (unsigned)sizeof(pkt);
}

SR_PRIV int vto_battery_charging(int charge)
{
	return charge != 0 && charge != 3;
}

SR_PRIV int vto_battery_level_from_pair(uint8_t a, uint8_t b)
{
	unsigned level;

	if (a == 0xff && b == 0xff)
		return VTO_BATTERY_NONE;
	level = a > b ? a : b;
	if (level > 109u)
		return VTO_BATTERY_NONE;
	return (int)level;
}

SR_PRIV void vto_battery_clear(struct vto_battery *st)
{
	if (!st)
		return;
	st->have_level = 0;
	st->have_charge = 0;
	st->level = VTO_BATTERY_NONE;
	st->charge = 0;
	st->charging = 0;
	st->present = 0;
}

static void battery_refresh(struct vto_battery *st)
{
	st->charging = st->have_charge ? vto_battery_charging(st->charge) : 0;
	st->present = st->have_level && st->level >= 0 &&
		st->level <= 100;
}

static int mcu_apply_frame(const uint8_t *pkt, unsigned n, struct vto_battery *st)
{
	unsigned flen;
	uint8_t cmd;

	if (!vto_mcu_checksum_ok(pkt, n))
		return 0;
	flen = pkt[1];
	cmd = pkt[2];
	if (cmd == 0x02 && flen == 3) {
		st->charge = pkt[3];
		st->have_charge = 1;
		battery_refresh(st);
		return 1;
	}
	if (cmd == 0x52 && flen == 4) {
		st->level = vto_battery_level_from_pair(pkt[3], pkt[4]);
		st->have_level = 1;
		battery_refresh(st);
		return 1;
	}
	return 0;
}

static int mcu_apply_payload(const uint8_t *payload, unsigned n,
		struct vto_battery *st)
{
	unsigned i;
	int updated;

	updated = 0;
	i = 0;
	while (i + 2u <= n) {
		unsigned flen;
		unsigned total;

		if (payload[i] != 0xaa) {
			i++;
			continue;
		}
		flen = payload[i + 1u];
		total = 2u + flen;
		if (flen < 2 || i + total > n)
			break;
		if (mcu_apply_frame(payload + i, total, st))
			updated = 1;
		i += total;
	}
	return updated;
}

SR_PRIV int vto_ep4_apply(const uint8_t *pkt, size_t len, struct vto_battery *st)
{
	uint32_t klen;
	unsigned off;

	if (!pkt || !st || len < VTO_EP4_BYTES)
		return 0;
	if (pkt[0] != 'A' || pkt[1] != 'G' || pkt[2] != 'P' || pkt[3] != 'F')
		return 0;
	klen = rd_le32_pair(pkt + 64);
	off = 68;
	if (klen == 0) {
		klen = rd_le32_pair(pkt + 128);
		off = 132;
	}
	if (klen == 0 || klen > (uint32_t)(VTO_EP4_BYTES - off))
		return 0;
	return mcu_apply_payload(pkt + off, klen, st);
}
