/*
 * Standalone checks for the frame decoder and the register encodings.
 * Build: see the Makefile. No libsigrok and no hardware.
 */

#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#define VTO_FRAME_STANDALONE
#include "frame.c"

static int g_failed;

static void expect_int(const char *name, long long got, long long want)
{
	if (got != want) {
		fprintf(stderr, "FAIL %s: got %lld want %lld\n", name, got, want);
		g_failed++;
	}
}

static void expect_near(const char *name, double got, double want)
{
	double d = got - want;

	if (d < 0)
		d = -d;
	if (d > 1e-9) {
		fprintf(stderr, "FAIL %s: got %.12f want %.12f\n", name, got, want);
		g_failed++;
	}
}

static void put_u16(uint8_t *p, unsigned off, unsigned v)
{
	p[off] = (uint8_t)v;
	p[off + 1] = (uint8_t)(v >> 8);
}

static void put_u32(uint8_t *p, unsigned off, unsigned v)
{
	put_u16(p, off, v & 0xffff);
	put_u16(p, off + 2, v >> 16);
}

static void put_bytes(uint8_t *p, unsigned off, const uint8_t *b, unsigned n)
{
	memcpy(p + off, b, n);
}

static uint16_t crc16_modbus(const uint8_t *buf, size_t len)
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

/* Fill a 4096-byte cal block. CH1 1 V / 2 V / 5 V cells are the real dump. */
static void build_cal_block(uint8_t *buf)
{
	static const uint8_t ch1_1v_coef[] = { 0x69, 0x03, 0x94, 0xc0 };
	static const uint8_t ch1_2v_coef[] = { 0x7b, 0x15, 0x15, 0xc1 };
	static const uint8_t ch1_5v_coef[] = { 0x5a, 0xd0, 0xba, 0xc1 };
	static const uint8_t ch1_1v_gain[] = { 0xb8, 0x2c, 0x11, 0x40 };
	static const uint8_t ch1_2v_gain[] = { 0x42, 0x72, 0x10, 0x40 };
	static const uint8_t ch1_5v_gain[] = { 0xa5, 0x52, 0x10, 0x40 };
	static const uint8_t ch1_1v_zero[] = { 0x83, 0x70, 0xff, 0x46 };
	static const uint8_t ch1_2v_zero[] = { 0x01, 0x67, 0xff, 0x46 };
	static const uint8_t ch1_5v_zero[] = { 0xff, 0xdc, 0xfe, 0x46 };
	static const uint8_t def_zero[] = { 0x00, 0x00, 0x00, 0x47 };
	static const uint8_t def_coef[] = { 0x00, 0x00, 0x80, 0xbf };
	static const uint8_t def_gain[] = { 0x00, 0x00, 0x10, 0x40 };
	unsigned ch, range;
	uint16_t crc;

	memset(buf, 0, VTO_CAL_BYTES);
	put_u16(buf, 2, VTO_CAL_BYTES);
	buf[6] = VTO_CHANNELS;
	buf[7] = 0x55;
	put_u16(buf, 8, 0x12e0);
	for (ch = 0; ch < VTO_CHANNELS; ch++) {
		for (range = 0; range < VTO_CAL_RANGES; range++) {
			unsigned idx = ch * VTO_CAL_RANGES + range;

			put_bytes(buf, 0x0a + idx * 4, def_coef, 4);
			put_bytes(buf, 0x0ea + idx * 4, def_gain, 4);
			put_bytes(buf, 0x21a + idx * 4, def_zero, 4);
		}
	}
	put_bytes(buf, 0x0a + 10 * 4, ch1_1v_coef, 4);
	put_bytes(buf, 0x0a + 11 * 4, ch1_2v_coef, 4);
	put_bytes(buf, 0x0a + 12 * 4, ch1_5v_coef, 4);
	put_bytes(buf, 0x0ea + 10 * 4, ch1_1v_gain, 4);
	put_bytes(buf, 0x0ea + 11 * 4, ch1_2v_gain, 4);
	put_bytes(buf, 0x0ea + 12 * 4, ch1_5v_gain, 4);
	put_bytes(buf, 0x21a + 10 * 4, ch1_1v_zero, 4);
	put_bytes(buf, 0x21a + 11 * 4, ch1_2v_zero, 4);
	put_bytes(buf, 0x21a + 12 * 4, ch1_5v_zero, 4);
	crc = crc16_modbus(buf + 2, VTO_CAL_BYTES - 2);
	put_u16(buf, 0, crc);
}

int main(void)
{
	uint8_t *buf;
	struct vto_frame_info info;
	int vdivs[4];
	int coup[4];
	uint32_t trig[4];
	static const int16_t slot0[] = { 55, -55, 0, 12 };

	expect_int("frame bytes", VTO_FRAME_BYTES, 2012160);
	expect_int("wave offset", VTO_WAVE_OFFSET, 1192960);
	expect_int("channel count", channel_count(0x08c7), 4);

	expect_near("55 px x10", vto_sample_to_volts(55, 1.0, 10.0), 10.0);
	expect_near("55 px x1", vto_sample_to_volts(55, 1.0, 1.0), 1.0);
	expect_near("neg 2V", vto_sample_to_volts(-110, 2.0, 10.0), -40.0);
	expect_near("12 counts x1", vto_sample_to_volts(12, 1.0, 1.0), 12.0 / 55.0);
	expect_near("12 counts x10", vto_sample_to_volts(12, 1.0, 10.0), 120.0 / 55.0);

	expect_int("shift 1V DC", vto_shift_byte(VTO_VDIV_1, VTO_COUP_DC, 1), 0xe0);
	expect_int("shift 2V DC", vto_shift_byte(VTO_VDIV_2, VTO_COUP_DC, 1), 0xe4);
	expect_int("shift 5V DC", vto_shift_byte(VTO_VDIV_5, VTO_COUP_DC, 1), 0xec);
	expect_int("shift off", vto_shift_byte(VTO_VDIV_1, VTO_COUP_DC, 0), 0xe2);
	expect_int("shift AC", vto_shift_byte(VTO_VDIV_1, VTO_COUP_AC, 1), 0xc0);
	expect_int("shift GND", vto_shift_byte(VTO_VDIV_1, VTO_COUP_GND, 1), 0xc0);

	vdivs[0] = vdivs[1] = vdivs[2] = vdivs[3] = VTO_VDIV_5;
	expect_int("adc all 5V", vto_adc_2a(vdivs), 0x3333);
	vdivs[0] = VTO_VDIV_1;
	expect_int("adc ch1 1V", vto_adc_2a(vdivs), 0x3331);
	vdivs[0] = VTO_VDIV_2;
	expect_int("adc ch1 2V", vto_adc_2a(vdivs), 0x3331);

	expect_int("offset 1V", vto_ch1_offset_hi(VTO_VDIV_1), 0x7b34);
	expect_int("offset 2V", vto_ch1_offset_hi(VTO_VDIV_2), 0x769a);
	expect_int("offset 5V", vto_ch1_offset_hi(VTO_VDIV_5), 0x68a1);
	expect_int("r12 1V", vto_ch1_r12_word0(VTO_VDIV_1), 0x091791cc);
	expect_int("r12 2V", vto_ch1_r12_word0(VTO_VDIV_2), 0x090b913b);
	expect_int("r12 5V", vto_ch1_r12_word0(VTO_VDIV_5), 0x09079125);

	expect_int("r11 500k", vto_r11_for_depth(500000), 50000);
	expect_int("r11 1k", vto_r11_for_depth(1000), 50);
	expect_int("r11 100k", vto_r11_for_depth(100000), 5000);

	expect_int("delivered", vto_delivered_hz(250000000ull, 500000, 100000),
			50000000ull);

	expect_int("r240 update", vto_r240_pack(78, 0x55, 0), 0x804e5500);
	expect_int("r240 run", vto_r240_pack(66, 0x11, 1), 0x80421101);
	expect_int("r240 stop", vto_r240_pack(79, 0x11, 0) & 0xff, 0);
	expect_int("r240 single", vto_r240_pack(80, 0x11, 2) & 0xff, 2);

	vto_trigger_regs(trig, 3, 0, 0);
	expect_int("trig w0", trig[0], 0x0000f000);
	expect_int("trig w1", trig[1], 0x00003000);
	vto_trigger_regs(trig, 0, 1, 1);
	expect_int("trig fall w0", trig[0], 0x0000f001);
	expect_int("trig norm w1", trig[1], 0x00008000);

	coup[0] = coup[1] = coup[2] = coup[3] = VTO_COUP_DC;
	expect_int("r0 dc", vto_r0_with_gnd(VTO_R0_BASE, coup), VTO_R0_BASE);
	coup[0] = VTO_COUP_GND;
	expect_int("r0 ch1 gnd", vto_r0_with_gnd(VTO_R0_BASE, coup),
			VTO_R0_BASE | (1u << 21));

	buf = calloc(1, VTO_FRAME_BYTES);
	if (!buf)
		return 1;
	put_u16(buf, 0, 0x4e);
	put_u16(buf, 2, 0x08c7);
	put_u32(buf, 4, 4);
	put_u16(buf, 32, 16);
	{
		unsigned i;

		for (i = 0; i < 4; i++)
			put_u16(buf, VTO_WAVE_OFFSET + i * 2, (unsigned)(uint16_t)slot0[i]);
	}
	expect_int("parse", vto_frame_parse(buf, VTO_FRAME_BYTES, &info), 0);
	expect_int("sync", info.sync, 0x4e);
	expect_int("n_ch", info.n_ch, 4);
	expect_int("wave_len", info.wave_len, 4);
	expect_int("wave valid", info.wave_valid, 1);
	expect_int("counter", info.frame_counter, 16);
	expect_int("s0", vto_frame_sample(buf, 0, 0), 55);
	expect_int("s1", vto_frame_sample(buf, 0, 1), -55);
	expect_int("s3", vto_frame_sample(buf, 0, 3), 12);
	expect_int("short", vto_frame_parse(buf, 10, &info), -1);
	put_u32(buf, 4, VTO_MAX_SAMPLES + 1);
	expect_int("too long", vto_frame_parse(buf, VTO_FRAME_BYTES, &info), -1);

	/* Small capture depths still live in the fixed-size frame. */
	put_u32(buf, 4, 2500);
	expect_int("parse 2.5k", vto_frame_parse(buf, VTO_FRAME_BYTES, &info), 0);
	expect_int("wave 2.5k", info.wave_len, 2500);
	put_u16(buf, VTO_WAVE_OFFSET + 2499 * 2, 0x1234);
	{
		int16_t sample = 0;

		expect_int("read last 2.5k",
			vto_frame_read_sample(buf, VTO_FRAME_BYTES, 0, 2499,
				info.wave_len, &sample), 0);
		expect_int("last 2.5k", sample, 0x1234);
		expect_int("past 2.5k",
			vto_frame_read_sample(buf, VTO_FRAME_BYTES, 0, 2500,
				info.wave_len, &sample), -1);
		expect_int("bad slot",
			vto_frame_read_sample(buf, VTO_FRAME_BYTES, 4, 0,
				info.wave_len, &sample), -1);
		expect_int("short buf",
			vto_frame_read_sample(buf, 64, 0, 0,
				info.wave_len, &sample), -1);
	}
	put_u32(buf, 4, 5000);
	expect_int("parse 5k", vto_frame_parse(buf, VTO_FRAME_BYTES, &info), 0);
	put_u32(buf, 4, 25000);
	expect_int("parse 25k", vto_frame_parse(buf, VTO_FRAME_BYTES, &info), 0);
	free(buf);

	expect_int("vdiv count", vto_vdiv_count(), VTO_VDIV_COUNT);
	expect_int("shift 5mV", vto_shift_byte(VTO_VDIV_5MV, VTO_COUP_DC, 1), 0xe0);
	expect_int("shift 50mV", vto_shift_byte(VTO_VDIV_50MV, VTO_COUP_DC, 1), 0xe8);
	expect_int("shift 100mV", vto_shift_byte(VTO_VDIV_100MV, VTO_COUP_DC, 1), 0xec);
	expect_int("shift 200mV", vto_shift_byte(VTO_VDIV_200MV, VTO_COUP_DC, 1), 0xec);
	expect_int("shift 500mV", vto_shift_byte(VTO_VDIV_500MV, VTO_COUP_DC, 1), 0xe0);
	expect_int("shift 10V", vto_shift_byte(VTO_VDIV_10, VTO_COUP_DC, 1), 0xec);
	expect_int("pulse low", vto_relay_pulse_byte(VTO_VDIV_200MV), 0x40);
	expect_int("pulse high", vto_relay_pulse_byte(VTO_VDIV_500MV), 0x80);
	expect_int("same group", vto_vdiv_relay_cross(VTO_VDIV_1, VTO_VDIV_5), 0);
	expect_int("1V to 2V", vto_vdiv_relay_cross(VTO_VDIV_1, VTO_VDIV_2), 0);
	expect_int("cross up", vto_vdiv_relay_cross(VTO_VDIV_200MV, VTO_VDIV_500MV), 1);
	expect_int("cross down", vto_vdiv_relay_cross(VTO_VDIV_10, VTO_VDIV_5MV), 1);
	expect_int("no cross same", vto_vdiv_relay_cross(VTO_VDIV_5MV, VTO_VDIV_5MV), 0);
	expect_near("5mV volts", vto_vdiv_volts(VTO_VDIV_5MV), 0.005);
	expect_near("10V volts", vto_vdiv_volts(VTO_VDIV_10), 10.0);

	vdivs[0] = VTO_VDIV_5MV;
	vdivs[1] = vdivs[2] = vdivs[3] = VTO_VDIV_5;
	expect_int("adc ch1 5mV", vto_adc_2a(vdivs), 0x3335);
	vdivs[0] = VTO_VDIV_10MV;
	expect_int("adc ch1 10mV", vto_adc_2a(vdivs), 0x3333);
	vdivs[0] = VTO_VDIV_10;
	expect_int("adc ch1 10V", vto_adc_2a(vdivs), 0x3331);
	vdivs[0] = VTO_VDIV_500MV;
	expect_int("adc ch1 500mV", vto_adc_2a(vdivs), 0x3333);

	{
		unsigned i;
		int def = vto_timebase_find(200, 1000000);
		const struct vto_tb_step *slow50, *slow100, *fast1;

		expect_int("tb count", vto_timebase_count(), 14);
		expect_int("default tb", def >= 0, 1);
		expect_int("default r7", vto_timebase_get(def)->r7, 1);
		expect_int("default depth", vto_timebase_get(def)->depth, 500000);
		for (i = 0; i < vto_timebase_count(); i++) {
			const struct vto_tb_step *s = vto_timebase_get(i);
			unsigned long long left, right;

			left = (unsigned long long)s->r7 * s->depth * s->den;
			right = 2500000000ull * s->num;
			expect_int("r7 formula", (long long)(left == right), 1);
		}
		slow50 = vto_timebase_get(vto_timebase_find(50, 1000));
		slow100 = vto_timebase_get(vto_timebase_find(100, 1000));
		fast1 = vto_timebase_get(vto_timebase_find(1, 1000000));
		expect_int("50ms r7", slow50->r7, 250);
		expect_int("50ms depth", slow50->depth, 500000);
		expect_int("100ms r7", slow100->r7, 500);
		expect_int("100ms depth", slow100->depth, 500000);
		expect_int("1us r7", fast1->r7, 1);
		expect_int("1us depth", fast1->depth, 2500);
		expect_int("20us depth",
			vto_timebase_get(vto_timebase_find(20, 1000000))->depth, 50000);
		expect_int("10us depth",
			vto_timebase_get(vto_timebase_find(10, 1000000))->depth, 25000);
		expect_int("2us depth",
			vto_timebase_get(vto_timebase_find(2, 1000000))->depth, 5000);
		expect_int("50us r7",
			vto_timebase_get(vto_timebase_find(50, 1000000))->r7, 5);
		expect_int("50us depth",
			vto_timebase_get(vto_timebase_find(50, 1000000))->depth, 25000);
		expect_int("100us r7",
			vto_timebase_get(vto_timebase_find(100, 1000000))->r7, 5);
		expect_int("100us depth",
			vto_timebase_get(vto_timebase_find(100, 1000000))->depth, 50000);
		expect_int("delivered 50ms",
			vto_delivered_hz(250000000ull / 250u, 500000, 100000),
			200000ull);
		expect_int("delivered 100ms",
			vto_delivered_hz(250000000ull / 500u, 500000, 100000),
			100000ull);
	}

	{
		uint8_t *calbuf;
		struct vto_cal cal, fresh;
		int ok = 0;

		calbuf = calloc(1, VTO_CAL_BYTES);
		if (!calbuf)
			return 1;
		build_cal_block(calbuf);
		vto_cal_init_defaults(&cal);
		expect_int("cal parse", vto_cal_parse(&cal, calbuf, VTO_CAL_BYTES,
				VTO_CAL_FACTORY), 1);
		expect_int("cal source", cal.source, VTO_CAL_FACTORY);
		expect_int("eeprom 1V dac", vto_cal_r164(&cal, 0, VTO_VDIV_1, &ok),
			0x7b34);
		expect_int("eeprom 1V ok", ok, 1);
		expect_int("eeprom 2V dac", vto_cal_r164(&cal, 0, VTO_VDIV_2, &ok),
			0x769a);
		expect_int("eeprom 5V dac", vto_cal_r164(&cal, 0, VTO_VDIV_5, &ok),
			0x68a1);
		expect_near("eeprom 1V gain", vto_cal_gain(&cal, 0, VTO_VDIV_1, &ok),
			2.2683544158935547);
		expect_near("eeprom 2V gain", vto_cal_gain(&cal, 0, VTO_VDIV_2, &ok),
			2.2569737434387207);
		expect_near("eeprom 5V gain", vto_cal_gain(&cal, 0, VTO_VDIV_5, &ok),
			2.2550442218780518);
		expect_int("gain ok", ok, 1);
		calbuf[0x32] ^= 0xff;
		expect_int("bad crc", vto_cal_parse(&fresh, calbuf, VTO_CAL_BYTES,
				VTO_CAL_USER), 0);
		expect_int("short cal", vto_cal_parse(&fresh, calbuf, 100,
				VTO_CAL_FACTORY), 0);
		vto_cal_init_defaults(&fresh);
		expect_int("default 1V", vto_cal_r164(&fresh, 0, VTO_VDIV_1, &ok),
			0x7b34);
		expect_int("default 2V", vto_cal_r164(&fresh, 0, VTO_VDIV_2, &ok),
			0x769a);
		expect_int("default 5V", vto_cal_r164(&fresh, 0, VTO_VDIV_5, &ok),
			0x68a1);
		expect_int("default 10V missing",
			vto_cal_r164(&fresh, 0, VTO_VDIV_10, &ok), 0);
		expect_int("default 10V ok", ok, 0);
		free(calbuf);
	}

	if (g_failed) {
		fprintf(stderr, "%d failure(s)\n", g_failed);
		return 1;
	}
	printf("frame tests ok\n");
	return 0;
}
