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

static void put_f32(uint8_t *p, unsigned off, float v)
{
	union {
		uint32_t u;
		float f;
	} x;

	x.f = v;
	put_u32(p, off, x.u);
}

static void seal_cal(uint8_t *buf)
{
	put_u16(buf, 0, crc16_modbus(buf + 2, VTO_CAL_BYTES - 2));
}

static void set_ch1_cell(uint8_t *buf, unsigned range, float zero, float coef,
		float gain)
{
	put_f32(buf, 0x0a + range * 4, coef);
	put_f32(buf, 0x0ea + range * 4, gain);
	put_f32(buf, 0x21a + range * 4, zero);
	seal_cal(buf);
}

static void build_flat_block(uint8_t *buf)
{
	unsigned ch, range;
	uint16_t crc;

	memset(buf, 0, VTO_CAL_BYTES);
	put_u16(buf, 2, VTO_CAL_BYTES);
	buf[6] = VTO_CHANNELS;
	buf[7] = 0x55;
	for (ch = 0; ch < VTO_CHANNELS; ch++) {
		for (range = 0; range < VTO_CAL_RANGES; range++) {
			unsigned idx = ch * VTO_CAL_RANGES + range;

			put_f32(buf, 0x0a + idx * 4, -1.0f);
			put_f32(buf, 0x0ea + idx * 4, 2.25f);
			put_f32(buf, 0x21a + idx * 4, 32768.0f);
		}
	}
	crc = crc16_modbus(buf + 2, VTO_CAL_BYTES - 2);
	put_u16(buf, 0, crc);
}

static uint8_t *read_all(const char *path, size_t *len)
{
	FILE *fp;
	uint8_t *buf;
	long n;

	fp = fopen(path, "rb");
	if (!fp)
		return NULL;
	if (fseek(fp, 0, SEEK_END) != 0) {
		fclose(fp);
		return NULL;
	}
	n = ftell(fp);
	if (n < 0) {
		fclose(fp);
		return NULL;
	}
	rewind(fp);
	buf = malloc((size_t)n);
	if (!buf) {
		fclose(fp);
		return NULL;
	}
	if (fread(buf, 1, (size_t)n, fp) != (size_t)n) {
		free(buf);
		fclose(fp);
		return NULL;
	}
	fclose(fp);
	*len = (size_t)n;
	return buf;
}

static void apply_capture(const char *path, struct vto_battery *st,
		int *saw_61)
{
	uint8_t *blob;
	size_t len, off;

	blob = read_all(path, &len);
	if (!blob) {
		fprintf(stderr, "FAIL missing capture %s\n", path);
		g_failed++;
		return;
	}
	vto_battery_clear(st);
	if (saw_61)
		*saw_61 = 0;
	off = 0;
	while (off + 12 + VTO_EP4_BYTES <= len) {
		const uint8_t *pkt = blob + off + 12;

		if (vto_ep4_apply(pkt, VTO_EP4_BYTES, st) && saw_61 &&
				st->have_level && st->level == 61)
			*saw_61 = 1;
		off += 12 + VTO_EP4_BYTES;
	}
	free(blob);
}

static void put_mcu_sum(uint8_t *pkt, unsigned n)
{
	pkt[n - 1] = vto_mcu_sum8(pkt, n - 1);
}

static void fill_agpf(uint8_t *pkt, unsigned len_off, unsigned data_off,
		const uint8_t *payload, unsigned plen)
{
	memset(pkt, 0, VTO_EP4_BYTES);
	pkt[0] = 'A';
	pkt[1] = 'G';
	pkt[2] = 'P';
	pkt[3] = 'F';
	put_u32(pkt, len_off, plen);
	memcpy(pkt + data_off, payload, plen);
}

static void test_battery(void)
{
	uint8_t poll[8];
	uint8_t pkt[VTO_EP4_BYTES];
	uint8_t payload[16];
	struct vto_battery st;
	int saw_61;

	expect_int("charge poll len", (int)vto_mcu_charge_poll(poll, sizeof(poll)), 5);
	expect_int("charge poll0", poll[0], 0xaa);
	expect_int("charge poll cmd", poll[3], 0x1d);
	expect_int("charge poll sum", poll[4], 0xcb);
	expect_int("battery poll len", (int)vto_mcu_battery_poll(poll, sizeof(poll)), 6);
	expect_int("battery poll cmd", poll[2], 0x51);
	expect_int("battery poll sum", poll[5], 0xd5);
	expect_int("poweroff detect",
		vto_mcu_is_poweroff((const uint8_t *)"\xaa\x03\x01\x1b\xc9", 5), 1);
	expect_int("charge poll is not poweroff",
		vto_mcu_is_poweroff((const uint8_t *)"\xaa\x03\x01\x1d\xcb", 5), 0);
	expect_int("charging 0", vto_battery_charging(0), 0);
	expect_int("charging 1", vto_battery_charging(1), 1);
	expect_int("charging 2", vto_battery_charging(2), 1);
	expect_int("charging 3", vto_battery_charging(3), 0);
	expect_int("level max", vto_battery_level_from_pair(60, 66), 66);
	expect_int("level ff", vto_battery_level_from_pair(0xff, 0xff), 110);
	expect_int("level 110", vto_battery_level_from_pair(110, 10), 110);

	apply_capture("tests/fixtures/ep4/probe.bin", &st, NULL);
	expect_int("probe level", st.level, 66);
	expect_int("probe charge", st.charge, 0);
	expect_int("probe charging", st.charging, 0);
	expect_int("probe present", st.present, 1);

	apply_capture("tests/fixtures/ep4/probe2.bin", &st, NULL);
	expect_int("probe2 level", st.level, 65);
	expect_int("probe2 charge", st.charge, 0);

	apply_capture("tests/fixtures/ep4/probe1v.bin", &st, NULL);
	expect_int("probe1v level", st.level, 61);
	expect_int("probe1v charge", st.charge, 0);

	apply_capture("tests/fixtures/ep4/probe1v_b.bin", &st, &saw_61);
	expect_int("probe1v_b saw 61", saw_61, 1);
	expect_int("probe1v_b level", st.level, 60);
	expect_int("probe1v_b charge", st.charge, 0);
	expect_int("probe1v_b charging", st.charging, 0);

	/* Early AA 03 02 1A C6 fails the sum and must not become charge. */
	vto_battery_clear(&st);
	payload[0] = 0xaa;
	payload[1] = 0x03;
	payload[2] = 0x02;
	payload[3] = 0x1a;
	payload[4] = 0xc6;
	fill_agpf(pkt, 64, 68, payload, 5);
	expect_int("bad early checksum ignored", vto_ep4_apply(pkt, sizeof(pkt), &st), 0);
	expect_int("bad early no charge", st.have_charge, 0);

	payload[0] = 0xaa;
	payload[1] = 0x03;
	payload[2] = 0x02;
	payload[3] = 0x01;
	put_mcu_sum(payload, 5);
	payload[5] = 0xaa;
	payload[6] = 0x04;
	payload[7] = 0x52;
	payload[8] = 0x2a;
	payload[9] = 0x28;
	put_mcu_sum(payload + 5, 6);
	fill_agpf(pkt, 64, 68, payload, 11);
	vto_battery_clear(&st);
	expect_int("charging packet", vto_ep4_apply(pkt, sizeof(pkt), &st), 1);
	expect_int("charging level max", st.level, 42);
	expect_int("charging flag", st.charging, 1);

	payload[3] = 0x03;
	put_mcu_sum(payload, 5);
	fill_agpf(pkt, 64, 68, payload, 11);
	vto_battery_clear(&st);
	vto_ep4_apply(pkt, sizeof(pkt), &st);
	expect_int("charge 3 is not charging", st.charging, 0);

	payload[8] = 0xff;
	payload[9] = 0xff;
	put_mcu_sum(payload + 5, 6);
	fill_agpf(pkt, 64, 68, payload, 11);
	vto_battery_clear(&st);
	vto_ep4_apply(pkt, sizeof(pkt), &st);
	expect_int("no battery level", st.level, 110);
	expect_int("no battery hidden", st.present, 0);

	payload[10] ^= 0xff;
	fill_agpf(pkt, 64, 68, payload, 11);
	vto_battery_clear(&st);
	/* Charge reply is still valid; the battery frame must be ignored. */
	expect_int("bad battery checksum still sees charge",
		vto_ep4_apply(pkt, sizeof(pkt), &st), 1);
	expect_int("bad battery no level", st.have_level, 0);
	expect_int("bad battery kept charge", st.have_charge, 1);

	payload[8] = 0x37;
	payload[9] = 0x37;
	put_mcu_sum(payload + 5, 6);
	payload[3] = 0x00;
	put_mcu_sum(payload, 5);
	fill_agpf(pkt, 128, 132, payload, 11);
	vto_battery_clear(&st);
	expect_int("vto fallback", vto_ep4_apply(pkt, sizeof(pkt), &st), 1);
	expect_int("vto fallback level", st.level, 55);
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
	expect_int("r12 centered 1V", vto_ch1_r12_centered(VTO_VDIV_1), 0x0917ffcc);
	expect_int("r12 centered 2V", vto_ch1_r12_centered(VTO_VDIV_2), 0x090bff3b);
	expect_int("r12 centered 5V", vto_ch1_r12_centered(VTO_VDIV_5), 0x0907ff25);
	expect_int("r12 centered 10V", vto_ch1_r12_centered(VTO_VDIV_10), 0x0917ffcc);
	expect_int("r164 slope 1V", vto_r164_per_adc(VTO_VDIV_1), 9);
	expect_int("r164 slope 2V", vto_r164_per_adc(VTO_VDIV_2), 18);
	expect_int("r164 slope 5V", vto_r164_per_adc(VTO_VDIV_5), 52);
	expect_int("r164 slope 10V", vto_r164_per_adc(VTO_VDIV_10), 105);
	expect_int("r164 midscale", vto_r164_for_midscale(0x7b34, 96.0, VTO_VDIV_1),
			0x7b34 + 96 * 9);
	expect_int("r164 midscale 2V", vto_r164_for_midscale(0x769a, 110.0, VTO_VDIV_2),
			0x769a + 110 * 18);
	expect_int("r164 midscale 5V", vto_r164_for_midscale(0x68a1, 102.0, VTO_VDIV_5),
			0x68a1 + 102 * 52);

	expect_int("r11 500k", vto_r11_for_depth(500000), 50000);
	expect_int("r11 1k", vto_r11_for_depth(1000), 50);
	expect_int("r11 100k", vto_r11_for_depth(100000), 5000);

	expect_int("delivered", vto_delivered_hz(250000000ull, 500000, 100000),
			50000000ull);

	expect_int("r240 update", vto_r240_pack(78, 0x55, 0), 0x804e5500);
	expect_int("r240 run", vto_r240_pack(66, 0x11, 1), 0x80421101);
	expect_int("r240 stop", vto_r240_pack(79, 0x11, 0) & 0xff, 0);
	expect_int("r240 single", vto_r240_pack(80, 0x11, 2) & 0xff, 2);
	/*
	 * Warm reopen stops with the counter just before the replay's
	 * first R240 (3). 2,012,160 is one EP6 frame, and it is also
	 * 5 * 402432, so that product is aligned. The old drain cap of
	 * 40 * 65536 is not.
	 */
	expect_int("warm stop word", vto_r240_pack(VTO_WARM_STOP_COUNTER, 0x11, 0),
			0x80021100);
	expect_int("warm stop before replay", VTO_WARM_STOP_COUNTER, 2);
	expect_int("one frame aligned", vto_ep6_on_frame(VTO_FRAME_BYTES), 1);
	expect_int("empty aligned", vto_ep6_on_frame(0), 1);
	expect_int("five by 402432 is one frame",
			vto_ep6_on_frame(5u * 402432u), 1);
	expect_int("old 40x64K cap", vto_ep6_on_frame(40u * 65536u), 0);
	expect_int("mid frame", vto_ep6_on_frame(VTO_FRAME_BYTES + 512u), 0);
	expect_int("two frames", vto_ep6_on_frame(2u * VTO_FRAME_BYTES), 1);
	expect_int("settle clean", vto_settle_drop_count(0, 0), 0);
	expect_int("settle pre-run vdiv", vto_settle_drop_count(1, 0), 0);
	expect_int("settle mid-run idle", vto_settle_drop_count(0, 1), 0);
	expect_int("settle mid-run dirty", vto_settle_drop_count(1, 1), 5);
	{
		int stale = 0;
		int learned = 0;

		expect_int("500k keeps 100000",
			vto_keep_wave_len(100000, 500000, 0, 0, &stale, &learned), 1);
		expect_int("50k keeps depth/5",
			vto_keep_wave_len(10000, 50000, 100000, 0, &stale, &learned), 1);
		stale = 0;
		learned = 0;
		expect_int("short depth drops first leftover 100000",
			vto_keep_wave_len(100000, 50000, 100000, 0, &stale, &learned), 0);
		expect_int("short depth drops second leftover 100000",
			vto_keep_wave_len(100000, 50000, 100000, 0, &stale, &learned), 0);
		expect_int("short depth then keeps a unit that returns 100000",
			vto_keep_wave_len(100000, 50000, 100000, 0, &stale, &learned), 1);
		expect_int("learned short 100000", learned, 1);
		expect_int("learned unit keeps later 100000",
			vto_keep_wave_len(100000, 2500, 100000, 1, &stale, &learned), 1);
		expect_int("depth 20k keeps 1000",
			vto_keep_wave_len(1000, 20000, 0, 0, &stale, &learned), 1);
		expect_int("unknown length is kept",
			vto_keep_wave_len(12345, 50000, 0, 0, &stale, &learned), 1);
		learned = 0;
		stale = 0;
		expect_int("first short-depth 100000 is kept",
			vto_keep_wave_len(100000, 50000, 0, 0, &stale, &learned), 1);
		expect_int("first short-depth 100000 is learned", learned, 1);
	}
	/*
	 * Stop ends the replay's free-running Run. The next Run arms one
	 * frame; Auto and Normal have to send 0x11/1 again, Single 0x11/2.
	 * One wakeup reads all 31 pieces (30 * 65536 + 46080).
	 */
	expect_int("rearm auto", vto_next_arm_param(VTO_MODE_AUTO), 1);
	expect_int("rearm normal", vto_next_arm_param(VTO_MODE_NORM), 1);
	expect_int("rearm single", vto_next_arm_param(VTO_MODE_SINGLE), 2);
	expect_int("rearm other", vto_next_arm_param(3), -1);
	expect_int("rearm auto low byte",
			vto_r240_pack(81, 0x11, (unsigned)vto_next_arm_param(VTO_MODE_AUTO)) & 0xff,
			1);
	expect_int("ep6 piece count", VTO_EP6_PIECES, 31);
	expect_int("ep6 piece 0", vto_ep6_piece_len(0), 65536);
	expect_int("ep6 piece 29", vto_ep6_piece_len(29), 65536);
	expect_int("ep6 last piece", vto_ep6_piece_len(30), 46080);
	expect_int("ep6 piece past end", vto_ep6_piece_len(31), 0);
	expect_int("ep6 piece negative", vto_ep6_piece_len(-1), 0);
	{
		int p;
		unsigned sum = 0;

		for (p = 0; p < VTO_EP6_PIECES; p++)
			sum += (unsigned)vto_ep6_piece_len(p);
		expect_int("ep6 pieces sum to one frame", sum, VTO_FRAME_BYTES);
	}
	vto_trigger_regs(trig, 3, 0, 0);
	expect_int("init r48 source", (VTO_INIT_R48_W1 >> 12) & 7, 3);
	expect_int("init r48 auto", (VTO_INIT_R48_W1 >> 15) & 1, 0);
	expect_int("init r48 w1", trig[1], VTO_INIT_R48_W1);
	expect_int("init r55 ch4", VTO_INIT_R55_CH4, 0x2be52de5);

	/* 11 Dec 2026 Bursts 8/9: CH1, rising, Auto. Word 0 stays 0xf000. */
	vto_trigger_regs(trig, 0, 0, 0);
	expect_int("trig ch1 w0", trig[0], 0x0000f000);
	expect_int("trig ch1 auto w1", trig[1], 0);
	expect_int("trig w2", trig[2], 0);
	expect_int("trig w3", trig[3], 0);
	/* Source 3 is still bits 12-13. Slope does not land in word 0. */
	vto_trigger_regs(trig, 3, 0, 0);
	expect_int("trig w0", trig[0], 0x0000f000);
	expect_int("trig w1", trig[1], 0x00003000);
	/* Falling + Normal: bit 20 and bit 15, source 0. */
	vto_trigger_regs(trig, 0, 1, 1);
	expect_int("trig fall w0", trig[0], 0x0000f000);
	expect_int("trig fall norm w1", trig[1], 0x00108000);
	/* Either is slope 2 in bits 21:20. CH3 is source 2. */
	vto_trigger_regs(trig, 2, 2, 0);
	expect_int("trig either w0", trig[0], 0x0000f000);
	expect_int("trig either w1", trig[1], 0x00202000);
	/* CH4, falling, Normal. */
	vto_trigger_regs(trig, 3, 1, 1);
	expect_int("trig ch4 fall w0", trig[0], 0x0000f000);
	expect_int("trig ch4 fall w1", trig[1], 0x0010b000);

	/* Hysteresis pair: high half = low half - 0x200, clamped at 0. */
	expect_int("r55 4002", vto_r55_level_word(0x4002), 0x3e024002);
	expect_int("r55 2de5", vto_r55_level_word(0x2de5), 0x2be52de5);
	expect_int("r55 clamp 0", vto_r55_level_word(0), 0);
	expect_int("r55 clamp 200", vto_r55_level_word(0x0200), 0x00000200);
	expect_int("r55 clamp 1ff", vto_r55_level_word(0x01ff), 0x000001ff);
	expect_int("r55 just over", vto_r55_level_word(0x0201), 0x00010201);
	/*
	 * Probe-tip volts. Zero pixels is 0x5b4b. Probe 1 is the channel
	 * default, so 1.5 V at 1 V/div is 1.5 div (code 0x690b). Probe 10
	 * makes the same number a tip voltage: 0.15 div, code 0x5cab.
	 * One displayed division (10 V tip, probe 10, 1 V/div) is 25718.
	 */
	expect_int("level 0", vto_r55_level_code(0.0, 1.0, 10.0), 0x5b4b);
	expect_int("level bad vdiv", vto_r55_level_code(1.5, 0.0, 10.0), 0x5b4b);
	expect_int("level bad probe", vto_r55_level_code(1.5, 1.0, 0.0), 0x5b4b);
	expect_int("level 1.5 x10", vto_r55_level_code(1.5, 1.0, 10.0), 0x5cab);
	expect_int("level 1.5 x1", vto_r55_level_code(1.5, 1.0, 1.0), 0x690b);
	expect_int("level one div", vto_r55_level_code(10.0, 1.0, 10.0), 0x6476);
	expect_int("level 1.5 word", vto_r55_level_word(0x5cab), 0x5aab5cab);

	/* Vertical gain trim for 5 V and 10 V ranges (missing from R241 capture). */
	expect_near("scale 1V", vto_vdiv_scale(VTO_VDIV_1), 1.0);
	expect_near("scale 2V", vto_vdiv_scale(VTO_VDIV_2), 1.0);
	expect_near("scale 5V", vto_vdiv_scale(VTO_VDIV_5), 1.0);
	expect_near("scale 10V", vto_vdiv_scale(VTO_VDIV_10), 1.0);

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
	put_u16(buf, 12, (unsigned)(uint16_t)((0x80 << 8) | 0x40));
	expect_int("reparse adc", vto_frame_parse(buf, VTO_FRAME_BYTES, &info), 0);
	expect_int("adc min ch1", info.adc_min[0], 0x40 - 128);
	expect_int("adc max ch1", info.adc_max[0], 0x80 - 128);
	expect_int("adc max byte", info.adc_max_byte[0], 0x80);
	{
		double zero = 0.0;

		/* 26 Dec 2026 5 V/div: raw -3..38, header ADC 102..127. */
		expect_int("zero estimate", vto_adc_zero_estimate(102, 127, -3, 38, &zero), 1);
		expect_near("zero near 104", zero, 102.0 + 3.0 / (41.0 / 25.0));
		expect_int("r164 midscale from clip",
			vto_r164_for_midscale(0x68a1, zero, VTO_VDIV_5),
			0x68a1 + (int)(zero * 52.0 + 0.5));
	}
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
		const struct vto_vdiv_info *d10 = vto_vdiv_get(VTO_VDIV_10);
		const struct vto_vdiv_info *d5 = vto_vdiv_get(VTO_VDIV_5);
		const struct vto_vdiv_info *d200 = vto_vdiv_get(VTO_VDIV_200MV);

		expect_int("10V gain matches 5V", d10->gain_bits, d5->gain_bits);
		expect_int("10V nibble mirrors 200mV", d10->adc_nibble, d200->adc_nibble);
		expect_int("10V nibble is 1", d10->adc_nibble, 1);
		expect_int("10V relay high", d10->relay, 0x80);
		expect_int("10V shift", vto_shift_byte(VTO_VDIV_10, VTO_COUP_DC, 1), 0xec);
	}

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
		/* FPGA kept wave_len 100000. Samples stay at clock/5. */
		expect_int("short 20us",
			vto_delivered_hz(250000000ull, 50000, 100000),
			50000000ull);
		expect_int("short 10us",
			vto_delivered_hz(250000000ull, 25000, 100000),
			50000000ull);
		expect_int("short 2us",
			vto_delivered_hz(250000000ull, 5000, 100000),
			50000000ull);
		expect_int("short 1us",
			vto_delivered_hz(250000000ull, 2500, 100000),
			50000000ull);
		expect_int("short 50us",
			vto_delivered_hz(250000000ull / 5u, 25000, 100000),
			10000000ull);
		expect_int("short 100us",
			vto_delivered_hz(250000000ull / 5u, 50000, 100000),
			10000000ull);
		expect_int("20us when depth stuck",
			vto_delivered_hz(250000000ull, 50000, 10000),
			50000000ull);
	}

	{
		struct vto_reg_step steps[6];
		unsigned n, i, saw_r1;

		n = vto_depth_commit_steps(2500, 1, steps, 6);
		expect_int("commit count", n, 6);
		expect_int("commit R3", steps[0].reg, 3);
		expect_int("commit R3 val", steps[0].w[0], 2500);
		expect_int("commit R10", steps[1].reg, 10);
		expect_int("commit R10 val", steps[1].w[0], 0);
		expect_int("commit R4", steps[2].reg, 4);
		expect_int("commit R4 half", steps[2].w[0], 1250);
		expect_int("commit R4 post", steps[2].w[1], 1250);
		expect_int("commit R16", steps[3].reg, 16);
		expect_int("commit R11", steps[4].reg, 11);
		expect_int("commit R11 val", steps[4].w[0], 125);
		expect_int("commit R7 last", steps[5].reg, 7);
		expect_int("commit R7 val", steps[5].w[0], 1);
		expect_int("commit R7 pair", steps[5].w[1], 1);
		expect_int("commit R7 words", steps[5].nwords, 2);
		saw_r1 = 0;
		for (i = 0; i < n; i++) {
			if (steps[i].reg == 1)
				saw_r1 = 1;
		}
		expect_int("commit skips R1", saw_r1, 0);
		expect_int("commit short cap",
			vto_depth_commit_steps(2500, 1, steps, 5), 0);
		n = vto_depth_commit_steps(50000, 1, steps, 6);
		expect_int("20us still writes R7", steps[5].reg == 7 && n == 6, 1);
		expect_int("20us R7 is 1", steps[5].w[0], 1);
		expect_int("20us depth", steps[0].w[0], 50000);
		vto_depth_commit_steps(25000, 5, steps, 6);
		expect_int("50us R7 after depth", steps[5].w[0], 5);
		expect_int("50us depth", steps[0].w[0], 25000);
		vto_depth_commit_steps(500000, 250, steps, 6);
		expect_int("50ms R11 stays depth/10", steps[4].w[0], 50000);
		expect_int("50ms R7", steps[5].w[0], 250);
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
		expect_int("scale 1V", VTO_VDIV_1 + VTO_CAL_DRIVER_BASE, 10);
		expect_int("scale 2V", VTO_VDIV_2 + VTO_CAL_DRIVER_BASE, 11);
		expect_int("scale 10mV", VTO_VDIV_10MV + VTO_CAL_DRIVER_BASE, 4);
		expect_int("scale 50mV", VTO_VDIV_50MV + VTO_CAL_DRIVER_BASE, 6);
		expect_int("scale 200mV", VTO_VDIV_200MV + VTO_CAL_DRIVER_BASE, 8);
		expect_int("scale 500mV", VTO_VDIV_500MV + VTO_CAL_DRIVER_BASE, 9);
		expect_int("capture pos 1V",
			vto_cal_r164_pos(&cal, 0, VTO_VDIV_1, VTO_YPOS_CAPTURE, &ok),
			0x7cbd);
		expect_int("capture pos 2V",
			vto_cal_r164_pos(&cal, 0, VTO_VDIV_2, VTO_YPOS_CAPTURE, &ok),
			0x79b2);
		expect_int("pos 0 is not the capture",
			vto_cal_r164_pos(&cal, 0, VTO_VDIV_1, 0, &ok) == 0x7cbd, 0);
		expect_int("centre is not the capture",
			vto_cal_r164(&cal, 0, VTO_VDIV_1, &ok) == 0x7cbd, 0);
		expect_int("capture pos keeps ok", ok, 1);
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

	expect_int("find 200mV", vto_vdiv_find(200, 1000), VTO_VDIV_200MV);
	expect_int("find 200mV reduced", vto_vdiv_find(1, 5), VTO_VDIV_200MV);
	expect_int("find 500mV reduced", vto_vdiv_find(1, 2), VTO_VDIV_500MV);
	expect_int("find 50mV reduced", vto_vdiv_find(1, 20), VTO_VDIV_50MV);
	expect_int("find 10V", vto_vdiv_find(10, 1), VTO_VDIV_10);
	expect_int("find 3V", vto_vdiv_find(3, 1), -1);
	expect_near("200mV volts", vto_vdiv_volts(VTO_VDIV_200MV), 0.2);
	expect_near("500mV volts", vto_vdiv_volts(VTO_VDIV_500MV), 0.5);
	expect_near("50mV volts", vto_vdiv_volts(VTO_VDIV_50MV), 0.05);
	/* One division at 200 mV with the x10 probe is 2 V, not 1 V or 10 V. */
	expect_near("200mV div x10",
		vto_sample_to_volts(55, vto_vdiv_volts(VTO_VDIV_200MV), 10.0), 2.0);
	/* Live trace: sample -239 at 200 mV, probe 10, is -8.6909 V. */
	expect_near("200mV code -239",
		vto_sample_to_volts(-239, vto_vdiv_volts(VTO_VDIV_200MV), 10.0),
		-239.0 * 0.2 * 10.0 / 55.0);
	expect_near("500mV code 38",
		vto_sample_to_volts(38, vto_vdiv_volts(VTO_VDIV_500MV), 10.0),
		38.0 * 0.5 * 10.0 / 55.0);
	expect_int("1V r12 history", vto_ch1_r12_word0(VTO_VDIV_1), 0x091791cc);
	expect_int("live r12 1V", vto_ch1_r12_word(VTO_VDIV_1, 2.0f, 1), 0);
	expect_int("live r12 5V", vto_ch1_r12_word(VTO_VDIV_5, 2.25f, 1), 0);
	expect_int("live r12 200mV",
		vto_ch1_r12_word(VTO_VDIV_200MV, 2.2683544158935547f, 1), 0);
	expect_int("live r12 200mV other gain",
		vto_ch1_r12_word(VTO_VDIV_200MV, 2.25f, 1), 0);
	expect_int("live r12 10V", vto_ch1_r12_word(VTO_VDIV_10, 2.0f, 1), 0);
	expect_int("dac in range", vto_r164_in_range(0x7b34), 1);
	expect_int("dac 200mV capture", vto_r164_in_range(0x61b6), 1);
	expect_int("dac 500mV capture", vto_r164_in_range(0x7e42), 1);
	expect_int("dac zero rejected", vto_r164_in_range(0), 0);
	expect_int("dac ffff rejected", vto_r164_in_range(0xffff), 0);

	{
		uint8_t *factory_buf, *user_buf, *real_user;
		struct vto_cal factory, user, merged, real;
		int ok = 0;

		factory_buf = calloc(1, VTO_CAL_BYTES);
		user_buf = calloc(1, VTO_CAL_BYTES);
		real_user = calloc(1, VTO_CAL_BYTES);
		if (!factory_buf || !user_buf || !real_user)
			return 1;
		build_cal_block(factory_buf);
		/* CH1 200 mV is EEPROM scale 8 (driver index + 3). */
		set_ch1_cell(factory_buf, 8, 32100.0f, -2.5f, 2.3f);
		set_ch1_cell(factory_buf, 6, 32000.0f, -1.25f, 2.2f);
		set_ch1_cell(factory_buf, 9, 32200.0f, -5.0f, 2.4f);
		set_ch1_cell(factory_buf, 13, 31000.0f, -40.0f, 2.1f);
		expect_int("factory parse", vto_cal_parse(&factory, factory_buf,
				VTO_CAL_BYTES, VTO_CAL_FACTORY), 1);
		expect_int("slot 200mV", vto_cal_r164(&factory, 0, VTO_VDIV_200MV, &ok),
			31475);
		expect_int("slot 50mV", vto_cal_r164(&factory, 0, VTO_VDIV_50MV, &ok),
			31688);
		expect_int("slot 500mV", vto_cal_r164(&factory, 0, VTO_VDIV_500MV, &ok),
			30950);
		expect_int("slot 10V", vto_cal_r164(&factory, 0, VTO_VDIV_10, &ok),
			21000);
		expect_int("slots ok", ok, 1);
		{
			float g = vto_cal_gain(&factory, 0, VTO_VDIV_200MV, &ok);
			float d = g - 2.3f;

			if (d < 0.0f)
				d = -d;
			expect_int("200mV gain cell", d < 1e-5f, 1);
		}
		build_flat_block(user_buf);
		expect_int("flat parse", vto_cal_parse(&user, user_buf,
				VTO_CAL_BYTES, VTO_CAL_USER), 1);
		vto_cal_merge(&merged, &factory, &user);
		expect_int("flat user keeps factory", merged.source, VTO_CAL_FACTORY);
		expect_int("flat user 200mV",
			vto_cal_r164(&merged, 0, VTO_VDIV_200MV, &ok), 31475);
		expect_int("flat user 1V",
			vto_cal_r164(&merged, 0, VTO_VDIV_1, &ok), 0x7b34);
		memcpy(real_user, factory_buf, VTO_CAL_BYTES);
		set_ch1_cell(real_user, 8, 32100.0f, -8.0f, 2.3f);
		expect_int("real user parse", vto_cal_parse(&real, real_user,
				VTO_CAL_BYTES, VTO_CAL_USER), 1);
		vto_cal_merge(&merged, &factory, &real);
		expect_int("real user wins 200mV",
			vto_cal_r164(&merged, 0, VTO_VDIV_200MV, &ok), 30100);
		expect_int("real user keeps 1V",
			vto_cal_r164(&merged, 0, VTO_VDIV_1, &ok), 0x7b34);
		vto_cal_merge(&merged, NULL, &real);
		expect_int("user only", merged.source, VTO_CAL_USER);
		vto_cal_merge(&merged, &factory, NULL);
		expect_int("factory only 10V",
			vto_cal_r164(&merged, 0, VTO_VDIV_10, &ok), 21000);
		free(factory_buf);
		free(user_buf);
		free(real_user);
	}

	{
		static const struct {
			int idx;
			unsigned shift;
			unsigned nib;
		} live[] = {
			{ VTO_VDIV_10MV, 0xe0, 3 },
			{ VTO_VDIV_20MV, 0xe0, 1 },
			{ VTO_VDIV_50MV, 0xe8, 1 },
			{ VTO_VDIV_100MV, 0xec, 3 },
			{ VTO_VDIV_200MV, 0xec, 1 },
			{ VTO_VDIV_500MV, 0xe0, 3 },
			{ VTO_VDIV_1, 0xe0, 1 },
			{ VTO_VDIV_2, 0xe4, 1 },
			{ VTO_VDIV_5, 0xec, 3 },
			{ VTO_VDIV_10, 0xec, 1 },
		};
		static const uint16_t live_dac[] = {
			0x7e40, 0x7cbe, 0x7845, 0x7095,
			0x61b6, 0x7e42, 0x7cbd, 0x79b2,
		};
		unsigned i;
		uint32_t packed[2];

		for (i = 0; i < sizeof(live) / sizeof(live[0]); i++) {
			expect_int("live shift",
				vto_shift_byte(live[i].idx, VTO_COUP_DC, 1),
				live[i].shift);
			expect_int("live nibble",
				vto_vdiv_get(live[i].idx)->adc_nibble, live[i].nib);
		}
		for (i = 0; i < sizeof(live_dac) / sizeof(live_dac[0]); i++) {
			vto_r164_pack(live_dac[i], packed);
			expect_int("r164 word0", packed[0], 0x84488e71);
			expect_int("r164 ch1 lane", packed[1] >> 16, live_dac[i]);
			expect_int("r164 ch2 lane", packed[1] & 0xffff, 0x8187);
		}
		/* Capture word 0x7e407ab1 still has CH1 in the high half. */
		expect_int("capture ch1 lane", 0x7e407ab1u >> 16, 0x7e40);
	}

	{
		int from[4], to[4];
		uint8_t shift_from[4], shift_to[4];
		struct vto_io_step steps[16];
		unsigned n, i, saw_r12, saw_adc, saw_r164, saw_r241;
		uint32_t r241[3];

		for (i = 0; i < 4; i++) {
			from[i] = VTO_VDIV_100MV;
			to[i] = VTO_VDIV_100MV;
			shift_from[i] = vto_shift_byte(VTO_VDIV_100MV, VTO_COUP_DC, 1);
			shift_to[i] = shift_from[i];
		}
		from[0] = VTO_VDIV_200MV;
		to[0] = VTO_VDIV_500MV;
		shift_from[0] = vto_shift_byte(VTO_VDIV_200MV, VTO_COUP_DC, 1);
		shift_to[0] = vto_shift_byte(VTO_VDIV_500MV, VTO_COUP_DC, 1);
		n = vto_frontend_steps(from, to, shift_from, shift_to,
				0x7e42, 1, 0x10, 0, steps, 16);
		expect_int("cross step count", n, 11);
		expect_int("cross tiny cap",
			vto_frontend_steps(from, to, shift_from, shift_to,
				0x7e42, 1, 0x10, 0, steps, 4), 0);
		n = vto_frontend_steps(from, to, shift_from, shift_to,
				0x7e42, 1, 0x10, 0, steps, 16);
		expect_int("cross R164", steps[0].kind == VTO_STEP_FPGA &&
			steps[0].reg == 164, 1);
		expect_int("cross R164 ch1", steps[0].w[1] >> 16, 0x7e42);
		expect_int("cross R164 ch2", steps[0].w[1] & 0xffff, 0x8187);
		expect_int("cross open", steps[1].w[0], 0x8010220c);
		expect_int("cross pulse0", steps[2].raw[0], 0x80);
		expect_int("cross pulse1", steps[2].raw[1], 0x40);
		expect_int("cross pulse2", steps[2].raw[2], 0x40);
		expect_int("cross pulse3", steps[2].raw[3], 0x40);
		expect_int("cross relay wait", steps[3].kind == VTO_STEP_WAIT &&
			steps[3].aux == 3000, 1);
		expect_int("cross idle0", steps[4].raw[0], 0xe0);
		expect_int("cross idle1", steps[4].raw[1], 0xec);
		expect_int("cross adc", steps[5].kind == VTO_STEP_BYTES &&
			steps[5].aux == VTO_CMD_ADC, 1);
		expect_int("cross adc bytes",
			steps[5].raw[0] == 0x2a && steps[5].raw[1] == 0x33 &&
			steps[5].raw[2] == 0x33 && steps[5].raw[3] == 0, 1);
		expect_int("cross 220a", steps[6].w[0], 0x8011220a);
		expect_int("cross 220c", steps[7].w[0], 0x8012220c);
		expect_int("cross settle", steps[8].kind == VTO_STEP_WAIT &&
			steps[8].aux == 20000, 1);
		expect_int("cross R241", steps[9].reg, 241);
		expect_int("cross R241 w0", steps[9].w[0], 0x12);
		expect_int("cross R241 w1", steps[9].w[1], 0x0007);
		expect_int("cross R241 w2", steps[9].w[2], 0x000015f0);
		expect_int("cross refresh", steps[10].w[0], 0x80133300);
		saw_r12 = 0;
		for (i = 0; i < n; i++) {
			if (steps[i].reg == 12)
				saw_r12 = 1;
		}
		expect_int("cross skips R12", saw_r12, 0);

		/* 20 mV -> 50 mV: same nibble, no relay, still no R12. */
		for (i = 0; i < 4; i++) {
			from[i] = to[i] = VTO_VDIV_5;
			shift_from[i] = shift_to[i] =
				vto_shift_byte(VTO_VDIV_5, VTO_COUP_DC, 1);
		}
		from[0] = VTO_VDIV_20MV;
		to[0] = VTO_VDIV_50MV;
		shift_from[0] = vto_shift_byte(VTO_VDIV_20MV, VTO_COUP_DC, 1);
		shift_to[0] = vto_shift_byte(VTO_VDIV_50MV, VTO_COUP_DC, 1);
		n = vto_frontend_steps(from, to, shift_from, shift_to,
				0x7845, 1, 0x20, 0, steps, 16);
		saw_adc = 0;
		saw_r12 = 0;
		saw_r164 = 0;
		saw_r241 = 0;
		for (i = 0; i < n; i++) {
			if (steps[i].reg == 12)
				saw_r12 = 1;
			if (steps[i].kind == VTO_STEP_BYTES &&
					steps[i].aux == VTO_CMD_ADC)
				saw_adc = 1;
			if (steps[i].reg == 164)
				saw_r164 = 1;
			if (steps[i].reg == 241)
				saw_r241 = 1;
		}
		expect_int("same nibble skips ADC", saw_adc, 0);
		expect_int("50mV skips R12", saw_r12, 0);
		expect_int("50mV writes R164", saw_r164, 1);
		expect_int("50mV writes R241", saw_r241, 1);
		expect_int("50mV idle", shift_to[0], 0xe8);
		expect_int("r241 10mV", vto_r241_ch1(VTO_VDIV_10MV, r241), 1);
		expect_int("r241 10mV w1", r241[1], 0x016d);
		expect_int("r241 1V", vto_r241_ch1(VTO_VDIV_1, r241), 1);
		expect_int("r241 1V w0", r241[0], 0x12);
		expect_int("r241 1V w1", r241[1], 0x0004);
		expect_int("r241 2V w2",
			vto_r241_ch1(VTO_VDIV_2, r241) && r241[2] == 0x000019fc, 1);
		expect_int("r241 5V absent", vto_r241_ch1(VTO_VDIV_5, r241), 0);
		expect_int("r241 10V absent", vto_r241_ch1(VTO_VDIV_10, r241), 0);
		expect_int("r241 5mV absent", vto_r241_ch1(VTO_VDIV_5MV, r241), 0);
		expect_int("r241 ch1 1V", vto_r241_words(0, VTO_VDIV_1, r241), 1);
		expect_int("r241 ch1 1V select", r241[0], 0x12);
		expect_int("r241 ch2 5V", vto_r241_words(1, VTO_VDIV_5, r241), 1);
		expect_int("r241 ch2 5V select", r241[0], 0x22);
		expect_int("r241 ch2 5V w1", r241[1], 0x0002);
		expect_int("r241 ch3 5V", vto_r241_words(2, VTO_VDIV_5, r241), 1);
		expect_int("r241 ch3 5V select", r241[0], 0x42);
		expect_int("r241 ch3 5V not 100mV", r241[1] != 0x0024, 1);
		expect_int("r241 ch3 10V", vto_r241_words(2, VTO_VDIV_10, r241), 1);
		expect_int("r241 ch3 10V select", r241[0], 0x42);
		expect_int("r241 ch4 1V", vto_r241_words(3, VTO_VDIV_1, r241), 1);
		expect_int("r241 ch4 1V select", r241[0], 0x82);
		expect_int("r241 ch3 100mV", vto_r241_words(2, VTO_VDIV_100MV, r241), 1);
		expect_int("r241 ch3 100mV select", r241[0], 0x40);
		expect_int("r241 ch3 100mV w1", r241[1], 0x0024);

		/* 1 V is in the capture and still must not write R12. */
		to[0] = VTO_VDIV_1;
		shift_to[0] = vto_shift_byte(VTO_VDIV_1, VTO_COUP_DC, 1);
		n = vto_frontend_steps(from, to, shift_from, shift_to,
				0x7cbd, 1, 1, 0, steps, 16);
		saw_r12 = 0;
		for (i = 0; i < n; i++) {
			if (steps[i].reg == 12)
				saw_r12 = 1;
		}
		expect_int("1V live skips R12", saw_r12, 0);
		expect_int("no change",
			vto_frontend_steps(to, to, shift_to, shift_to,
				0, 0, 1, 0, steps, 16), 0);

		/* CH3 5 V -> 10 V keeps the 0xEC idle byte and moves nibble 3 to 1.
		 * R241 must follow CH3, not stay on the init 100 mV triple. */
		for (i = 0; i < 4; i++) {
			from[i] = (i == 0) ? VTO_VDIV_1 : VTO_VDIV_5;
			to[i] = from[i];
			shift_from[i] = vto_shift_byte(from[i], VTO_COUP_DC, 1);
			shift_to[i] = shift_from[i];
		}
		to[2] = VTO_VDIV_10;
		shift_to[2] = vto_shift_byte(VTO_VDIV_10, VTO_COUP_DC, 1);
		n = vto_frontend_steps(from, to, shift_from, shift_to,
				0, 0, 1, 0, steps, 16);
		saw_r241 = 0;
		saw_adc = 0;
		for (i = 0; i < n; i++) {
			if (steps[i].reg == 241) {
				saw_r241 = 1;
				expect_int("ch3 R241 select", steps[i].w[0], 0x42);
				expect_int("ch3 R241 w1", steps[i].w[1], 0x0002);
			}
			if (steps[i].kind == VTO_STEP_BYTES &&
					steps[i].aux == VTO_CMD_ADC) {
				saw_adc = 1;
				expect_int("ch3 adc hi", steps[i].raw[1], 0x31);
				expect_int("ch3 adc lo", steps[i].raw[2], 0x31);
			}
			if (steps[i].kind == VTO_STEP_BYTES &&
					steps[i].aux == VTO_CMD_SHIFT) {
				expect_int("ch3 shift ch1", steps[i].raw[0], 0xe0);
				expect_int("ch3 shift ch3", steps[i].raw[2], 0xec);
			}
		}
		expect_int("ch3 10V writes R241", saw_r241, 1);
		expect_int("ch3 10V writes ADC", saw_adc, 1);
		saw_r164 = 0;
		for (i = 0; i < n; i++) {
			if (steps[i].kind == VTO_STEP_BYTES &&
					steps[i].aux == VTO_CMD_SHIFT &&
					steps[i].raw[0] == 0x80 &&
					steps[i].raw[2] == 0x80)
				saw_r164 = 1;
		}
		expect_int("ch3 5V to 10V skips relay", saw_r164, 0);

		/* Startup must pulse CH2-CH4 into the high group even when the
		 * software range already matches the init 5 V assumption.
		 * Init left those relays in the low group (pulse 80 40 40 40). */
		for (i = 0; i < 4; i++) {
			from[i] = to[i] = (i == 0) ? VTO_VDIV_1 : VTO_VDIV_5;
			shift_from[i] = shift_to[i] =
				vto_shift_byte(to[i], VTO_COUP_DC, i == 2);
		}
		n = vto_frontend_steps(from, to, shift_from, shift_to,
				0, 0, 1, 1, steps, 16);
		expect_int("startup latch emits steps", n > 0, 1);
		expect_int("startup pulse", steps[1].kind == VTO_STEP_BYTES &&
			steps[1].aux == VTO_CMD_SHIFT, 1);
		expect_int("startup pulse ch1", steps[1].raw[0], 0x80);
		expect_int("startup pulse ch2", steps[1].raw[1], 0x80);
		expect_int("startup pulse ch3", steps[1].raw[2], 0x80);
		expect_int("startup pulse ch4", steps[1].raw[3], 0x80);
		expect_int("startup wait", steps[2].kind == VTO_STEP_WAIT &&
			steps[2].aux == 3000, 1);

		to[2] = VTO_VDIV_10;
		shift_to[2] = vto_shift_byte(VTO_VDIV_10, VTO_COUP_DC, 1);
		n = vto_frontend_steps(from, to, shift_from, shift_to,
				0, 0, 1, 1, steps, 16);
		expect_int("startup 10V pulse ch3", steps[1].raw[2], 0x80);
		expect_int("startup 10V pulse ch4", steps[1].raw[3], 0x80);
		expect_int("ch3 sample scale",
			vto_sample_to_volts(55, 10.0, 1.0) > 9.9 &&
			vto_sample_to_volts(55, 10.0, 1.0) < 10.1, 1);
	}

	{
		uint8_t shift[4];
		struct vto_io_step steps[12];
		unsigned n, i;

		for (i = 0; i < 4; i++)
			shift[i] = vto_shift_byte(i == 0 ? VTO_VDIV_1 : VTO_VDIV_5,
					VTO_COUP_DC, 1);
		n = vto_r164_latch_steps(0x7bb4, shift, 0x20, steps, 12);
		expect_int("latch step count", n, 8);
		expect_int("latch R164", steps[0].reg, 164);
		expect_int("latch R164 ch1", steps[0].w[1] >> 16, 0x7bb4);
		expect_int("latch R164 ch2", steps[0].w[1] & 0xffff, 0x8187);
		expect_int("latch open", steps[1].w[0], 0x8020220c);
		expect_int("latch shift", steps[2].raw[0], 0xe0);
		expect_int("latch 220a", steps[3].w[0], 0x8021220a);
		expect_int("latch 220c", steps[4].w[0], 0x8022220c);
		expect_int("latch wait", steps[5].kind == VTO_STEP_WAIT &&
			steps[5].aux == 20000, 1);
		expect_int("latch R22", steps[6].reg, 22);
		expect_int("latch update", steps[7].w[0], 0x80235500);
		expect_int("latch rejects bare range",
			vto_r164_latch_steps(0x1000, shift, 0x20, steps, 12), 0);
	}

	{
		int enabled[4];

		enabled[0] = enabled[1] = enabled[2] = enabled[3] = 1;
		expect_int("slot ch3 4ch", vto_wave_slot(enabled, 4, 2), 2);
		enabled[0] = 0;
		enabled[1] = 0;
		enabled[2] = 1;
		enabled[3] = 0;
		expect_int("slot ch3 alone 4ch", vto_wave_slot(enabled, 4, 2), 2);
		expect_int("slot ch3 alone packed", vto_wave_slot(enabled, 1, 2), 0);
		enabled[0] = 1;
		enabled[2] = 1;
		expect_int("slot ch1 packed", vto_wave_slot(enabled, 2, 0), 0);
		expect_int("slot ch3 packed", vto_wave_slot(enabled, 2, 2), 1);
		expect_int("slot ch3 fixed", vto_wave_slot(enabled, 4, 2), 2);
		expect_int("slot ch2 off", vto_wave_slot(enabled, 4, 1), -1);
		/* 60.89 V at 5 V/div and probe 1 is about 670 counts.
		 * The same reading divided by a 10x probe is about 67 counts. */
		expect_near("ch3 5V x1 counts",
			vto_sample_to_volts(670, 5.0, 1.0), 670.0 * 5.0 / 55.0);
		expect_near("ch3 5V if probe 10",
			vto_sample_to_volts(67, 5.0, 1.0), 67.0 * 5.0 / 55.0);
	}

	{
		int16_t samples[128];
		uint32_t i;

		/* A load step: low plateau, then a higher plateau. That is a
		 * real waveform, not a reason to drop the frame. */
		for (i = 0; i < 128; i++)
			samples[i] = (i < 64) ? 40 : 80;
		expect_int("legitimate level change detected",
			vto_samples_have_level_step(samples, 128), 1);
		expect_int("legitimate level change is kept",
			vto_drop_level_step(0, 1), 0);
		expect_int("settling frame with a level step may drop",
			vto_drop_level_step(1, 1), 1);
		expect_int("steady frame is not a level step",
			vto_samples_have_level_step(samples, 0), 0);
		for (i = 0; i < 128; i++)
			samples[i] = 55;
		expect_int("steady high level is not a step",
			vto_samples_have_level_step(samples, 128), 0);
	}

	test_battery();

	if (g_failed) {
		fprintf(stderr, "%d failure(s)\n", g_failed);
		return 1;
	}
	printf("frame tests ok\n");
	return 0;
}
