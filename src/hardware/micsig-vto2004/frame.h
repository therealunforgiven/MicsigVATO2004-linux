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
	/* Header words 6..9: low byte min-128, high byte max-128. */
	int adc_min[VTO_CHANNELS];
	int adc_max[VTO_CHANNELS];
	uint8_t adc_min_byte[VTO_CHANNELS];
	uint8_t adc_max_byte[VTO_CHANNELS];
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
/* Always 1. The 5 V and 10 V software trims shrank an unclipped 10 V/div reading. */
SR_PRIV double vto_vdiv_scale(int vdiv_idx);
/*
 * Header ADC bytes are stored as code+128 and decoded by subtracting 128.
 * A logged max of 127 is raw byte 255, the top of that 8-bit field.
 * Estimate the decoded ADC code that corresponds to waveform count 0.
 */
SR_PRIV int vto_adc_zero_estimate(int adc_min, int adc_max, int raw_min,
		int raw_max, double *zero);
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
/* Historical init-replay R12 words. The live V/div path does not send them. */
SR_PRIV uint32_t vto_ch1_r12_word0(int vdiv_idx);
/*
 * CH1 R12 with the vertical-position byte set so the 0..255 ADC window
 * is centered on waveform count 0. The init replay leaves that byte at
 * 0x91, which places the window at about -541..+36. Bits 15:8 are an
 * unsigned position: increasing the byte raises the waveform counts.
 * 0xff puts ADC byte 128 near count 0. The gain half and the low byte
 * stay at the captured word. Ranges with no captured word use the 1 V
 * word the replay leaves behind.
 */
SR_PRIV uint32_t vto_ch1_r12_centered(int vdiv_idx);
/* DAC codes that move CH1 by one header-ADC code on this V/div. */
SR_PRIV int vto_r164_per_adc(int vdiv_idx);
/* Move a centre R164 code so the measured header zero lands near 0 (byte 128). */
SR_PRIV uint16_t vto_r164_for_midscale(uint16_t code, double zero_header,
		int vdiv_idx);
/*
 * Live R12 word. Always 0. The official app does not rewrite R12 on a
 * V/div change; scaling the 1 V high half by EEPROM gain / 2.26835 railed
 * 500 mV/div and 10 V/div. gain and have_gain are ignored.
 */
SR_PRIV uint32_t vto_ch1_r12_word(int vdiv_idx, float gain, int have_gain);
/* Centre-screen DAC codes outside this band are not written. */
SR_PRIV int vto_r164_in_range(uint16_t code);
/*
 * R164 words. Word 0 is CH4/CH3 (0x84488e71 in both captures). Word 1 is
 * CH1 in bits 31:16 and the init-replay CH2 lane 0x8187 in bits 15:0.
 * The Dec 2026 capture held CH2 at 0x7ab1 because CH2 was not at 5 V.
 */
SR_PRIV void vto_r164_pack(uint16_t ch1, uint32_t out[2]);
/* Captured CH1 R241 words. Returns 0 for ranges the capture did not step. */
SR_PRIV int vto_r241_ch1(int vdiv_idx, uint32_t w[3]);
/*
 * R241 words for one channel. Word 0 selects the channel (CH1 0x10,
 * CH2 0x20, CH3 0x40, CH4 0x80) and sets bit 0x02 on the high relay
 * group. Uncaptured 5 mV / 5 V / 10 V steps reuse the nearest captured
 * coefficients in that group. The init replay leaves every channel on
 * the 100 mV triple.
 */
SR_PRIV int vto_r241_words(int ch, int vdiv_idx, uint32_t w[3]);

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
	uint32_t w[3];
	uint8_t raw[4];
};

/*
 * Init-replay commit that follows every R164 write: R164, R240 0x22/0x0c,
 * the current shift bytes, R240 0x22/0x0a, R240 0x22/0x0c, 20 ms, R22,
 * and R240 0x55. The caller writes the captured CH1 R12 word between the
 * wait and R22. A bare R164 write does not move CH1.
 * Returns 0 when the code is out of range or cap is too small.
 */
SR_PRIV unsigned vto_r164_latch_steps(uint16_t ch1_dac, const uint8_t shift[4],
		unsigned r240_counter, struct vto_io_step *steps, unsigned cap);

/*
 * Official-app CH1 V/div sequence. R164 (when have_ch1_dac), then
 * R240 0x22/0x0c, optional relay-only pulse and 3 ms, the idle shift
 * bytes, ADC 0x2A when its word changes, R240 0x22/0x0a, R240 0x22/0x0c.
 * A V/div change then waits 20 ms, writes R241 for each channel whose
 * range changed, and refreshes with R240 0x33. Register 12 is never included.
 * force_relay pulses every channel into the requested group even when the
 * software V/div already matches. The init replay pulses CH1 high (0x80)
 * and CH2-CH4 low (0x40), so a later 5 V idle byte does not move those relays.
 * Returns 0 when nothing changed or cap is too small.
 */
SR_PRIV unsigned vto_frontend_steps(const int from_idx[4], const int to_idx[4],
		const uint8_t shift_from[4], const uint8_t shift_to[4],
		uint16_t ch1_dac, int have_ch1_dac, unsigned r240_counter,
		int force_relay, struct vto_io_step *steps, unsigned cap);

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
/*
 * Waveform slot for one enabled channel. A 4-channel header keeps the
 * channel index. When n_ch equals the enabled count and is below 4, slots
 * are packed in channel order. Returns -1 if the channel is off or has no slot.
 */
SR_PRIV int vto_wave_slot(const int enabled[VTO_CHANNELS], int n_ch, int ch);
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
/*
 * 1 if this wave_len can belong to the programmed depth.
 * depth/5 is the usual length, 1000 was seen at depth 1k and 20k, and
 * 100000 is both the 500k length and the short-depth length on the
 * 0x0105 unit. A leftover 100000 frame after a switch away from 500k
 * is dropped only while learned_100k is clear and fewer than two such
 * frames have already been dropped. A unit that keeps returning 100000
 * is then accepted, so a valid depth cannot drop every frame.
 * *stale_drops and *learned_100k are updated when those pointers are set.
 */
SR_PRIV int vto_keep_wave_len(uint32_t wave_len, uint32_t depth,
		uint32_t prev_len, int learned_100k, int *stale_drops,
		int *learned_out);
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
 * A level change inside a capture can be a real signal: a ramp, a load
 * step, or a PWM burst starting. Drop that frame only while settings are
 * still settling. Otherwise keep it and let the caller log the step.
 */
SR_PRIV int vto_drop_level_step(int settings_settling, int level_changed);
SR_PRIV int vto_samples_have_level_step(const int16_t *samples, uint32_t n);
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
 * defaults to 1 so samples are BNC volts.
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
