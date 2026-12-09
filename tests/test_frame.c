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
	free(buf);

	if (g_failed) {
		fprintf(stderr, "%d failure(s)\n", g_failed);
		return 1;
	}
	printf("frame tests ok\n");
	return 0;
}
