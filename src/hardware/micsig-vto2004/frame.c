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

	if (info->wave_len > VTO_MAX_SAMPLES)
		return -1;
	return 0;
}

SR_PRIV int16_t vto_frame_sample(const uint8_t *buf, int slot, uint32_t index)
{
	const uint8_t *p;

	p = buf + VTO_WAVE_OFFSET + (size_t)slot * VTO_SLOT_BYTES +
		(size_t)index * 2u;
	return (int16_t)rd_le16(p);
}

SR_PRIV double vto_sample_to_volts(int16_t sample, double volts_per_div,
		double probe)
{
	return (double)sample * volts_per_div * probe / (double)VTO_PX_PER_DIV;
}

SR_PRIV uint8_t vto_shift_byte(int vdiv_idx, int coupling, int enabled)
{
	uint8_t b;

	/* Both relay bits set: the idle value. Live V/div changes do not pulse. */
	b = 0xc0;
	if (coupling == VTO_COUP_DC)
		b |= 0x20;
	if (!enabled)
		b |= 0x02;
	if (vdiv_idx == VTO_VDIV_2)
		b |= 0x04;
	else if (vdiv_idx == VTO_VDIV_5)
		b |= 0x0c;
	return b;
}

SR_PRIV uint16_t vto_adc_2a(const int vdiv_idx[4])
{
	uint16_t v;
	int ch;

	/*
	 * The 5 V -> 1 V capture changed 0x3333 into 0x3331, which is CH1's
	 * nibble (3 = 5 V, 1 = 1 V or 2 V) with the other channels left at
	 * 5 V. CH2-CH4 use the same packing; that part is not separately
	 * confirmed.
	 */
	v = 0;
	for (ch = 0; ch < VTO_CHANNELS; ch++) {
		unsigned nib = (vdiv_idx[ch] == VTO_VDIV_5) ? 3u : 1u;
		v |= (uint16_t)(nib << (4 * ch));
	}
	return v;
}

SR_PRIV uint16_t vto_ch1_offset_hi(int vdiv_idx)
{
	/* R164 word 1, high half, from the 5 V -> 2 V -> 1 V capture. */
	static const uint16_t hi[3] = { 0x7b34, 0x769a, 0x68a1 };

	if (vdiv_idx < 0 || vdiv_idx > 2)
		return 0;
	return hi[vdiv_idx];
}

SR_PRIV uint32_t vto_ch1_r12_word0(int vdiv_idx)
{
	static const uint32_t w0[3] = { 0x091791ccu, 0x090b913bu, 0x09079125u };

	if (vdiv_idx < 0 || vdiv_idx > 2)
		return 0;
	return w0[vdiv_idx];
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
	if (!acq_hz || !depth || !wave_len)
		return 0;
	return acq_hz * (uint64_t)wave_len / (uint64_t)depth;
}

SR_PRIV uint32_t vto_r240_pack(unsigned counter, unsigned command,
		unsigned param)
{
	return 0x80000000u
		| ((counter & 0x7fffu) << 16)
		| ((command & 0xffu) << 8)
		| (param & 0xffu);
}

SR_PRIV void vto_trigger_regs(uint32_t out[4], int source, int slope_fall,
		int normal)
{
	uint32_t w0, w1;

	/* Preserve the recorded upper bits of word 0 (0xf000). */
	w0 = 0x0000f000u | ((uint32_t)slope_fall & 0xfu);
	w1 = 0x00003000u;
	w1 &= ~((7u << 12) | (1u << 15));
	w1 |= ((uint32_t)source & 7u) << 12;
	if (normal)
		w1 |= 1u << 15;
	out[0] = w0;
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

	if (vdiv <= 0.0 || probe <= 0.0)
		return 0x5b4bu;
	counts = (volts / (vdiv * probe)) * (double)VTO_PX_PER_DIV;
	/* Calibrated at 1 V/div: 0 counts = 0x5b4b (23371), 42.67 codes/count. */
	code = 23371.0 + counts * (128.0 / 3.0);
	if (code < 0.0)
		code = 0.0;
	if (code > 65535.0)
		code = 65535.0;
	ic = (long)(code + 0.5);
	return (uint16_t)ic;
}
