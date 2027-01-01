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
 * Micsig VTO2004 / VATO2004 USB oscilloscope.
 *
 * The FX2 keeps its own firmware (USB ID stays 04b4:1004). On open we
 * upload the user's FPGA bitstream (bit-reversed) and then replay the
 * bulk commands from init_blob.inc, which is the vendor app's start-up
 * plus the CH1 5 V -> 2 V -> 1 V changes. That leaves CH1 at 1 V/div,
 * CH2-CH4 at 5 V/div, 500k depth, register 7 = {1, 1}. The user default
 * is 5 V/div on every channel, so the first acquisition moves CH1 from
 * that replayed 1 V/div to 5 V/div. Later V/div
 * changes send the captured R164 / R240 0x22 / shift / ADC 0x2A
 * sequence and do not rewrite R12. Timebase changes use the tables
 * in frame.c. Calibration EEPROM is read with control IN 0xB5 and
 * never written.
 *
 * The replay leaves the FPGA in Run (four R240 0x11/1, no Stop) with
 * R48 aimed at CH4. A warm reopen (B3 already 2/2) stops and drains
 * EP6 before that replay, stops again after it, and acquisition
 * writes the user's R48/R55 before the next Run. That Run arms one
 * frame. Auto and Normal send Run again after every frame they keep
 * reading; the host reads all 31 EP6 pieces before returning to the
 * session poll.
 *
 * Never writes the EEPROM (control OUT 0xB5) and never sends command
 * type 0x0303330B (the unlock). Never sends the MCU auto power-off
 * command AA 03 01 1B. While streaming, EP4 AGPF packets are parsed
 * for battery level and charge state, and the charge/level polls go
 * out on EP2 about every 3.8 s.
 */

#include <config.h>
#include <stdio.h>
#include <string.h>
#include <glib.h>
#include <libusb.h>
#include <libsigrok/libsigrok.h>
#include "libsigrok-internal.h"
#include "protocol.h"

#define VTO_EP_OUT		0x02
#define VTO_EP_STATUS		0x84
#define VTO_EP_DATA		0x86
#define VTO_CMD_FPGA		0x02022201u
#define VTO_CMD_UNLOCK		0x0303330bu
#define VTO_CMD_MCU_VATO	0x03033307u
#define VTO_CMD_MCU_VTO		0x03033308u
#define VTO_FW_TOP		"micsig-vto2004-fpga-top.bin"
#define VTO_FW_TOP7		"micsig-vto2004-fpga-top7.bin"
#define VTO_TIMEOUT_MS		3000
#define VTO_FPGA_TIMEOUT_MS	5000
#define VTO_PIECE_TIMEOUT_MS	1000

static const uint8_t vto_sig[16] = {
	's', 'C', 'I', 'M', 'z', 'z', 'g', 'i',
	'A', 'G', 'P', 'F', 'm', 'm', 'o', 'c',
};

/* Recorded bulk OUT transfers. Generated, do not edit. */
#include "init_blob.inc"

static const size_t vto_fw_sizes[] = {
	1489100, 1489376, 1602788,
	1624780, 1622580, 1626076, 1619572,
};

static void drain_in(libusb_device_handle *hdl, uint8_t ep, const char *name);
static int drain_ep6(libusb_device_handle *hdl);
static int drain_after_stop(libusb_device_handle *hdl);
static int stop_and_resync(const struct sr_dev_inst *sdi);
static int warm_stop(const struct sr_dev_inst *sdi);
static int frontend_dirty(const struct dev_context *devc);

static uint32_t rd32(const uint8_t *p)
{
	return (uint32_t)p[0] | ((uint32_t)p[1] << 8) |
		((uint32_t)p[2] << 16) | ((uint32_t)p[3] << 24);
}

static void wr32(uint8_t *p, uint32_t v)
{
	p[0] = (uint8_t)v;
	p[1] = (uint8_t)(v >> 8);
	p[2] = (uint8_t)(v >> 16);
	p[3] = (uint8_t)(v >> 24);
}

static uint8_t rev8(uint8_t b)
{
	b = (uint8_t)(((b & 0xf0) >> 4) | ((b & 0x0f) << 4));
	b = (uint8_t)(((b & 0xcc) >> 2) | ((b & 0x33) << 2));
	b = (uint8_t)(((b & 0xaa) >> 1) | ((b & 0x55) << 1));
	return b;
}

static double vdiv_volts(int idx)
{
	return vto_vdiv_volts(idx);
}

static void ch_defaults(struct vto_ch *ch, int which)
{
	(void)which;
	ch->vdiv_idx = VTO_VDIV_5;
	ch->coupling = VTO_COUP_DC;
	ch->enabled = 1;
	/*
	 * The Qt suite treats driver samples as BNC volts and applies the
	 * panel probe itself. A default of 10 made a 1:1 lead read 10x high
	 * whenever the UI left probe_factor unset.
	 */
	ch->probe = 1;
}

SR_PRIV void vto_state_init(struct dev_context *devc)
{
	int ch;

	memset(devc, 0, sizeof(*devc));
	sr_sw_limits_init(&devc->limits);
	for (ch = 0; ch < VTO_CHANNELS; ch++) {
		ch_defaults(&devc->want[ch], ch);
		ch_defaults(&devc->prog[ch], ch);
	}
	/*
	 * The init replay leaves CH1 at 1 V/div. prog has to match that
	 * hardware state, or the first acquisition thinks CH1 is already
	 * at the 5 V/div default and never writes the change.
	 */
	devc->prog[0].vdiv_idx = VTO_VDIV_1;
	devc->tb_idx = vto_timebase_find(200, 1000000);
	if (devc->tb_idx < 0)
		devc->tb_idx = 0;
	{
		const struct vto_tb_step *step;

		step = vto_timebase_get((unsigned)devc->tb_idx);
		devc->depth_want = step ? step->depth : VTO_DEPTH_CONFIRMED;
		devc->depth_prog = devc->depth_want;
		devc->r7_div_prog = step ? step->r7 : 1u;
	}
	vto_cal_init_defaults(&devc->cal);
	/*
	 * want is the user default: CH1, rising, Auto (Bursts 8/9, word 1
	 * = 0). prog is what the 465-command replay actually leaves in the
	 * FPGA: R48 word 1 = 0x3000 (CH4, rising, Auto) and R55 all zeros
	 * except word 3. Initialising prog to the defaults made
	 * prog_trigger() and prog_level() skip the write, so a warm FPGA
	 * kept that CH4 image. The first acquisition sends the difference.
	 */
	devc->src_want = 0;
	devc->src_prog = (int)((VTO_INIT_R48_W1 >> 12) & 7u);
	devc->mode_want = VTO_MODE_AUTO;
	devc->mode_prog = VTO_MODE_AUTO;
	devc->r55[3] = VTO_INIT_R55_CH4;
	devc->r0_prog = VTO_R0_BASE;
	/* Init replay leaves every channel on the 100 mV R241 triple. */
	for (ch = 0; ch < VTO_CHANNELS; ch++)
		devc->r241_prog[ch] = -1;
	devc->r164_ch1 = 0x7b34;
	devc->offset_state = 0;
	devc->reported_rate = vto_delivered_hz(VTO_ACQ_HZ,
			VTO_DEPTH_CONFIRMED, VTO_DEPTH_CONFIRMED / 5u);
	vto_battery_clear(&devc->battery);
	devc->battery_logged_level = -1;
	devc->battery_logged_charge = -1;
	devc->battery_logged_present = -1;
}

static libusb_device_handle *vto_hdl(const struct sr_dev_inst *sdi)
{
	struct sr_usb_dev_inst *usb;

	usb = sdi->conn;
	if (!usb)
		return NULL;
	return usb->devhdl;
}

static int mcu_blob_has_poweroff(const uint8_t *data, int len)
{
	int o;

	if (!data || len < 24 || memcmp(data, vto_sig, 16) != 0)
		return 0;
	o = 0;
	while (o + 24 <= len) {
		uint32_t type, plen;

		type = rd32(data + o + 16);
		plen = rd32(data + o + 20);
		if (o + 24 + (int)plen > len)
			break;
		if ((type == VTO_CMD_MCU_VATO || type == VTO_CMD_MCU_VTO) &&
				vto_mcu_is_poweroff(data + o + 24, plen))
			return 1;
		o += 24 + (int)plen;
	}
	return 0;
}

static int bulk_out(const struct sr_dev_inst *sdi, const uint8_t *data,
		int len)
{
	libusb_device_handle *hdl;
	int transferred, ret;

	hdl = vto_hdl(sdi);
	if (!hdl)
		return SR_ERR_DEV_CLOSED;
	if (len >= 20 && rd32(data + 16) == VTO_CMD_UNLOCK) {
		sr_err("Refusing unlock command 0x0303330B.");
		return SR_ERR;
	}
	if (mcu_blob_has_poweroff(data, len)) {
		sr_err("Refusing MCU auto power-off command AA 03 01 1B.");
		return SR_ERR;
	}
	transferred = 0;
	ret = libusb_bulk_transfer(hdl, VTO_EP_OUT,
			(unsigned char *)data, len, &transferred,
			VTO_TIMEOUT_MS);
	if (ret != 0 || transferred != len) {
		sr_err("EP2 write failed: %s (sent %d of %d).",
			libusb_error_name(ret), transferred, len);
		return SR_ERR_IO;
	}
	return SR_OK;
}

static int ctrl_out(libusb_device_handle *hdl, uint8_t req,
		uint16_t value, uint16_t index)
{
	int ret;

	if (req == 0xb5) {
		sr_err("Refusing EEPROM write.");
		return SR_ERR;
	}
	ret = libusb_control_transfer(hdl, 0x40, req, value, index,
			NULL, 0, VTO_TIMEOUT_MS);
	if (ret < 0) {
		sr_err("Control OUT 0x%02x failed: %s.", req,
			libusb_error_name(ret));
		return SR_ERR_IO;
	}
	return SR_OK;
}

static int ctrl_in(libusb_device_handle *hdl, uint8_t req,
		uint16_t value, uint16_t index, uint8_t *buf, uint16_t len)
{
	int ret;

	ret = libusb_control_transfer(hdl, 0xc0, req, value, index,
			buf, len, VTO_TIMEOUT_MS);
	if (ret < 0) {
		sr_err("Control IN 0x%02x failed: %s.", req,
			libusb_error_name(ret));
		return -1;
	}
	return ret;
}

static int read_b3(libusb_device_handle *hdl, uint8_t *st)
{
	int n;

	memset(st, 0, 64);
	n = ctrl_in(hdl, 0xb3, 0, 0, st, 64);
	if (n < 6) {
		sr_err("Short B3 status reply (%d bytes).", n);
		return SR_ERR_IO;
	}
	if (st[1] != 0xb3) {
		sr_err("B3 reply byte 1 is 0x%02x, expected 0xB3.", st[1]);
		return SR_ERR_DATA;
	}
	sr_info("B3 status (%d bytes): %02x %02x %02x %02x %02x %02x %02x %02x",
		n, st[0], st[1], st[2], st[3], st[4], st[5], st[6], st[7]);
	return SR_OK;
}

static int wait_b3(libusb_device_handle *hdl, int want2, int want3)
{
	int attempt;

	for (attempt = 0; attempt < 6; attempt++) {
		uint8_t st[64];

		if (read_b3(hdl, st) != SR_OK)
			return SR_ERR_IO;
		if (st[2] == want2 && st[3] == want3)
			return SR_OK;
		sr_info("Waiting for B3 bytes 2/3 = %d/%d (now %u/%u).",
			want2, want3, st[2], st[3]);
		g_usleep(50 * 1000);
	}
	sr_err("B3 bytes 2/3 did not become %d/%d.", want2, want3);
	return SR_ERR_DATA;
}

static int send_fpga(const struct sr_dev_inst *sdi, uint16_t addr,
		const uint32_t *words, unsigned nwords)
{
	uint8_t buf[32 + 16 * 4];
	unsigned i;

	if (nwords == 0 || nwords > 16)
		return SR_ERR_ARG;
	memcpy(buf, vto_sig, 16);
	wr32(buf + 16, VTO_CMD_FPGA);
	wr32(buf + 20, 8 + 4 * nwords);
	wr32(buf + 24, 0x8180u | ((uint32_t)addr << 16));
	wr32(buf + 28, nwords);
	for (i = 0; i < nwords; i++)
		wr32(buf + 32 + 4 * i, words[i]);
	return bulk_out(sdi, buf, (int)(32 + 4 * nwords));
}

static int send_bytes_cmd(const struct sr_dev_inst *sdi, uint32_t type,
		const uint8_t *payload, unsigned plen)
{
	uint8_t buf[24 + 16];

	if (type == VTO_CMD_UNLOCK) {
		sr_err("Refusing unlock command 0x0303330B.");
		return SR_ERR;
	}
	if ((type == VTO_CMD_MCU_VATO || type == VTO_CMD_MCU_VTO) &&
			vto_mcu_is_poweroff(payload, plen)) {
		sr_err("Refusing MCU auto power-off command AA 03 01 1B.");
		return SR_ERR;
	}
	if (plen > 16)
		return SR_ERR_ARG;
	memcpy(buf, vto_sig, 16);
	wr32(buf + 16, type);
	wr32(buf + 20, plen);
	if (plen)
		memcpy(buf + 24, payload, plen);
	return bulk_out(sdi, buf, (int)(24 + plen));
}

static int send_r240(const struct sr_dev_inst *sdi, unsigned command,
		unsigned param)
{
	struct dev_context *devc;
	uint32_t word;
	unsigned counter;

	devc = sdi->priv;
	counter = devc->r240_next++;
	word = vto_r240_pack(counter, command, param);
	if (command == 0x11)
		devc->frame_sync = counter;
	return send_fpga(sdi, 240, &word, 1);
}

static int blob_next_counter(unsigned *next)
{
	unsigned s;
	unsigned counter_plus;

	counter_plus = 0;
	for (s = 0; s < VTO_INIT_NSTEPS; s++) {
		const uint8_t *b;
		uint32_t len, o;

		b = vto_init_blob + vto_init_steps[s].offset;
		len = vto_init_steps[s].length;
		if (len < 24 || memcmp(b, vto_sig, 16) != 0)
			return SR_ERR_DATA;
		o = 0;
		while (o + 24 <= len) {
			uint32_t type, plen;

			type = rd32(b + o + 16);
			plen = rd32(b + o + 20);
			if (type == VTO_CMD_UNLOCK)
				return SR_ERR_DATA;
			if (o + 24 + plen > len)
				return SR_ERR_DATA;
			if (type == VTO_CMD_FPGA && plen >= 12) {
				uint32_t w0 = rd32(b + o + 24);

				if ((w0 >> 16) == 240) {
					uint32_t v = rd32(b + o + 32);

					counter_plus = ((v >> 16) & 0x7fffu) + 1;
				}
			}
			o += 24 + plen;
		}
		if (o != len)
			return SR_ERR_DATA;
	}
	*next = counter_plus;
	return SR_OK;
}

static int replay_init(const struct sr_dev_inst *sdi)
{
	struct dev_context *devc;
	unsigned s;

	devc = sdi->priv;
	if (blob_next_counter(&devc->r240_next) != SR_OK) {
		sr_err("Init sequence failed the safety check.");
		return SR_ERR_DATA;
	}
	sr_info("Replaying %u recorded commands (next R240 counter %u).",
		(unsigned)VTO_INIT_NSTEPS, devc->r240_next);
	for (s = 0; s < VTO_INIT_NSTEPS; s++) {
		uint32_t delay = vto_init_steps[s].delay_us;
		const uint8_t *b;
		uint32_t len;

		if (delay > 500000)
			delay = 500000;
		if (delay)
			g_usleep(delay);
		b = vto_init_blob + vto_init_steps[s].offset;
		len = vto_init_steps[s].length;
		if (bulk_out(sdi, b, (int)len) != SR_OK)
			return SR_ERR_IO;
		if (s && (s % 100) == 0)
			sr_info("Init command %u / %u.", s, (unsigned)VTO_INIT_NSTEPS);
	}
	return SR_OK;
}

static int fw_size_ok(size_t len)
{
	unsigned i;

	for (i = 0; i < ARRAY_SIZE(vto_fw_sizes); i++) {
		if (vto_fw_sizes[i] == len)
			return 1;
	}
	return 0;
}

static int fw_has_sync(const uint8_t *buf, size_t len)
{
	static const uint8_t sync[4] = { 0xaa, 0x99, 0x55, 0x66 };
	size_t i;

	if (len < 4)
		return 0;
	for (i = 0; i + 4 <= len; i++) {
		if (memcmp(buf + i, sync, 4) == 0)
			return 1;
	}
	return 0;
}

static int load_firmware(const struct sr_dev_inst *sdi, const char *name,
		uint8_t **out, size_t *out_len)
{
	struct drv_context *drvc;
	struct sr_resource res;
	uint8_t *buf;
	size_t got;
	int ret;

	drvc = sdi->driver->context;
	memset(&res, 0, sizeof(res));
	ret = sr_resource_open(drvc->sr_ctx, &res, SR_RESOURCE_FIRMWARE, name);
	if (ret != SR_OK) {
		sr_err("FPGA bitstream '%s' was not found.", name);
		sr_err("Extract it from your own Micsig APK:");
		sr_err("  python3 tools/extract_fpga.py your-app.apk -o ~/micsig-fpga");
		sr_err("and copy fpga_top.bin to the sigrok firmware directory as %s.",
			name);
		sr_err("See the README. The bitstream is not shipped with this driver.");
		return SR_ERR;
	}
	if (res.size == 0 || res.size > 8 * 1024 * 1024) {
		sr_resource_close(drvc->sr_ctx, &res);
		sr_err("Firmware '%s' has an unexpected size %" PRIu64 ".",
			name, res.size);
		return SR_ERR_DATA;
	}
	buf = g_malloc((gsize)res.size);
	got = 0;
	while (got < res.size) {
		gssize n;

		n = sr_resource_read(drvc->sr_ctx, &res, buf + got,
				(size_t)(res.size - got));
		if (n < 0) {
			g_free(buf);
			sr_resource_close(drvc->sr_ctx, &res);
			return SR_ERR_IO;
		}
		if (n == 0)
			break;
		got += (size_t)n;
	}
	sr_resource_close(drvc->sr_ctx, &res);
	if (got != res.size) {
		g_free(buf);
		sr_err("Short read of firmware '%s'.", name);
		return SR_ERR_IO;
	}
	*out = buf;
	*out_len = got;
	return SR_OK;
}

static int upload_fpga(libusb_device_handle *hdl, uint8_t *wire, size_t len)
{
	size_t off;
	int transferred, ret, chunk;

	if (len < 512)
		return SR_ERR_DATA;
	sr_info("Uploading FPGA bitstream (%zu bytes, bit-reversed).", len);
	transferred = 0;
	ret = libusb_bulk_transfer(hdl, VTO_EP_OUT, wire, 512,
			&transferred, VTO_FPGA_TIMEOUT_MS);
	if (ret != 0 || transferred != 512) {
		sr_err("FPGA upload failed on the first packet: %s.",
			libusb_error_name(ret));
		return SR_ERR_IO;
	}
	for (off = 512; off < len; ) {
		chunk = (int)MIN((size_t)16384, len - off);
		transferred = 0;
		ret = libusb_bulk_transfer(hdl, VTO_EP_OUT, wire + off, chunk,
				&transferred, VTO_FPGA_TIMEOUT_MS);
		if (ret != 0 || transferred != chunk) {
			sr_err("FPGA upload failed at offset %zu: %s.",
				off, libusb_error_name(ret));
			return SR_ERR_IO;
		}
		off += (size_t)chunk;
	}
	/* The app waits 20 ms after the bitstream. */
	g_usleep(20 * 1000);
	sr_info("FPGA upload done.");
	return SR_OK;
}

static int read_cal_block(libusb_device_handle *hdl, uint16_t addr,
		uint8_t *buf)
{
	unsigned chunk;

	for (chunk = 0; chunk < 4; chunk++) {
		int n;

		n = ctrl_in(hdl, 0xb5,
				(uint16_t)(addr + chunk * 1024u), 0x56b0,
				buf + chunk * 1024u, 1024);
		if (n != 1024)
			return SR_ERR_IO;
	}
	return SR_OK;
}

/*
 * Control IN 0xB5 only. A missing or unreadable block leaves the verified
 * CH1 1 V / 2 V / 5 V defaults in place and does not fail open.
 */
static void read_eeprom(struct dev_context *devc, libusb_device_handle *hdl)
{
	uint8_t info[64];
	uint8_t *block;
	struct vto_cal parsed, factory, user;
	int n, got_factory, got_user;

	n = ctrl_in(hdl, 0xb5, 0x0000, 0x56b0, info, sizeof(info));
	if (n > 0) {
		int k, m;
		char hex[16 * 3 + 1];

		m = n > 16 ? 16 : n;
		for (k = 0; k < m; k++)
			sprintf(hex + k * 3, "%02x ", info[k]);
		if (m)
			hex[m * 3 - 1] = '\0';
		else
			hex[0] = '\0';
		sr_info("EEPROM system info (%d bytes): %s", n, hex);
	} else {
		sr_warn("EEPROM system info is unreadable. Continuing.");
	}

	block = g_malloc(VTO_CAL_BYTES);
	if (!block)
		return;
	got_factory = 0;
	got_user = 0;
	vto_cal_init_defaults(&factory);
	vto_cal_init_defaults(&user);
	if (read_cal_block(hdl, VTO_EEPROM_FACTORY, block) == SR_OK &&
			vto_cal_parse(&parsed, block, VTO_CAL_BYTES,
				VTO_CAL_FACTORY)) {
		factory = parsed;
		got_factory = 1;
		sr_info("Factory calibration EEPROM accepted.");
		{
			int log_ch, log_range;

			for (log_ch = 0; log_ch < VTO_CHANNELS; log_ch++) {
				for (log_range = 0; log_range < VTO_CAL_RANGES; log_range++) {
					int ok = 0;
					uint16_t code = vto_cal_r164(&parsed, log_ch,
							log_range - VTO_CAL_DRIVER_BASE, &ok);

					if (ok)
						sr_info("Cal R164 CH%d range %d code 0x%04x.",
							log_ch + 1, log_range, code);
				}
			}
		}
	} else {
		sr_warn("Factory calibration EEPROM is absent or not a "
			"valid block. Using verified defaults.");
	}
	if (read_cal_block(hdl, VTO_EEPROM_USER, block) == SR_OK &&
			vto_cal_parse(&parsed, block, VTO_CAL_BYTES,
				VTO_CAL_USER)) {
		user = parsed;
		got_user = 1;
		sr_info("User calibration EEPROM accepted.");
	} else {
		sr_warn("User calibration EEPROM is absent or not a "
			"valid block.");
	}
	g_free(block);
	if (!got_factory && !got_user)
		return;
	vto_cal_merge(&devc->cal, got_factory ? &factory : NULL,
			got_user ? &user : NULL);
	if (devc->cal.source == VTO_CAL_FACTORY)
		sr_info("Calibration in use: factory. A flat user block "
			"does not replace per-range factory coefs.");
	else if (devc->cal.source == VTO_CAL_USER)
		sr_info("Calibration in use: user cells that have their "
			"own coef; filler cells keep factory.");
	{
		int log_ch, log_range;

		for (log_ch = 0; log_ch < VTO_CHANNELS; log_ch++) {
			for (log_range = 0; log_range < VTO_CAL_RANGES; log_range++) {
				int ok = 0;
				uint16_t code = vto_cal_r164(&devc->cal, log_ch,
						log_range - VTO_CAL_DRIVER_BASE, &ok);

				if (ok)
					sr_info("Cal merged CH%d range %d code 0x%04x.",
						log_ch + 1, log_range, code);
			}
		}
	}
}

static void release_usb(struct sr_dev_inst *sdi, int claimed)
{
	struct sr_usb_dev_inst *usb;
	libusb_device_handle *hdl;

	usb = sdi->conn;
	if (!usb)
		return;
	hdl = usb->devhdl;
	if (hdl && claimed)
		libusb_release_interface(hdl, 0);
	if (hdl)
		sr_usb_close(usb);
}

SR_PRIV int vto_dev_open(struct sr_dev_inst *sdi)
{
	struct dev_context *devc;
	struct drv_context *drvc;
	struct sr_usb_dev_inst *usb;
	libusb_device_handle *hdl;
	uint8_t st[64];
	uint8_t *raw, *wire;
	size_t fw_len, i;
	uint16_t ver;
	int claimed, ret, cfg;

	devc = sdi->priv;
	if (devc->ready)
		return SR_OK;

	drvc = sdi->driver->context;
	usb = sdi->conn;
	if (sr_usb_open(drvc->sr_ctx->libusb_ctx, usb) != SR_OK) {
		sr_err("Unable to open the scope.");
		return SR_ERR;
	}
	hdl = usb->devhdl;
	claimed = 0;

	if (libusb_kernel_driver_active(hdl, 0) == 1) {
		if (libusb_detach_kernel_driver(hdl, 0) != 0) {
			sr_err("Could not detach the kernel driver. "
				"Unplug the scope and plug it back in.");
			release_usb(sdi, 0);
			return SR_ERR;
		}
	}
	cfg = 0;
	if (libusb_get_configuration(hdl, &cfg) == 0 && cfg == 0) {
		if (libusb_set_configuration(hdl, 1) != 0) {
			sr_err("Could not set USB configuration 1.");
			release_usb(sdi, 0);
			return SR_ERR;
		}
	}
	if (libusb_claim_interface(hdl, 0) != 0) {
		sr_err("Could not claim interface 0. Install the udev rule "
			"and replug the scope, or run as a user who can open it.");
		release_usb(sdi, 0);
		return SR_ERR;
	}
	claimed = 1;

	read_eeprom(devc, hdl);
	if (read_b3(hdl, st) != SR_OK)
		goto err;
	ver = (uint16_t)((st[4] << 8) | st[5]);
	devc->fx2_version = ver;
	g_free(sdi->version);
	sdi->version = g_strdup_printf("FX2 %04x", ver);
	sr_info("FX2 version 0x%04x (low byte %u).", ver, ver & 0xff);
	if ((ver & 0xff) >= 6) {
		sr_err("FX2 low byte %u means the LS08D1500 ADC. The only "
			"init sequence we have is from version 0x0105. "
			"Refusing to upload or send commands. A bitstream for "
			"that ADC would be installed as %s.",
			ver & 0xff, VTO_FW_TOP7);
		goto err;
	}

	if (st[2] == 2 && st[3] == 2) {
		sr_info("FPGA already configured (B3 2/2); skipping bitstream upload.");
		/*
		 * The FPGA is still the one from the last session. Stop it
		 * before the replay. The replay's own Run commands, applied
		 * while EP6 is already streaming, are what leave the next
		 * Run able to deliver a single frame and then nothing.
		 */
		if (warm_stop(sdi) != SR_OK)
			goto err;
		goto init_regs;
	}

	raw = NULL;
	fw_len = 0;
	if (load_firmware(sdi, VTO_FW_TOP, &raw, &fw_len) != SR_OK)
		goto err;
	if (!fw_size_ok(fw_len) || !fw_has_sync(raw, fw_len)) {
		sr_err("Firmware is %zu bytes and %s the Xilinx sync word. "
			"Expected one of the documented fpga_top sizes, "
			"including 1489376 (the file used on the captured unit).",
			fw_len, fw_has_sync(raw, fw_len) ? "has" : "does not have");
		g_free(raw);
		goto err;
	}
	if (fw_len != 1489376)
		sr_warn("Bitstream is %zu bytes. The captured init used "
			"the 1489376-byte VATO fpga_top.bin.", fw_len);

	if (ctrl_out(hdl, 0xb2, (uint16_t)(fw_len & 0xffff),
			(uint16_t)((fw_len >> 16) & 0xffff)) != SR_OK) {
		g_free(raw);
		goto err;
	}
	wire = g_malloc(fw_len);
	for (i = 0; i < fw_len; i++)
		wire[i] = rev8(raw[i]);
	g_free(raw);
	ret = upload_fpga(hdl, wire, fw_len);
	g_free(wire);
	if (ret != SR_OK)
		goto err;
	if (wait_b3(hdl, 1, 2) != SR_OK)
		goto err;
	if (ctrl_out(hdl, 0xb4, 0, 0) != SR_OK)
		goto err;
	g_usleep(100 * 1000);
	if (wait_b3(hdl, 2, 2) != SR_OK)
		goto err;

init_regs:
	if (replay_init(sdi) != SR_OK)
		goto err;
	/* Init pulses CH1 high and CH2-CH4 low. The next acquisition must
	 * pulse every channel into the requested V/div relay group. */
	devc->relay_latched = 0;
	/*
	 * The blob's last R240 is 0x55, not Stop, and its last Run is
	 * still in effect. Stop and drain before anything reads EP6.
	 */
	if (stop_and_resync(sdi) != SR_OK)
		goto err;
	devc->ready = 1;
	sr_info("micsig-vto2004 live-apply 1");
	sr_info("Scope initialised and stopped. Acquisition sends Run.");
	return SR_OK;

err:
	release_usb(sdi, claimed);
	return SR_ERR;
}

SR_PRIV int vto_dev_close(struct sr_dev_inst *sdi)
{
	struct dev_context *devc;

	devc = sdi->priv;
	if (devc->ready && vto_hdl(sdi))
		send_r240(sdi, 0x11, 0);
	release_usb(sdi, devc->ready);
	devc->ready = 0;
	devc->source_added = 0;
	devc->acq_state = VTO_ACQ_IDLE;
	return SR_OK;
}

static int prog_frontend(const struct sr_dev_inst *sdi)
{
	struct dev_context *devc;
	struct vto_io_step steps[16];
	int from_idx[VTO_CHANNELS], to_idx[VTO_CHANNELS];
	uint8_t shift_from[VTO_CHANNELS], shift_to[VTO_CHANNELS];
	unsigned n, i;
	uint16_t dac;
	int ch, have, ok;

	devc = sdi->priv;
	have = 0;
	dac = 0;
	for (ch = 0; ch < VTO_CHANNELS; ch++) {
		from_idx[ch] = devc->prog[ch].vdiv_idx;
		to_idx[ch] = devc->want[ch].vdiv_idx;
		shift_from[ch] = vto_shift_byte(from_idx[ch],
				devc->prog[ch].coupling, devc->prog[ch].enabled);
		shift_to[ch] = vto_shift_byte(to_idx[ch],
				devc->want[ch].coupling, devc->want[ch].enabled);
	}
	if (to_idx[0] != from_idx[0]) {
		dac = vto_cal_r164(&devc->cal, 0, to_idx[0], &ok);
		if (ok && vto_r164_in_range(dac))
			have = 1;
		else
			sr_warn("No centre-screen R164 code for this V/div. "
				"Leaving the offset DAC. R12 is not rewritten.");
	}
	n = vto_frontend_steps(from_idx, to_idx, shift_from, shift_to,
			dac, have, devc->r240_next, !devc->relay_latched, steps, 16);
	if (!n)
		return SR_OK;
	if (!devc->relay_latched)
		sr_info("Front-end relay latch: pulse %02x %02x %02x %02x, "
			"R240 0x220c / shift / ADC / 0x220a / 0x220c.",
			vto_relay_pulse_byte(to_idx[0]),
			vto_relay_pulse_byte(to_idx[1]),
			vto_relay_pulse_byte(to_idx[2]),
			vto_relay_pulse_byte(to_idx[3]));
	else if (to_idx[0] != from_idx[0])
		sr_info("CH1 V/div front end: R164 hi=0x%04x, "
			"R240 0x220c / shift / ADC / 0x220a / 0x220c. "
			"R12 is left at the init value.",
			have ? dac : 0);
	for (i = 0; i < n; i++) {
		const struct vto_io_step *s = &steps[i];

		if (s->reg == 12)
			return SR_ERR;
		if (s->kind == VTO_STEP_WAIT) {
			g_usleep(s->aux);
			continue;
		}
		if (s->kind == VTO_STEP_BYTES) {
			if (send_bytes_cmd(sdi, s->aux, s->raw, s->nwords) != SR_OK)
				return SR_ERR_IO;
			continue;
		}
		if (s->kind != VTO_STEP_FPGA)
			return SR_ERR;
		if (send_fpga(sdi, s->reg, s->w, s->nwords) != SR_OK)
			return SR_ERR_IO;
		if (s->reg == 164)
			devc->r164_ch1 = (uint16_t)(s->w[1] >> 16);
		if (s->reg == 240)
			devc->r240_next = ((s->w[0] >> 16) & 0x7fffu) + 1u;
	}
	devc->relay_latched = 1;
	return SR_OK;
}

/*
 * CH1 offset DAC commit from the init replay. R164 is written, then the
 * R240 0x22 bracket and the current shift bytes, then the centered CH1
 * R12 word, R22, and R240 0x55. A bare R164
 * write during Run left CH1's header ADC unchanged on 26 Dec 2026.
 * CH2 stays on the init lane 0x8187. R165 is not written: the init
 * replay never writes it, and R164 already carries CH1 and CH2.
 */
static int commit_ch1_r164(const struct sr_dev_inst *sdi, uint16_t code)
{
	struct dev_context *devc = sdi->priv;
	struct vto_io_step steps[12];
	uint8_t shift[VTO_CHANNELS];
	unsigned n, i;
	int ch;

	for (ch = 0; ch < VTO_CHANNELS; ch++)
		shift[ch] = vto_shift_byte(devc->want[ch].vdiv_idx,
				devc->want[ch].coupling, devc->want[ch].enabled);
	n = vto_r164_latch_steps(code, shift, devc->r240_next, steps, 12);
	if (!n)
		return SR_ERR_ARG;
	for (i = 0; i < n; i++) {
		const struct vto_io_step *s = &steps[i];

		if (s->kind == VTO_STEP_WAIT) {
			/* The V/div handshake leaves R12 at the init value.
			 * Rewriting it here after every CH1 range change made
			 * the displayed CH1 amplitude follow V/div on the
			 * soak unit. Keep the wait, and do not touch R12. */
			g_usleep(s->aux);
			continue;
		}
		if (s->kind == VTO_STEP_BYTES) {
			if (send_bytes_cmd(sdi, s->aux, s->raw, s->nwords) != SR_OK)
				return SR_ERR_IO;
			continue;
		}
		if (s->kind != VTO_STEP_FPGA)
			return SR_ERR;
		if (send_fpga(sdi, s->reg, s->w, s->nwords) != SR_OK)
			return SR_ERR_IO;
		if (s->reg == 164)
			devc->r164_ch1 = (uint16_t)(s->w[1] >> 16);
		if (s->reg == 240)
			devc->r240_next = ((s->w[0] >> 16) & 0x7fffu) + 1u;
	}
	return SR_OK;
}

static int prog_r0(const struct sr_dev_inst *sdi)
{
	struct dev_context *devc;
	int coup[VTO_CHANNELS];
	int ch;
	uint32_t r0;

	devc = sdi->priv;
	for (ch = 0; ch < VTO_CHANNELS; ch++)
		coup[ch] = devc->want[ch].coupling;
	r0 = vto_r0_with_gnd(VTO_R0_BASE, coup);
	if (r0 == devc->r0_prog)
		return SR_OK;
	if (send_fpga(sdi, 0, &r0, 1) != SR_OK)
		return SR_ERR_IO;
	devc->r0_prog = r0;
	return SR_OK;
}


/*
 * Depth is committed only when R7 is written after R3/R10/R4/R16/R11.
 * The 465-command init leaves depth 500k and R7 = {1, 1}. Fast timebases
 * keep that divider and shorten the depth; skipping R7 left wave_len at
 * 100000. Register 1 is not part of this sequence.
 */
static int prog_acquisition(const struct sr_dev_inst *sdi)
{
	struct dev_context *devc;
	const struct vto_tb_step *step;
	struct vto_reg_step steps[6];
	unsigned nsteps, i;
	uint32_t div;
	int depth_changed;

	devc = sdi->priv;
	step = vto_timebase_get((unsigned)devc->tb_idx);
	div = step ? step->r7 : 1u;
	depth_changed = devc->depth_want != devc->depth_prog;
	if (!depth_changed && div == devc->r7_div_prog)
		return SR_OK;
	if (depth_changed) {
		nsteps = vto_depth_commit_steps((uint32_t)devc->depth_want,
				div, steps, 6);
		if (nsteps != 6)
			return SR_ERR_ARG;
		for (i = 0; i < nsteps; i++) {
			if (steps[i].reg == 1)
				return SR_ERR_ARG;
			if (send_fpga(sdi, steps[i].reg, steps[i].w,
					steps[i].nwords) != SR_OK)
				return SR_ERR_IO;
		}
		sr_info("Depth commit R3=%u R10=0 R4=%u R16=0 R11=%u, "
			"then R7={%u,%u}.",
			steps[0].w[0], steps[2].w[0], steps[4].w[0],
			div, div);
	} else {
		uint32_t r7[2];

		r7[0] = div;
		r7[1] = div;
		if (send_fpga(sdi, 7, r7, 2) != SR_OK)
			return SR_ERR_IO;
		sr_info("Timebase divider R7 = {%u, %u} "
			"(effective sample clock %llu Hz).",
			div, div, (unsigned long long)(VTO_ACQ_HZ / div));
	}
	devc->r7_div_prog = div;
	return SR_OK;
}

static int prog_trigger(const struct sr_dev_inst *sdi)
{
	struct dev_context *devc;
	uint32_t regs[4];
	int normal;

	devc = sdi->priv;
	if (devc->src_want == devc->src_prog &&
			devc->slope_want == devc->slope_prog &&
			(devc->mode_want == VTO_MODE_NORM) ==
			(devc->mode_prog == VTO_MODE_NORM))
		return SR_OK;
	normal = devc->mode_want == VTO_MODE_NORM;
	vto_trigger_regs(regs, devc->src_want, devc->slope_want, normal);
	sr_info("R48 source CH%d, %s, %s (word1 0x%08x).",
		devc->src_want + 1,
		devc->slope_want == 1 ? "falling" :
			(devc->slope_want == 2 ? "either" : "rising"),
		normal ? "Normal" : "Auto", regs[1]);
	return send_fpga(sdi, 48, regs, 4);
}

static int prog_level(const struct sr_dev_inst *sdi)
{
	struct dev_context *devc;
	double vdiv, probe, volts;
	int src, ch;
	uint32_t words[5];
	uint16_t code;

	devc = sdi->priv;
	/*
	 * Idle image from 11 Dec 2026 Bursts 8/9: 0x3e024002 on each
	 * channel. The replay leaves a different image (only word 3 set),
	 * and a zero high half does not re-arm. Compare the whole block
	 * so that image is written on the first acquisition. Slope and
	 * auto/normal live in R48; they do not skip this write.
	 */
	for (ch = 0; ch < VTO_CHANNELS; ch++)
		words[ch] = 0x3e024002u;
	words[4] = 0;
	src = devc->src_want;
	if (src < 0 || src > 3)
		src = 0;
	if (devc->level_set) {
		vdiv = vdiv_volts(devc->want[src].vdiv_idx);
		probe = (double)devc->want[src].probe;
		/*
		 * level_want is probe-tip volts. probe defaults to 1, so
		 * 1.5 at 1 V/div is 1.5 V at the BNC. The packed word keeps
		 * a 0x200-count hysteresis pair; the other channels stay
		 * at the idle pair.
		 */
		volts = devc->level_want;
		code = vto_r55_level_code(volts, vdiv, probe);
		words[src] = vto_r55_level_word(code);
		if (memcmp(words, devc->r55, sizeof(words)) != 0)
			sr_info("Trigger level %.3f V probe-tip (vdiv %.4g V, "
				"probe %lux) -> R55[%d]=0x%08x (upper 0x%04x).",
				volts, vdiv, (unsigned long)devc->want[src].probe,
				src, words[src], code);
	} else if (memcmp(words, devc->r55, sizeof(words)) != 0) {
		sr_info("R55 still has the init image (word 3 0x%08x). "
			"Writing the idle hysteresis pair on every channel.",
			devc->r55[3]);
	}
	if (memcmp(words, devc->r55, sizeof(words)) == 0)
		return SR_OK;
	if (send_fpga(sdi, 55, words, 5) != SR_OK)
		return SR_ERR_IO;
	memcpy(devc->r55, words, sizeof(words));
	return SR_OK;
}

static int prog_r241(const struct sr_dev_inst *sdi)
{
	struct dev_context *devc;
	uint32_t words[3];
	int ch, idx;

	devc = sdi->priv;
	for (ch = 0; ch < VTO_CHANNELS; ch++) {
		idx = devc->want[ch].vdiv_idx;
		if (devc->r241_prog[ch] == idx)
			continue;
		if (!vto_r241_words(ch, idx, words)) {
			sr_warn("No R241 words for CH%d V/div index %d. "
				"Leaving the replay coefficients.", ch + 1, idx);
			continue;
		}
		if (send_fpga(sdi, 241, words, 3) != SR_OK)
			return SR_ERR_IO;
		devc->r241_prog[ch] = idx;
		sr_info("R241 for CH%d V/div index %d: 0x%08x 0x%08x 0x%08x.",
			ch + 1, idx, words[0], words[1], words[2]);
	}
	return SR_OK;
}

static int apply_settings(const struct sr_dev_inst *sdi)
{
	struct dev_context *devc;
	int ch, ret, live_dirty, depth_changed;

	devc = sdi->priv;
	/*
	 * Sample want vs prog before prog_acquisition() updates the
	 * divider. acquisition_start() is still stopped here, so a
	 * pre-Run V/div, coupling, depth, or timebase write does not
	 * arm a drop. A later call during Run does.
	 */
	live_dirty = devc->acq_state == VTO_ACQ_RUNNING &&
			frontend_dirty(devc);
	depth_changed = live_dirty && devc->depth_want != devc->depth_prog;
	ret = prog_acquisition(sdi);
	if (ret != SR_OK)
		return ret;
	ret = prog_frontend(sdi);
	if (ret != SR_OK)
		return ret;
	ret = prog_r241(sdi);
	if (ret != SR_OK)
		return ret;
	ret = prog_r0(sdi);
	if (ret != SR_OK)
		return ret;
	ret = prog_trigger(sdi);
	if (ret != SR_OK)
		return ret;
	ret = prog_level(sdi);
	if (ret != SR_OK)
		return ret;
	if (live_dirty)
		devc->settle_drop = vto_settle_drop_count(1, 1);
	if (depth_changed) {
		/* settle_drop covers the usual in-flight frames. A depth
		 * change also discards a few more so a leftover 500k frame
		 * is not labeled with the new short depth. 100000 stays a
		 * legal length afterwards: the 0x0105 unit returns it on
		 * the short depths. */
		devc->depth_inflight = 2;
		devc->stale_100k_drops = 0;
		devc->learned_short_100k = 0;
		devc->last_wave_len = 0;
	}
	for (ch = 0; ch < VTO_CHANNELS; ch++) {
		if (devc->want[ch].vdiv_idx != devc->prog[ch].vdiv_idx)
			devc->range_log_pending = 4;
	}
	if (devc->want[0].vdiv_idx != devc->prog[0].vdiv_idx)
		devc->offset_state = 0;

	devc->depth_prog = devc->depth_want;
	devc->src_prog = devc->src_want;
	devc->slope_prog = devc->slope_want;
	devc->mode_prog = devc->mode_want;
	devc->level_prog = devc->level_want;
	devc->level_prog_set = devc->level_set;
	for (ch = 0; ch < VTO_CHANNELS; ch++)
		devc->prog[ch] = devc->want[ch];
	return SR_OK;
}

static void snapshot_channels(const struct sr_dev_inst *sdi)
{
	struct dev_context *devc;
	GSList *l;
	int i;

	devc = sdi->priv;
	i = 0;
	for (l = sdi->channels; l && i < VTO_CHANNELS; l = l->next, i++) {
		struct sr_channel *ch = l->data;

		devc->ch[i] = ch;
		devc->want[i].enabled = ch->enabled ? 1 : 0;
	}
}

static int send_rate_meta(const struct sr_dev_inst *sdi, uint64_t rate)
{
	struct sr_datafeed_packet packet;
	struct sr_datafeed_meta meta;
	struct sr_config *src;

	src = sr_config_new(SR_CONF_SAMPLERATE, g_variant_new_uint64(rate));
	if (!src)
		return SR_ERR_MALLOC;
	meta.config = g_slist_append(NULL, src);
	packet.type = SR_DF_META;
	packet.payload = &meta;
	sr_session_send(sdi, &packet);
	g_slist_free(meta.config);
	sr_config_free(src);
	return SR_OK;
}

static void send_analog(const struct sr_dev_inst *sdi, struct sr_channel *ch,
		float *data, uint32_t n, int coupling)
{
	struct sr_datafeed_packet packet;
	struct sr_datafeed_analog analog;
	struct sr_analog_encoding encoding;
	struct sr_analog_meaning meaning;
	struct sr_analog_spec spec;
	GSList *channels;

	sr_analog_init(&analog, &encoding, &meaning, &spec, 3);
	analog.data = data;
	analog.num_samples = n;
	analog.meaning->mq = SR_MQ_VOLTAGE;
	analog.meaning->unit = SR_UNIT_VOLT;
	if (coupling == VTO_COUP_AC)
		analog.meaning->mqflags = SR_MQFLAG_AC;
	else if (coupling == VTO_COUP_DC)
		analog.meaning->mqflags = SR_MQFLAG_DC;
	else
		analog.meaning->mqflags = 0;
	channels = g_slist_append(NULL, ch);
	analog.meaning->channels = channels;
	packet.type = SR_DF_ANALOG;
	packet.payload = &analog;
	sr_session_send(sdi, &packet);
	g_slist_free(channels);
}

static void log_first_frame(const struct sr_dev_inst *sdi,
		const struct vto_frame_info *info, uint32_t n)
{
	struct dev_context *devc = sdi->priv;
	int enabled[VTO_CHANNELS];
	int ch, slot;
	uint32_t i;
	uint8_t shift[VTO_CHANNELS];
	uint16_t adc;
	int vdiv_idx[VTO_CHANNELS];

	for (ch = 0; ch < VTO_CHANNELS; ch++) {
		enabled[ch] = devc->want[ch].enabled;
		vdiv_idx[ch] = devc->want[ch].vdiv_idx;
		shift[ch] = vto_shift_byte(devc->want[ch].vdiv_idx,
				devc->want[ch].coupling, devc->want[ch].enabled);
	}
	adc = vto_adc_2a(vdiv_idx);
	sr_info("First frame n_ch %d wave_len %u shift %02x%02x%02x%02x ADC 0x2A 0x%04x.",
		info->n_ch, n, shift[0], shift[1], shift[2], shift[3], adc);
	for (ch = 0; ch < VTO_CHANNELS; ch++) {
		int16_t raw_min = 32767;
		int16_t raw_max = -32768;
		int64_t high_first = 0;
		int64_t high_second = 0;
		unsigned high_first_n = 0;
		unsigned high_second_n = 0;
		uint32_t r241[3];
		double vdiv;

		if (!devc->want[ch].enabled)
			continue;
		slot = vto_wave_slot(enabled, info->n_ch, ch);
		if (slot < 0)
			continue;
		for (i = 0; i < n; i++) {
			int16_t s;

			if (vto_frame_read_sample(devc->framebuf, VTO_FRAME_BYTES,
					slot, i, info->wave_len, &s) != 0)
				break;
			if (s < raw_min)
				raw_min = s;
			if (s > raw_max)
				raw_max = s;
			if (s > 20) {
				if (i < n / 2) {
					high_first += s;
					high_first_n++;
				} else {
					high_second += s;
					high_second_n++;
				}
			}
		}
		/* Scaling uses prog. want can already name the next range. */
		vdiv = vdiv_volts(devc->prog[ch].vdiv_idx);
		if (!vto_r241_words(ch, devc->prog[ch].vdiv_idx, r241))
			r241[0] = r241[1] = r241[2] = 0;
		sr_info("CH%d slot %d scale range %.4g V want %.4g V depth %" PRIu64
			" probe %lu raw counts min %d max %d, "
			"header ADC min %d max %d (bytes %u/%u), R241 0x%08x 0x%08x 0x%08x.",
			ch + 1, slot, vdiv, vdiv_volts(devc->want[ch].vdiv_idx),
			devc->depth_prog, (unsigned long)devc->prog[ch].probe,
			raw_min, raw_max,
			info->adc_min[ch], info->adc_max[ch],
			info->adc_min_byte[ch], info->adc_max_byte[ch],
			r241[0], r241[1], r241[2]);
		/* A 5 V or 2 V square on this unit stays inside about +/-90
		 * counts. Soak 3's 10x history jump matched counts near 309
		 * scaled as 5 V. Log that mismatch, and a mid-frame level
		 * change, so the next run can tell a bad frame from a join. */
		if (vdiv >= 2.0 && (raw_max > 220 || raw_min < -220))
			sr_info("CH%d raw counts %d..%d do not match the %.4g V range.",
				ch + 1, raw_min, raw_max, vdiv);
		if (high_first_n > 8 && high_second_n > 8) {
			int first_high = (int)(high_first / (int64_t)high_first_n);
			int second_high = (int)(high_second / (int64_t)high_second_n);
			int delta = first_high - second_high;

			if (delta < 0)
				delta = -delta;
			if (delta > 25)
				sr_info("CH%d level step inside the frame: high count %d then %d.",
					ch + 1, first_high, second_high);
		}
	}
}

/* A level change inside a capture can be a real automotive signal.
 * Log a suspicious step. Do not drop the frame for the waveform alone.
 * Stale and transitional frames are already dropped above while settings
 * settle, while a depth change is in flight, and while the front end is
 * still dirty. */
static void log_level_step(const struct sr_dev_inst *sdi,
		const struct vto_frame_info *info, uint32_t n)
{
	struct dev_context *devc = sdi->priv;
	int enabled[VTO_CHANNELS];
	int ch, slot;
	uint32_t i;

	if (n < 64)
		return;
	for (ch = 0; ch < VTO_CHANNELS; ch++)
		enabled[ch] = devc->want[ch].enabled;
	for (ch = 0; ch < VTO_CHANNELS; ch++) {
		int64_t high_first = 0;
		int64_t high_second = 0;
		unsigned high_first_n = 0;
		unsigned high_second_n = 0;
		int first_high, second_high, delta;

		if (!devc->want[ch].enabled)
			continue;
		slot = vto_wave_slot(enabled, info->n_ch, ch);
		if (slot < 0)
			continue;
		for (i = 0; i < n; i += 8) {
			int16_t s;

			if (vto_frame_read_sample(devc->framebuf, VTO_FRAME_BYTES,
					slot, i, info->wave_len, &s) != 0)
				break;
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
			continue;
		first_high = (int)(high_first / (int64_t)high_first_n);
		second_high = (int)(high_second / (int64_t)high_second_n);
		delta = first_high - second_high;
		if (delta < 0)
			delta = -delta;
		if (delta > 25)
			sr_info("CH%d level step inside the frame: high count %d then %d.",
				ch + 1, first_high, second_high);
	}
}

static int handle_frame(const struct sr_dev_inst *sdi)
{
	struct dev_context *devc;
	struct vto_frame_info info;
	uint64_t rate;
	uint32_t n, i;
	int ch, slot;

	devc = sdi->priv;
	if (vto_frame_parse(devc->framebuf, VTO_FRAME_BYTES, &info) != 0) {
		sr_err("EP6 frame is not a valid %u-byte frame.",
			VTO_FRAME_BYTES);
		return SR_ERR_DATA;
	}
	if (!info.wave_valid || info.wave_len == 0) {
		sr_warn("Frame has no samples (flags 0x%04x, wave_len %u).",
			info.flags, info.wave_len);
		return SR_OK;
	}
	/* A frame that arrives after want changed but before the front end
	 * was reprogrammed still belongs to the previous range. Drop it
	 * rather than scaling those counts with the new V/div. */
	if (frontend_dirty(devc)) {
		sr_info("Dropping a frame captured before the new settings were applied.");
		return SR_OK;
	}
	/* Armed only by a setting write that happened while Run was active. */
	if (devc->settle_drop > 0) {
		devc->settle_drop--;
		sr_info("Dropping a frame taken while settings settle.");
		return SR_OK;
	}
	if (devc->depth_inflight > 0) {
		devc->depth_inflight--;
		sr_info("Dropping an in-flight frame after a depth change.");
		return SR_OK;
	}
	if (info.sync != devc->frame_sync)
		sr_dbg("Frame sync %u does not match last R240 counter %u.",
			info.sync, devc->frame_sync);

	/* 100000 is legitimate at 500k and on the 0x0105 short depths, so a
	 * length mismatch alone is not enough to drop the frame. After a
	 * live depth change the in-flight frames are already discarded.
	 * A leftover 100000 frame is dropped only until this depth has
	 * shown the length it actually delivers. */
	if (!vto_keep_wave_len(info.wave_len, (uint32_t)devc->depth_prog,
			devc->last_wave_len, devc->learned_short_100k,
			&devc->stale_100k_drops, &devc->learned_short_100k)) {
		sr_info("Dropping a leftover %u-sample frame after the depth change.",
			info.wave_len);
		return SR_OK;
	}
	devc->last_wave_len = info.wave_len;
	rate = vto_delivered_hz(VTO_ACQ_HZ / (devc->r7_div_prog ? devc->r7_div_prog : 1u), (uint32_t)devc->depth_prog,
			info.wave_len);
	if (rate == 0)
		rate = devc->reported_rate;
	if (!devc->meta_sent || rate != devc->reported_rate) {
		devc->reported_rate = rate;
		send_rate_meta(sdi, rate);
		devc->meta_sent = 1;
		sr_info("Stream sample rate %" PRIu64 " Hz "
			"(acquisition clock %u Hz, depth %" PRIu64
			", %u samples in this frame).",
			rate, (unsigned)VTO_ACQ_HZ, devc->depth_prog,
			info.wave_len);
	}

	n = info.wave_len;
	if (n > VTO_MAX_SAMPLES)
		n = VTO_MAX_SAMPLES;
	if (devc->limits.limit_samples) {
		uint64_t have, lim;

		have = devc->limits.samples_read;
		lim = devc->limits.limit_samples;
		if (have >= lim)
			return SR_OK;
		if (lim - have < n)
			n = (uint32_t)(lim - have);
	}

	log_level_step(sdi, &info, n);

	if (!devc->first_frame_logged || devc->range_log_pending > 0) {
		log_first_frame(sdi, &info, n);
		devc->first_frame_logged = 1;
		if (devc->range_log_pending > 0)
			devc->range_log_pending--;
	}

	if (devc->want[0].enabled && devc->offset_state < 4) {
		int16_t raw_min = 32767;
		int16_t raw_max = -32768;
		double zero = 0.0;
		uint16_t next = devc->r164_ch1;
		uint16_t before = devc->r164_ch1;

		if (devc->offset_state == 1 || devc->offset_state == 3) {
			devc->offset_state++;
			return SR_OK;
		}
		for (i = 0; i < n; i++) {
			int16_t s;

			if (vto_frame_read_sample(devc->framebuf, VTO_FRAME_BYTES,
					0, i, info.wave_len, &s) != 0)
				break;
			if (s < raw_min)
				raw_min = s;
			if (s > raw_max)
				raw_max = s;
		}
		/* A clipped or railed CH1 frame cannot locate 0 V. Moving R164
		 * from that estimate is what left CH1 shifted or pinned. */
		if (info.adc_min_byte[0] == 0 || info.adc_max_byte[0] == 255 ||
				raw_min <= -30000 || raw_max >= 30000) {
			sr_info("CH1 offset check skipped: frame is clipped "
				"(raw %d..%d, header ADC bytes %u/%u).",
				raw_min, raw_max, info.adc_min_byte[0],
				info.adc_max_byte[0]);
			devc->offset_state = 4;
		} else if (!vto_adc_zero_estimate(info.adc_min[0], info.adc_max[0],
				raw_min, raw_max, &zero)) {
			sr_warn("CH1 offset check skipped: raw %d..%d, header ADC %d..%d (bytes %u/%u).",
				raw_min, raw_max, info.adc_min[0], info.adc_max[0],
				info.adc_min_byte[0], info.adc_max_byte[0]);
			if (commit_ch1_r164(sdi, devc->r164_ch1) != SR_OK)
				return SR_ERR_IO;
		} else {
			sr_info("CH1 0 V is at header ADC %.1f (bytes min %u max %u). Target is 0.",
				zero, info.adc_min_byte[0], info.adc_max_byte[0]);
			/*
			 * Count 0 is 0 V only while the lower level still sits
			 * near count 0. The 9f76971 2 V step left 0 V at count
			 * -133, so count 0 was the 5 V high and this estimate
			 * reported a near-zero header. Skip that residual.
			 */
			if (devc->offset_state == 2 &&
					(zero <= -8.0 || zero >= 8.0) &&
					devc->r164_ch1 != devc->offset_code0 &&
					raw_min > -30 && raw_min < 30 &&
					info.adc_min_byte[0] != 0 &&
					info.adc_max_byte[0] != 255) {
				double moved = zero - devc->offset_zero0;
				int dac = (int)devc->r164_ch1 - (int)devc->offset_code0;

				if (moved < -1.0 || moved > 1.0) {
					double per = (double)dac / moved;
					long step;

					if (per < 0.0)
						per = -per;
					step = (long)devc->r164_ch1 +
						(long)(zero * per + (zero >= 0.0 ? 0.5 : -0.5));
					if (step < 0x4000)
						step = 0x4000;
					if (step > 0xc000)
						step = 0xc000;
					next = (uint16_t)step;
					sr_info("CH1 R164 residual slope %.1f codes per ADC.",
						per);
				}
			} else if (zero <= -8.0 || zero >= 8.0) {
				next = vto_r164_for_midscale(devc->r164_ch1, zero,
						devc->want[0].vdiv_idx);
			}
			if (devc->offset_state == 0) {
				devc->offset_code0 = devc->r164_ch1;
				devc->offset_zero0 = zero;
			}
			if (commit_ch1_r164(sdi, next) != SR_OK)
				return SR_ERR_IO;
			sr_info("CH1 R164 committed at 0x%04x so 0 V sits near header ADC 0.",
				next);
		}
		if (devc->offset_state == 0)
			devc->offset_state = 1;
		else if (next != before)
			devc->offset_state = 3;
		else
			devc->offset_state = 4;
		return SR_OK;
	}

	std_session_send_df_frame_begin(sdi);
	slot = 0;
	for (ch = 0; ch < VTO_CHANNELS; ch++) {
		double vdiv;
		int enabled[VTO_CHANNELS];
		int wave_slot;
		int ech;

		if (!devc->prog[ch].enabled)
			continue;
		for (ech = 0; ech < VTO_CHANNELS; ech++)
			enabled[ech] = devc->prog[ech].enabled;
		wave_slot = vto_wave_slot(enabled, info.n_ch, ch);
		if (wave_slot < 0)
			continue;
		/* Scale with the range programmed for this capture. ``want`` can
		 * already name the next V/div while these samples still belong
		 * to the previous range. */
		vdiv = vdiv_volts(devc->prog[ch].vdiv_idx);
		{
			for (i = 0; i < n; i++) {
				int16_t s;

				if (vto_frame_read_sample(devc->framebuf, VTO_FRAME_BYTES,
						wave_slot, i, info.wave_len, &s) != 0) {
					sr_err("Sample %u of slot %d is outside the frame.",
						i, wave_slot);
					return SR_ERR_DATA;
				}
				devc->samples[i] = (float)vto_sample_to_volts(s, vdiv,
						(double)devc->prog[ch].probe);
			}
		}
		send_analog(sdi, devc->ch[ch], devc->samples, n,
				devc->prog[ch].coupling);
		slot++;
	}
	if (slot != info.n_ch)
		sr_dbg("Header channel count %d, enabled slots sent %d.",
			info.n_ch, slot);
	std_session_send_df_frame_end(sdi);
	sr_sw_limits_update_samples_read(&devc->limits, n);
	sr_sw_limits_update_frames_read(&devc->limits, 1);
	devc->frames_got++;
	sr_spew("Frame %d: %u samples, %d channels.",
		devc->frames_got, n, slot);
	return SR_OK;
}

static int read_exact(libusb_device_handle *hdl, uint8_t ep,
		uint8_t *buf, int len, int timeout)
{
	int got;

	got = 0;
	while (got < len) {
		int transferred, ret;

		transferred = 0;
		ret = libusb_bulk_transfer(hdl, ep, buf + got, len - got,
				&transferred, timeout);
		if (ret == LIBUSB_ERROR_TIMEOUT && transferred == 0)
			return ret;
		if (ret != 0 && ret != LIBUSB_ERROR_TIMEOUT)
			return ret;
		if (transferred <= 0)
			return LIBUSB_ERROR_IO;
		got += transferred;
	}
	return 0;
}

static void drain_in(libusb_device_handle *hdl, uint8_t ep, const char *name)
{
	uint8_t buf[65536];
	int dumped, i;

	dumped = 0;
	for (i = 0; i < 40; i++) {
		int transferred, ret;

		transferred = 0;
		ret = libusb_bulk_transfer(hdl, ep, buf, sizeof(buf),
				&transferred, 200);
		if ((ret == LIBUSB_ERROR_TIMEOUT && transferred == 0) ||
				(ret != 0 && ret != LIBUSB_ERROR_TIMEOUT))
			break;
		if (transferred <= 0)
			break;
		dumped += transferred;
	}
	if (dumped)
		sr_info("Discarded %d stale bytes from %s.", dumped, name);
}

static void clear_in(libusb_device_handle *hdl, uint8_t ep)
{
	int ret;

	ret = libusb_clear_halt(hdl, ep);
	if (ret != 0)
		sr_dbg("clear_halt on ep 0x%02x: %s.", ep,
			libusb_error_name(ret));
}

/*
 * Read EP6 until it is idle, or until a whole number of frames have been
 * taken while the FPGA is still sending.
 *
 * 2,012,160 bytes is one frame (30 * 65536 + 46080). It is also
 * 5 * 402432, which is not a second frame size and not this drain's
 * cap. The old loop stopped after 40 * 65536 = 2,621,440 bytes, which
 * is mid-frame, so a Stop that had not quenched the stream yet left
 * the FX2 FIFO misaligned. The 11 Dec 2026 warm-open log discarded
 * exactly 2,012,160 and then EP4's drain waited its 200 ms timeout:
 * Stop had already quenched EP6 after one frame. Returning idle in
 * that case is success. Hitting the cap while bytes are still arriving
 * is the failure the caller retries with another Stop.
 *
 * A partial read that then goes idle is also success. Those bytes have
 * been consumed, so the next frame the FPGA pushes starts at offset 0.
 */
#define VTO_DRAIN_FRAMES	8

static int drain_ep6(libusb_device_handle *hdl)
{
	uint8_t buf[65536];
	size_t cap;
	int dumped, pipes;

	cap = (size_t)VTO_DRAIN_FRAMES * (size_t)VTO_FRAME_BYTES;
	dumped = 0;
	pipes = 0;
	while ((size_t)dumped < cap) {
		int transferred, ret, chunk;

		chunk = (int)sizeof(buf);
		if ((size_t)chunk > cap - (size_t)dumped)
			chunk = (int)(cap - (size_t)dumped);
		transferred = 0;
		ret = libusb_bulk_transfer(hdl, VTO_EP_DATA, buf, chunk,
				&transferred, 200);
		if (ret == LIBUSB_ERROR_PIPE) {
			if (++pipes > 3) {
				sr_warn("EP6 stalled during drain.");
				return SR_ERR;
			}
			clear_in(hdl, VTO_EP_DATA);
			continue;
		}
		if (ret == LIBUSB_ERROR_TIMEOUT && transferred > 0) {
			dumped += transferred;
			continue;
		}
		if (ret != 0 || transferred <= 0) {
			if (ret != 0 && ret != LIBUSB_ERROR_TIMEOUT) {
				sr_warn("EP6 drain: %s.", libusb_error_name(ret));
				return SR_ERR;
			}
			break;
		}
		dumped += transferred;
	}
	if (dumped && vto_ep6_on_frame((size_t)dumped))
		sr_info("Discarded %d stale bytes from EP6 (%u frame%s).",
			dumped,
			(unsigned)((size_t)dumped / VTO_FRAME_BYTES),
			(size_t)dumped == VTO_FRAME_BYTES ? "" : "s");
	else if (dumped)
		sr_info("Discarded %d stale bytes from EP6.", dumped);
	if ((size_t)dumped >= cap) {
		sr_warn("EP6 drain hit the %u-frame cap while the FPGA "
			"was still sending.", VTO_DRAIN_FRAMES);
		return SR_ERR;
	}
	if (dumped && !vto_ep6_on_frame((size_t)dumped))
		sr_info("EP6 drain consumed a partial frame. The endpoint "
			"is idle, so the next Run starts on a frame boundary.");
	return SR_OK;
}

/* Stop has been sent. Wait out the in-flight frame, then resync. */
static int drain_after_stop(libusb_device_handle *hdl)
{
	int ret;

	g_usleep(150 * 1000);
	ret = drain_ep6(hdl);
	drain_in(hdl, VTO_EP_STATUS, "EP4");
	/*
	 * clear_halt does not flush the FIFO. It clears a stall left by a
	 * reader that was killed, and it resets the data toggle. A toggle
	 * left by a cancelled EP6 read makes the next Run look empty after
	 * the one frame the FX2 had already queued. Call it only once the
	 * drain has gone idle.
	 */
	clear_in(hdl, VTO_EP_DATA);
	clear_in(hdl, VTO_EP_STATUS);
	return ret;
}

static int stop_and_resync(const struct sr_dev_inst *sdi)
{
	libusb_device_handle *hdl;
	int attempt;

	hdl = vto_hdl(sdi);
	if (!hdl)
		return SR_ERR_DEV_CLOSED;
	for (attempt = 0; attempt < 2; attempt++) {
		if (send_r240(sdi, 0x11, 0) != SR_OK)
			return SR_ERR_IO;
		if (drain_after_stop(hdl) == SR_OK)
			return SR_OK;
		sr_warn("EP6 still streaming after Stop.");
	}
	sr_err("EP6 did not go idle after Stop.");
	return SR_ERR_IO;
}

static int warm_stop(const struct sr_dev_inst *sdi)
{
	libusb_device_handle *hdl;
	unsigned counters[2];
	unsigned i;

	hdl = vto_hdl(sdi);
	if (!hdl)
		return SR_ERR_DEV_CLOSED;
	/*
	 * Counter 2 sits immediately before the replay's first R240
	 * counter (3). Counter 1 is only used when the first Stop does
	 * not quench EP6. replay_init() then loads r240_next from the
	 * blob (79 on this sequence), so neither value is remembered.
	 * Replaying while EP6 is still streaming is the warm-open stall,
	 * so give up rather than start that replay.
	 */
	counters[0] = VTO_WARM_STOP_COUNTER;
	counters[1] = 1;
	for (i = 0; i < 2; i++) {
		uint32_t word;

		word = vto_r240_pack(counters[i], 0x11, 0);
		sr_info("Warm reopen: Stop (R240 counter %u) before the init replay.",
			counters[i]);
		if (send_fpga(sdi, 240, &word, 1) != SR_OK)
			return SR_ERR_IO;
		if (drain_after_stop(hdl) == SR_OK)
			return SR_OK;
		sr_warn("EP6 still streaming after the warm-open Stop.");
	}
	sr_err("EP6 did not go idle before the init replay.");
	return SR_ERR_IO;
}

static void log_battery(struct dev_context *devc)
{
	int present;

	if (!devc->battery.have_level && !devc->battery.have_charge)
		return;
	present = devc->battery.present;
	if (devc->battery.have_charge &&
			devc->battery.charge != devc->battery_logged_charge)
		sr_info("VTO charge byte=%d charging=%d",
			devc->battery.charge, devc->battery.charging);
	if (devc->battery.have_level &&
			devc->battery.level == devc->battery_logged_level &&
			devc->battery.charge == devc->battery_logged_charge &&
			present == devc->battery_logged_present)
		return;
	sr_info("VTO battery level=%d charge=%d charging=%d present=%d",
		devc->battery.have_level ? devc->battery.level : -1,
		devc->battery.have_charge ? devc->battery.charge : -1,
		devc->battery.charging, present);
	devc->battery_logged_level = devc->battery.have_level ?
		devc->battery.level : -1;
	devc->battery_logged_charge = devc->battery.have_charge ?
		devc->battery.charge : -1;
	devc->battery_logged_present = present;
}

static void read_ep4_status(const struct sr_dev_inst *sdi)
{
	struct dev_context *devc;
	libusb_device_handle *hdl;
	int i;

	devc = sdi->priv;
	hdl = vto_hdl(sdi);
	if (!hdl)
		return;
	for (i = 0; i < 8; i++) {
		uint8_t st[512];
		int transferred, ret;

		transferred = 0;
		ret = libusb_bulk_transfer(hdl, VTO_EP_STATUS, st, sizeof(st),
				&transferred, 2);
		if (ret == LIBUSB_ERROR_TIMEOUT && transferred == 0)
			break;
		if (ret != 0 && ret != LIBUSB_ERROR_TIMEOUT)
			break;
		if (transferred < (int)VTO_EP4_BYTES)
			continue;
		if (vto_ep4_apply(st, (size_t)transferred, &devc->battery))
			log_battery(devc);
	}
}

static void maybe_poll_battery(const struct sr_dev_inst *sdi)
{
	struct dev_context *devc;
	gint64 now;
	uint8_t pkt[8];
	unsigned n;

	devc = sdi->priv;
	now = g_get_monotonic_time();
	if (devc->battery_next_us == 0)
		devc->battery_next_us = devc->acq_started_us + VTO_BATTERY_FIRST_US;
	if (now < devc->battery_next_us)
		return;
	n = vto_mcu_charge_poll(pkt, sizeof(pkt));
	if (n && send_bytes_cmd(sdi, VTO_CMD_MCU, pkt, n) != SR_OK)
		sr_dbg("Charge poll was not sent.");
	n = vto_mcu_battery_poll(pkt, sizeof(pkt));
	if (n && send_bytes_cmd(sdi, VTO_CMD_MCU, pkt, n) != SR_OK)
		sr_dbg("Battery poll was not sent.");
	devc->battery_next_us = now + VTO_BATTERY_POLL_US;
}

static int frontend_dirty(const struct dev_context *devc)
{
	const struct vto_tb_step *step;
	uint32_t div;
	int ch;

	if (devc->depth_want != devc->depth_prog)
		return 1;
	step = vto_timebase_get((unsigned)devc->tb_idx);
	div = step ? step->r7 : 1u;
	if (div != devc->r7_div_prog)
		return 1;
	if (devc->src_want != devc->src_prog ||
			devc->slope_want != devc->slope_prog ||
			devc->mode_want != devc->mode_prog ||
			devc->level_want != devc->level_prog ||
			devc->level_set != devc->level_prog_set)
		return 1;
	for (ch = 0; ch < VTO_CHANNELS; ch++) {
		if (devc->want[ch].vdiv_idx != devc->prog[ch].vdiv_idx)
			return 1;
		if (devc->want[ch].coupling != devc->prog[ch].coupling)
			return 1;
		if (devc->want[ch].enabled != devc->prog[ch].enabled)
			return 1;
		if (devc->want[ch].probe != devc->prog[ch].probe)
			return 1;
	}
	return 0;
}

static int arm_next_frame(const struct sr_dev_inst *sdi)
{
	struct dev_context *devc;
	int param;

	devc = sdi->priv;
	param = vto_next_arm_param(devc->mode_prog);
	if (param < 0)
		return SR_OK;
	sr_dbg("Arming the next frame (R240 0x11 param %d).", param);
	return send_r240(sdi, 0x11, (unsigned)param);
}

static void finish_acq(const struct sr_dev_inst *sdi)
{
	struct dev_context *devc;
	struct drv_context *drvc;

	devc = sdi->priv;
	if (devc->acq_state == VTO_ACQ_IDLE)
		return;
	send_r240(sdi, 0x11, 0);
	drvc = sdi->driver->context;
	if (devc->source_added && sdi->session) {
		usb_source_remove(sdi->session, drvc->sr_ctx);
		devc->source_added = 0;
	}
	if (devc->header_sent) {
		std_session_send_df_end(sdi);
		devc->header_sent = 0;
	}
	devc->acq_state = VTO_ACQ_IDLE;
	devc->stop_requested = 0;
	sr_info("Acquisition stopped after %d frames.", devc->frames_got);
}

static int receive_data(int fd, int revents, void *cb_data)
{
	const struct sr_dev_inst *sdi;
	struct dev_context *devc;
	struct drv_context *drvc;
	struct timeval tv;
	libusb_device_handle *hdl;
	int len, ret;

	(void)fd;
	(void)revents;

	sdi = cb_data;
	devc = sdi->priv;
	drvc = sdi->driver->context;
	tv.tv_sec = 0;
	tv.tv_usec = 0;
	libusb_handle_events_timeout(drvc->sr_ctx->libusb_ctx, &tv);

	if (devc->stop_requested || devc->acq_state != VTO_ACQ_RUNNING) {
		finish_acq(sdi);
		return TRUE;
	}

	hdl = vto_hdl(sdi);
	if (!hdl) {
		devc->stop_requested = 1;
		return TRUE;
	}

	/* Apply a live change only between frames. A partial EP6 read stays
	 * in framebuf, and reprogramming mid-frame would mix two ranges. */
	if (devc->piece == 0 && frontend_dirty(devc)) {
		if (apply_settings(sdi) != SR_OK) {
			sr_err("Could not apply a live setting change.");
			devc->stop_requested = 1;
			return TRUE;
		}
		/* Same latch acquisition_start uses after apply_settings. */
		if (send_r240(sdi, 0x55, 0) != SR_OK) {
			sr_err("Could not latch a live setting change.");
			devc->stop_requested = 1;
			return TRUE;
		}
		sr_info("Live settings applied.");
		/* A V/div write ends in R240 0x33. Soak 3 then sat about 9 s
		 * with no frames. The frame armed before that write is gone,
		 * and 0x55 alone does not arm the next one. */
		if (arm_next_frame(sdi) != SR_OK) {
			sr_err("Could not re-arm after a live setting change.");
			devc->stop_requested = 1;
			return TRUE;
		}
	}

	/* Parse EP4 instead of discarding it, then keep the endpoint empty. */
	maybe_poll_battery(sdi);
	read_ep4_status(sdi);

	/*
	 * Read every remaining piece of this frame before returning.
	 * The session poll is 50 ms. One piece per wakeup is
	 * 31 * 50 ms, the ~1.7 s Frame #1 in the warm-reopen log, and
	 * it leaves EP6 with no URB posted between pieces. The capture
	 * path that streams reads 30 * 65536 + 46080 back to back.
	 */
	while (devc->piece < VTO_EP6_PIECES) {
		if (devc->stop_requested)
			return TRUE;
		len = vto_ep6_piece_len(devc->piece);
		ret = read_exact(hdl, VTO_EP_DATA, devc->framebuf + devc->filled,
				len, VTO_PIECE_TIMEOUT_MS);
		if (ret == LIBUSB_ERROR_TIMEOUT) {
			devc->timeouts++;
			if (devc->piece != 0 && devc->timeouts >= 3) {
				sr_warn("Lost the rest of a frame. Resyncing.");
				devc->piece = 0;
				devc->filled = 0;
				devc->timeouts = 0;
			}
			if (devc->piece == 0 && devc->timeouts >= 8 &&
					(devc->frames_got > 0 ||
					 devc->mode_prog == VTO_MODE_AUTO)) {
				if (devc->frames_got == 0)
					sr_err("No frames arrived in auto mode. "
						"The scope may still be stopped, or the "
						"init sequence did not arm the FPGA.");
				else
					sr_err("EP6 stopped after %d frame(s). "
						"The next Run did not arm another frame.",
						devc->frames_got);
				devc->stop_requested = 1;
			} else if (devc->mode_prog != VTO_MODE_AUTO &&
					devc->frames_got == 0 &&
					(devc->timeouts % 5) == 0) {
				sr_info("Waiting for a trigger.");
			}
			return TRUE;
		}
		if (ret != 0) {
			sr_err("EP6 read failed: %s.", libusb_error_name(ret));
			devc->stop_requested = 1;
			return TRUE;
		}
		devc->timeouts = 0;
		devc->filled += (size_t)len;
		devc->piece++;
	}

	devc->piece = 0;
	devc->filled = 0;
	if (handle_frame(sdi) != SR_OK) {
		devc->stop_requested = 1;
		return TRUE;
	}
	if (sr_sw_limits_check(&devc->limits)) {
		devc->stop_requested = 1;
		return TRUE;
	}
	/*
	 * One Run after Stop delivers a single frame, then EP6 NAKs.
	 * Arm the next one before this callback returns. A capture that
	 * has already hit its sample or frame limit does not get here.
	 */
	if (arm_next_frame(sdi) != SR_OK)
		devc->stop_requested = 1;
	return TRUE;
}

SR_PRIV int vto_acquisition_start(const struct sr_dev_inst *sdi)
{
	struct dev_context *devc;
	struct drv_context *drvc;
	unsigned run_param;
	int ret;

	devc = sdi->priv;
	if (!devc->ready || !vto_hdl(sdi)) {
		sr_err("Scope is not open.");
		return SR_ERR;
	}
	if (!devc->framebuf)
		devc->framebuf = g_malloc(VTO_FRAME_BYTES);
	if (!devc->samples)
		devc->samples = g_malloc(sizeof(float) * VTO_MAX_SAMPLES);

	snapshot_channels(sdi);
	/*
	 * apply_settings() below runs while the scope is stopped, then
	 * Run. Frame #1 is captured after those writes. The front-end
	 * sequence already waits 3 ms when a V/div step crosses a relay
	 * group and 20 ms after every V/div write, so a pre-Run change
	 * does not need another delay and must not drop Frame #1. Channel
	 * enable (-C CH1) is not a front-end change. settle_drop stays
	 * armed for a change applied during Run.
	 */
	devc->settle_drop = vto_settle_drop_count(frontend_dirty(devc), 0);
	/*
	 * Stop, drain EP6 to idle, clear a halt, then program R48/R55
	 * (apply_settings sees the replay's CH4 image) and latch with
	 * R240 0x55 before Run. That Run arms one frame. receive_data()
	 * sends Run or Single again after each frame when the session
	 * still wants more.
	 */
	if (stop_and_resync(sdi) != SR_OK)
		return SR_ERR_IO;
	/* Each Run follows Stop. Pulse the relays again so CH2-CH4 cannot
	 * stay in the init low group while the requested range is 5 V or 10 V. */
	devc->relay_latched = 0;
	ret = apply_settings(sdi);
	if (ret != SR_OK)
		return ret;
	if (send_r240(sdi, 0x55, 0) != SR_OK)
		return SR_ERR_IO;
	run_param = (devc->mode_prog == VTO_MODE_SINGLE) ? 2 : 1;
	if (send_r240(sdi, 0x11, run_param) != SR_OK)
		return SR_ERR_IO;

	devc->filled = 0;
	devc->piece = 0;
	devc->timeouts = 0;
	devc->frames_got = 0;
	devc->meta_sent = 0;
	devc->header_sent = 0;
	devc->first_frame_logged = 0;
	devc->stop_requested = 0;
	devc->offset_state = 0;
	devc->acq_state = VTO_ACQ_RUNNING;
	vto_battery_clear(&devc->battery);
	devc->acq_started_us = g_get_monotonic_time();
	devc->battery_next_us = devc->acq_started_us + VTO_BATTERY_FIRST_US;
	devc->battery_logged_level = -1;
	devc->battery_logged_charge = -1;
	devc->battery_logged_present = -1;
	sr_sw_limits_acquisition_start(&devc->limits);

	drvc = sdi->driver->context;
	ret = usb_source_add(sdi->session, drvc->sr_ctx, 50,
			receive_data, (void *)sdi);
	if (ret != SR_OK) {
		devc->acq_state = VTO_ACQ_IDLE;
		return ret;
	}
	devc->source_added = 1;
	std_session_send_df_header(sdi);
	devc->header_sent = 1;
	return SR_OK;
}

SR_PRIV int vto_acquisition_stop(struct sr_dev_inst *sdi)
{
	struct dev_context *devc;

	devc = sdi->priv;
	devc->stop_requested = 1;
	if (!devc->source_added)
		finish_acq(sdi);
	return SR_OK;
}

SR_PRIV void vto_dev_clear(void *priv)
{
	struct dev_context *devc;

	devc = priv;
	if (!devc)
		return;
	g_free(devc->framebuf);
	devc->framebuf = NULL;
	g_free(devc->samples);
	devc->samples = NULL;
}
