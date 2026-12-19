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
/*
 * Vertical position of the Dec 2026 official-app capture (10 mV through
 * 2 V). round(zero + coef * 165) is 0x7cbd at 1 V and 0x79b2 at 2 V.
 * Centre-screen programming stays at 250.
 */
#define VTO_YPOS_CAPTURE	165
/* Older-ADC front-end commands. One byte per channel follows the header. */
#define VTO_CMD_ADC		0x03033301u
#define VTO_CMD_SHIFT		0x03033309u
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
/*
 * Always 1. Sample volts and the R55 trigger code both use the plain
 * V/div. The old 5 V / 10 V trims compensated for a retained R241 image.
 */
SR_PRIV double vto_vdiv_scale(int vdiv_idx);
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
/* ADC nibble word, CH1 in the low nibble. 3–4 enabled channels use every lane. */
SR_PRIV uint16_t vto_adc_2a(const int vdiv_idx[4]);
/*
 * Running-mode ADC nibble word. 1–2 enabled channels write 0x2B and leave
 * CH3/CH4 at 0; a disabled CH1/CH2 lane stays at nibble 1.
 */
SR_PRIV uint16_t vto_adc_nibbles(const int vdiv_idx[4], const int enabled[4],
		unsigned n_enabled);
/* 0x2B when 1–2 channels sample, 0x2A when 3–4 sample. */
SR_PRIV uint8_t vto_adc_reg(unsigned n_enabled);
/* ADC full-scale register 0x55: 26 for 1–2 channels, 63 for 3–4. */
SR_PRIV uint16_t vto_adc_fullscale(unsigned n_enabled);
/* ADC register 0x31: 0x0102 for 1–2 channels, 0x0204 for 3–4. */
SR_PRIV uint16_t vto_adc_mode31(unsigned n_enabled);
SR_PRIV unsigned vto_enabled_count(const int enabled[4]);
SR_PRIV uint16_t vto_ch1_offset_hi(int vdiv_idx);
/* Historical init-replay R12 words. Live writes use vto_r12_word(). */
SR_PRIV uint32_t vto_ch1_r12_word0(int vdiv_idx);
/*
 * Live R12 word for one channel. n = round(gain * 256) in bits 18–28,
 * m = round(-position * 256 / gain) in bits 0–17. Centre position is 250.
 */
SR_PRIV uint32_t vto_r12_word(float gain, int position);
SR_PRIV uint32_t vto_ch1_r12_word(int vdiv_idx, float gain, int have_gain);
/* Centre-screen DAC codes outside this band are not written. */
SR_PRIV int vto_r164_in_range(uint16_t code);
/*
 * R164 words. Word 0 is CH4 in bits 31:16 and CH3 in bits 15:0. Word 1 is
 * CH1 in bits 31:16 and CH2 in bits 15:0.
 */
SR_PRIV void vto_r164_pack(uint16_t ch1, uint32_t out[2]);
SR_PRIV void vto_r164_pack4(const uint16_t dac[4], uint32_t out[2]);
/*
 * Running-mode R241 for one channel. Word 0 is the channel bit
 * (0x10, 0x20, 0x40, 0x80). A = round(gain * 16). B places the trace.
 */
SR_PRIV void vto_r241_running(int ch, float gain, uint32_t w[3]);
/* CH1 running-mode words at the default EEPROM gain 2.25. */
SR_PRIV int vto_r241_ch1(int vdiv_idx, uint32_t w[3]);
/* EEPROM gain for this channel and range, or 2.25 when the cell is missing. */
SR_PRIV float vto_gain_or_default(const struct vto_cal *cal, int ch, int vdiv_idx);

enum {
	VTO_STEP_FPGA = 1,
	VTO_STEP_BYTES = 2,
	VTO_STEP_WAIT = 3,
};

/* One USB write in the V/div front-end sequence. Wait stores microseconds in aux. */
struct vto_io_step {
	uint8_t kind;
	uint8_t nwords;
	uint16_t reg;
	uint32_t aux;
	uint32_t w[4];
	uint8_t raw[4];
};

#define VTO_FRONTEND_STEPS_MAX	32

struct vto_frontend_cfg {
	const struct vto_cal *cal;
	int enabled_from[VTO_CHANNELS];
	int enabled_to[VTO_CHANNELS];
	int position;
};

/*
 * Running-mode V/div sequence for every channel. R164 for each lane that
 * has a DAC code, R240 0x22/0x0c, optional relay pulse and 3 ms, idle
 * shift, ADC 0x2B or 0x2A with the matching 0x31 / 0x55 mode, R240
 * 0x22/0x0a and 0x22/0x0c. A vertical change then waits 20 ms, writes
 * R12 for all four channels, R241 for each enabled channel, and R240
 * 0x33. cfg may be NULL: every channel is treated as enabled and gains
 * fall back to 2.25. Returns 0 when nothing changed or cap is too small.
 */
SR_PRIV unsigned vto_frontend_steps(const int from_idx[4], const int to_idx[4],
		const uint8_t shift_from[4], const uint8_t shift_to[4],
		const struct vto_frontend_cfg *cfg, unsigned r240_counter,
		struct vto_io_step *steps, unsigned cap);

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
/* Same formula at an explicit vertical position. Fallback codes are centre only. */
SR_PRIV uint16_t vto_cal_r164_pos(const struct vto_cal *cal, int ch,
		int vdiv_idx, int position, int *ok);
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
 * init_steps_1v.json's first R240 counter is 3. A warm-open Stop uses
 * the previous counter so the replay that follows stays in order.
 * That replay's last R48 word 1 is source CH4, rising, Auto. Its last
 * R55 image is zeros except word 3.
 */
#define VTO_WARM_STOP_COUNTER	2u
#define VTO_INIT_R48_W1		0x00003000u
#define VTO_INIT_R55_CH4	0x2be52de5u
/*
 * device_mode. Same numeric values the driver stores in mode_want.
 * Auto and Normal stream; Single captures one arm at a time.
 */
enum {
	VTO_MODE_AUTO = 0,
	VTO_MODE_NORM = 1,
	VTO_MODE_SINGLE = 2,
};
/* EP6 frame = 30 * 65536 + 46080. */
#define VTO_EP6_PIECES		31
/* 1 when nbytes is empty or a whole number of EP6 frames. */
SR_PRIV int vto_ep6_on_frame(size_t nbytes);
/* Byte count of EP6 piece 0..30, or 0 if piece is out of range. */
SR_PRIV int vto_ep6_piece_len(int piece);
/*
 * R240 command 0x11 parameter that arms the next frame after one has
 * been read and the session still wants more. 1 = Run (Auto and
 * Normal), 2 = Single. -1 if mode is not one of those.
 *
 * The init replay's Run free-runs while it stays in effect (no Stop).
 * Stop ends that loop. The next Run on a warm FPGA (B3 already 2/2)
 * delivers one EP6 frame and then the endpoint NAKs. Single already
 * sent 0x11/2 after every frame. Auto and Normal have to send 0x11/1.
 */
SR_PRIV int vto_next_arm_param(int mode);
/*
 * Frames to drop after a front-end or record-length write.
 * 0 when the scope is stopped (the write is flushed before Run).
 * 3 when acquisition_running is set and frontend_changed is set.
 */
SR_PRIV int vto_settle_drop_count(int frontend_changed,
		int acquisition_running);
/*
 * Register 48, four words. Word 0 stays 0x0000f000. slope_mode is word 1
 * bits 20-21: 0 rising, 1 falling, 2 either. source is 0..3 (CH1..CH4)
 * in word 1 bits 12-14. normal sets word 1 bit 15 (1 = Normal, 0 = Auto).
 * 11 Dec 2026 Bursts 8/9 are source 0, rising, Auto.
 */
SR_PRIV void vto_trigger_regs(uint32_t out[4], int source, int slope_mode,
		int normal);
/*
 * Probe-tip volts to the R55 upper-threshold code. Same unit as
 * vto_sample_to_volts(). Zero pixels is 0x5b4b. The channel probe
 * defaults to 1.
 */
SR_PRIV uint16_t vto_r55_level_code(double volts, double vdiv, double probe);
/*
 * One R55 channel word. Low half is code. High half is code - 0x200,
 * or 0 when code is 0x200 or below. 0x4002 packs to 0x3e024002.
 */
SR_PRIV uint32_t vto_r55_level_word(uint16_t code);
/* Set or clear R0 bits 21..24 for GND coupling. base is usually VTO_R0_BASE. */
SR_PRIV uint32_t vto_r0_with_gnd(uint32_t base, const int coupling[4]);

/*
 * EP4 AGPF status and MCU battery replies. Length is a little-endian
 * uint32 at offset 64 with payload at 68 (VATO). If that length is 0,
 * length is at 128 and payload at 132 (VTO). MCU frames are
 * AA <len> <cmd> <data...> <sum8>, where len counts the bytes after
 * the length field. Charge is cmd 0x02. Battery is cmd 0x52, level
 * max(A, B); FF FF or a max above 109 is 110 (no battery).
 * Charging is charge != 0 && charge != 3.
 */
#define VTO_EP4_BYTES		256u
#define VTO_BATTERY_NONE	110
#define VTO_CMD_MCU		0x03033307u
#define VTO_BATTERY_FIRST_US	900000
#define VTO_BATTERY_POLL_US	3767000

struct vto_battery {
	int have_level;
	int have_charge;
	int level;
	int charge;
	int charging;
	int present;
};

SR_PRIV uint8_t vto_mcu_sum8(const uint8_t *pkt, unsigned n);
SR_PRIV int vto_mcu_checksum_ok(const uint8_t *pkt, unsigned n);
/* 1 if pkt is the auto power-off command AA 03 01 1B. */
SR_PRIV int vto_mcu_is_poweroff(const uint8_t *pkt, unsigned n);
SR_PRIV unsigned vto_mcu_charge_poll(uint8_t *out, unsigned cap);
SR_PRIV unsigned vto_mcu_battery_poll(uint8_t *out, unsigned cap);
SR_PRIV int vto_battery_charging(int charge);
SR_PRIV int vto_battery_level_from_pair(uint8_t a, uint8_t b);
SR_PRIV void vto_battery_clear(struct vto_battery *st);
/* Apply one 256-byte AGPF packet. Returns 1 if a valid MCU reply updated st. */
SR_PRIV int vto_ep4_apply(const uint8_t *pkt, size_t len, struct vto_battery *st);

#endif
