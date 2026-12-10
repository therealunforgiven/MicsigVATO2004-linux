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

/*
 * Pure frame and register helpers for the Micsig VTO2004 / VATO2004.
 *
 * No libusb and no glib. The numbers come from docs/protocol.md (sections
 * 8 and 13-16) and from the recorded init_steps_1v.json sequence. The
 * standalone test (tests/test_frame.c) compiles this file with
 * -DVTO_FRAME_STANDALONE.
 */

#ifndef LIBSIGROK_HARDWARE_MICSIG_VTO2004_FRAME_H
#define LIBSIGROK_HARDWARE_MICSIG_VTO2004_FRAME_H

#include <stddef.h>
#include <stdint.h>

#ifndef SR_PRIV
#define SR_PRIV
#endif

/* EP6 frame. 1024 + 1024*550*2 + 65536 + 4*204800 = 2012160. */
#define VTO_FRAME_BYTES		2012160u
#define VTO_HDR_BYTES		1024u
#define VTO_BITMAP_BYTES	1126400u
#define VTO_SERIAL_BYTES	65536u
#define VTO_SLOT_BYTES		204800u
#define VTO_WAVE_OFFSET		(VTO_HDR_BYTES + VTO_BITMAP_BYTES + VTO_SERIAL_BYTES)
#define VTO_MAX_SAMPLES		(VTO_SLOT_BYTES / 2u)
#define VTO_PX_PER_DIV		55
#define VTO_CHANNELS		4

/* 4-channel acquisition clock when register 7 is {1, 1}. */
#define VTO_ACQ_HZ		250000000ull
/* Depth used by the confirmed 1 V/div, 200 us/div capture. */
#define VTO_DEPTH_CONFIRMED	500000u
#define VTO_R11_CONFIRMED	50000u
/* Register 0 value left by that capture (GND/AC bits clear). */
#define VTO_R0_BASE		0x00081000u

/*
 * Driver V/div list for the FX2 0x0105 front end. Sub-5 mV steps exist in
 * the EEPROM tables but are not offered: the datasheet starts at 5 mV/div.
 * Index order is the SR_CONF_VDIV order.
 */
enum {
	VTO_VDIV_5MV = 0,
	VTO_VDIV_10MV,
	VTO_VDIV_20MV,
	VTO_VDIV_50MV,
	VTO_VDIV_100MV,
	VTO_VDIV_200MV,
	VTO_VDIV_500MV,
	VTO_VDIV_1,
	VTO_VDIV_2,
	VTO_VDIV_5,
	VTO_VDIV_10,
	VTO_VDIV_COUNT
};

/* EEPROM scale IDs 0..13 are 0.5 mV .. 10 V. Driver index 0 is scale 3. */
#define VTO_CAL_RANGES		14
#define VTO_CAL_BYTES		4096u
#define VTO_CAL_DRIVER_BASE	3
/* Vendor vertical-position code at screen centre. dac = zero + coef * pos. */
#define VTO_YPOS_CENTER		250
#define VTO_EEPROM_FACTORY	0x1000u
#define VTO_EEPROM_USER		0x2000u

enum {
	VTO_CAL_NONE = 0,
	VTO_CAL_FACTORY = 1,
	VTO_CAL_USER = 2,
};

enum {
	VTO_COUP_DC = 0,
	VTO_COUP_AC = 1,
	VTO_COUP_GND = 2,
};

struct vto_frame_info {
	uint16_t sync;
	uint16_t flags;
	int bitmap_valid;
	int wave_valid;
	int serial_valid;
	int trigger_flag;
	int n_ch;
	uint32_t wave_len;
	uint16_t frame_counter;
};

SR_PRIV int vto_frame_parse(const uint8_t *buf, size_t len,
		struct vto_frame_info *info);
SR_PRIV int16_t vto_frame_sample(const uint8_t *buf, int slot, uint32_t index);
SR_PRIV double vto_sample_to_volts(int16_t sample, double volts_per_div,
		double probe);

struct vto_vdiv_info {
	uint64_t num;
	uint64_t den;
	uint8_t gain_bits;
	uint8_t adc_nibble;
	uint8_t relay; /* 0x40 low group, 0x80 high group */
};

struct vto_tb_step {
	uint64_t num;
	uint64_t den;
	uint32_t r7;
	uint32_t depth;
};

struct vto_cal_point {
	float zero;
	float coef;
	float gain;
	int valid;
};

struct vto_cal {
	int source;
	struct vto_cal_point ch[VTO_CHANNELS][VTO_CAL_RANGES];
};

SR_PRIV unsigned vto_vdiv_count(void);
SR_PRIV const struct vto_vdiv_info *vto_vdiv_get(unsigned idx);
SR_PRIV double vto_vdiv_volts(int vdiv_idx);
/* Match num/den even when the fraction is reduced (1/5 == 200 mV). */
SR_PRIV int vto_vdiv_find(uint64_t num, uint64_t den);
/* 0 = low relay group (5–200 mV), 1 = high (500 mV–10 V). */
SR_PRIV int vto_vdiv_relay_group(int vdiv_idx);
SR_PRIV int vto_vdiv_relay_cross(int from_idx, int to_idx);
/* Relay-only pulse byte: 0x40 or 0x80, no gain and no coupling bits. */
SR_PRIV uint8_t vto_relay_pulse_byte(int vdiv_idx);

SR_PRIV unsigned vto_timebase_count(void);
SR_PRIV const struct vto_tb_step *vto_timebase_get(unsigned idx);
SR_PRIV int vto_timebase_find(uint64_t num, uint64_t den);

/* Front-end shift byte. vdiv_idx is VTO_VDIV_*. Both relay bits are set. */
SR_PRIV uint8_t vto_shift_byte(int vdiv_idx, int coupling, int enabled);
/* ADC register 0x2A, one nibble per channel, CH1 in the low nibble. */
SR_PRIV uint16_t vto_adc_2a(const int vdiv_idx[4]);
SR_PRIV uint16_t vto_ch1_offset_hi(int vdiv_idx);
SR_PRIV uint32_t vto_ch1_r12_word0(int vdiv_idx);
/*
 * CH1 R12 word 0 for this step. Captured 1 V / 2 V / 5 V words win.
 * Any other range with an EEPROM gain builds the high half from that
 * gain and keeps the CH1 trim from the 1 V capture in the low half.
 * Returns 0 when this range has neither.
 */
SR_PRIV uint32_t vto_ch1_r12_word(int vdiv_idx, float gain, int have_gain);
/* Centre-screen DAC codes outside this band are not written. */
SR_PRIV int vto_r164_in_range(uint16_t code);

/*
 * One FPGA write in the depth-commit sequence. Register 1 is never
 * included: the 465-command init replay does not write it.
 */
struct vto_reg_step {
	uint16_t reg;
	uint8_t nwords;
	uint32_t w[3];
};

/*
 * Order the FPGA latches, matching the init replay's depth block with
 * register 7 last so a shorter depth is committed even when the divider
 * value does not change. Returns the step count, or 0 if cap is too small.
 */
SR_PRIV unsigned vto_depth_commit_steps(uint32_t depth, uint32_t r7,
		struct vto_reg_step *steps, unsigned cap);

/*
 * Read one waveform sample. Returns 0 and writes *out, or -1 if the index
 * is outside wave_len / the slot, or the byte would fall outside len.
 */
SR_PRIV int vto_frame_read_sample(const uint8_t *buf, size_t len, int slot,
		uint32_t index, uint32_t wave_len, int16_t *out);

SR_PRIV void vto_cal_init_defaults(struct vto_cal *cal);
/* 1 if buf is a valid 4096-byte factory/user block and was stored. */
SR_PRIV int vto_cal_parse(struct vto_cal *cal, const uint8_t *buf, size_t len,
		int source);
/* Centre-screen R164 high half. *ok is 0 when this range has no value. */
SR_PRIV uint16_t vto_cal_r164(const struct vto_cal *cal, int ch, int vdiv_idx,
		int *ok);
SR_PRIV float vto_cal_gain(const struct vto_cal *cal, int ch, int vdiv_idx,
		int *ok);
/*
 * Factory is the baseline. A user cell whose coef is the block's filler
 * value (the same coef on many ranges) does not replace a factory cell.
 * A user cell with its own coef does. Either argument may be NULL.
 */
SR_PRIV void vto_cal_merge(struct vto_cal *dst, const struct vto_cal *factory,
		const struct vto_cal *user);
SR_PRIV uint32_t vto_r11_for_depth(uint32_t depth);
SR_PRIV uint64_t vto_delivered_hz(uint64_t acq_hz, uint32_t depth,
		uint32_t wave_len);
SR_PRIV uint32_t vto_r240_pack(unsigned counter, unsigned command,
		unsigned param);
/*
 * Register 48 words. slope_fall is 0 or 1 (word0 bits 0-3). normal is 1
 * to set word1 bit 15. source is 0..3 in word1 bits 12-14. The recorded
 * capture is source 3, slope_fall 0, normal 0.
 */
SR_PRIV void vto_trigger_regs(uint32_t out[4], int source, int slope_mode,
		int normal);
SR_PRIV uint16_t vto_r55_level_code(double volts, double vdiv, double probe);
/* Set or clear R0 bits 21..24 for GND coupling. base is usually VTO_R0_BASE. */
SR_PRIV uint32_t vto_r0_with_gnd(uint32_t base, const int coupling[4]);

#endif
