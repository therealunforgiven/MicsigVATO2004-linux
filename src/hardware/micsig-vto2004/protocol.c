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
 * CH2-CH4 at 5 V/div, 500k depth, register 7 = {1, 1}. Later V/div and
 * timebase changes use the tables in frame.c. Calibration EEPROM is
 * read with control IN 0xB5 and never written.
 *
 * Never writes the EEPROM (control OUT 0xB5) and never sends command
 * type 0x0303330B (the unlock).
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
#define VTO_CMD_ADC		0x03033301u
#define VTO_CMD_SHIFT		0x03033309u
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
	ch->vdiv_idx = (which == 0) ? VTO_VDIV_1 : VTO_VDIV_5;
	ch->coupling = VTO_COUP_DC;
	ch->enabled = 1;
	ch->probe = 10;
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
	/* Recorded R48 source field is 3. See docs/OPEN-QUESTIONS.md. */
	devc->src_want = 3;
	devc->src_prog = 3;
	devc->mode_want = VTO_MODE_AUTO;
	devc->mode_prog = VTO_MODE_AUTO;
	devc->r55[0] = 0;
	devc->r55[1] = 0;
	devc->r55[2] = 0;
	devc->r55[3] = 0x80e580e5u;
	devc->r55[4] = 0;
	devc->r0_prog = VTO_R0_BASE;
	devc->reported_rate = vto_delivered_hz(VTO_ACQ_HZ,
			VTO_DEPTH_CONFIRMED, VTO_DEPTH_CONFIRMED / 5u);
}

static libusb_device_handle *vto_hdl(const struct sr_dev_inst *sdi)
{
	struct sr_usb_dev_inst *usb;

	usb = sdi->conn;
	if (!usb)
		return NULL;
	return usb->devhdl;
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
	if (send_r240(sdi, 0x11, 0) != SR_OK)
		goto err;
	drain_in(hdl, VTO_EP_DATA, "EP6");
	drain_in(hdl, VTO_EP_STATUS, "EP4");
	devc->ready = 1;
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

static int prog_shift(const struct sr_dev_inst *sdi)
{
	struct dev_context *devc;
	uint8_t wire[4], cur[4], pulse[4];
	int ch, changed, cross;

	devc = sdi->priv;
	changed = 0;
	cross = 0;
	for (ch = 0; ch < VTO_CHANNELS; ch++) {
		wire[ch] = vto_shift_byte(devc->want[ch].vdiv_idx,
				devc->want[ch].coupling, devc->want[ch].enabled);
		cur[ch] = vto_shift_byte(devc->prog[ch].vdiv_idx,
				devc->prog[ch].coupling, devc->prog[ch].enabled);
		/*
		 * Channels that stay in their relay group keep the byte
		 * already on the scope during the pulse, so a crossing
		 * neighbour does not drop their coupling.
		 */
		pulse[ch] = cur[ch];
		if (wire[ch] != cur[ch])
			changed = 1;
		if (vto_vdiv_relay_cross(devc->prog[ch].vdiv_idx,
				devc->want[ch].vdiv_idx)) {
			pulse[ch] = vto_relay_pulse_byte(devc->want[ch].vdiv_idx);
			cross = 1;
		}
	}
	if (!changed && !cross)
		return SR_OK;
	/*
	 * Crossing 5–200 mV and 500 mV–10 V: relay-only bits, ~3 ms, then
	 * the idle byte with both relay bits set. Same-group steps (including
	 * the captured 1 V / 2 V / 5 V changes) send the idle byte once.
	 * 200 mV and 10 V can share an idle byte, so the pulse is based on
	 * the group, not on the idle byte changing.
	 */
	if (cross) {
		if (send_bytes_cmd(sdi, VTO_CMD_SHIFT, pulse, 4) != SR_OK)
			return SR_ERR_IO;
		g_usleep(3000);
	}
	return send_bytes_cmd(sdi, VTO_CMD_SHIFT, wire, 4);
}

static int prog_adc(const struct sr_dev_inst *sdi)
{
	struct dev_context *devc;
	int want_idx[4], prog_idx[4], ch, changed;
	uint16_t value;
	uint8_t payload[4];

	devc = sdi->priv;
	changed = 0;
	for (ch = 0; ch < VTO_CHANNELS; ch++) {
		want_idx[ch] = devc->want[ch].vdiv_idx;
		prog_idx[ch] = devc->prog[ch].vdiv_idx;
		if (want_idx[ch] != prog_idx[ch])
			changed = 1;
	}
	if (!changed)
		return SR_OK;
	value = vto_adc_2a(want_idx);
	payload[0] = 0x2a;
	payload[1] = (uint8_t)(value >> 8);
	payload[2] = (uint8_t)value;
	payload[3] = 0;
	return send_bytes_cmd(sdi, VTO_CMD_ADC, payload, 4);
}

static int prog_ch1_offset(const struct sr_dev_inst *sdi)
{
	struct dev_context *devc;
	uint32_t r164[2], r12[4];
	uint16_t dac;
	uint32_t word0;
	float gain;
	int ok, gain_ok, ret;

	devc = sdi->priv;
	if (devc->want[0].vdiv_idx == devc->prog[0].vdiv_idx)
		return SR_OK;
	dac = vto_cal_r164(&devc->cal, 0, devc->want[0].vdiv_idx, &ok);
	gain = vto_cal_gain(&devc->cal, 0, devc->want[0].vdiv_idx, &gain_ok);
	word0 = vto_ch1_r12_word(devc->want[0].vdiv_idx, gain, gain_ok);
	/*
	 * R164 and R12 are one pair. Writing the 200 mV EEPROM code while
	 * R12 stayed at the 1 V word moved the trace by about 3.6 divisions
	 * (samples near -200) even though the pixel span scaled with the
	 * attenuator. Ranges without both a plausible DAC code and an R12
	 * word keep the last pair.
	 */
	if (!ok || !word0 || !vto_r164_in_range(dac)) {
		sr_warn("No offset/gain pair for this V/div. Leaving R164 and R12.");
		return SR_OK;
	}
	/* Word 0 and the low half of word 1 are the captured CH1 packing. */
	r164[0] = 0x84488e71u;
	r164[1] = 0x00008187u | ((uint32_t)dac << 16);
	ret = send_fpga(sdi, 164, r164, 2);
	if (ret != SR_OK)
		return ret;
	r12[0] = word0;
	r12[1] = 0x09140940u;
	r12[2] = 0x090c184du;
	r12[3] = 0x091c486cu;
	return send_fpga(sdi, 12, r12, 4);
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
	return send_fpga(sdi, 48, regs, 4);
}

static int prog_level(const struct sr_dev_inst *sdi)
{
	struct dev_context *devc;
	double vdiv, probe;
	int src;
	uint32_t words[5];
	uint16_t code;

	devc = sdi->priv;
	if (!devc->level_set && devc->slope_want == devc->slope_prog &&
			devc->mode_want == devc->mode_prog)
		return SR_OK;
	if (devc->level_prog_set && devc->level_want == devc->level_prog &&
			devc->src_want == devc->src_prog &&
			devc->want[devc->src_want].vdiv_idx == devc->prog[devc->src_want].vdiv_idx &&
			devc->want[devc->src_want].probe == devc->prog[devc->src_want].probe)
		return SR_OK;
	src = devc->src_want;
	if (src < 0 || src > 3)
		src = 0;
	vdiv = vdiv_volts(devc->want[src].vdiv_idx);
	probe = (double)devc->want[src].probe;
	code = vto_r55_level_code(devc->level_set ? devc->level_want : 0.0, vdiv, probe);
	memcpy(words, devc->r55, sizeof(words));
	words[src] = (words[src] & 0xffff0000u) | code;
	words[3] = 0x80e580e5u;
	sr_info("Trigger level %.3f V (vdiv %.1f V, probe %lux) -> R55[%d]=0x%04x, hyst=0x%08x.",
		devc->level_want, vdiv, (unsigned long)devc->want[src].probe,
		src, code, words[3]);
	if (send_fpga(sdi, 55, words, 5) != SR_OK)
		return SR_ERR_IO;
	memcpy(devc->r55, words, sizeof(words));
	return SR_OK;
}

static int apply_settings(const struct sr_dev_inst *sdi)
{
	struct dev_context *devc;
	int ch, ret;

	devc = sdi->priv;
	ret = prog_acquisition(sdi);
	if (ret != SR_OK)
		return ret;
	ret = prog_ch1_offset(sdi);
	if (ret != SR_OK)
		return ret;
	ret = prog_adc(sdi);
	if (ret != SR_OK)
		return ret;
	ret = prog_shift(sdi);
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
	if (devc->settle_drop > 0) {
		devc->settle_drop--;
		sr_info("Dropping a frame taken while settings settle.");
		return SR_OK;
	}
	if (info.sync != devc->frame_sync)
		sr_dbg("Frame sync %u does not match last R240 counter %u.",
			info.sync, devc->frame_sync);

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

	std_session_send_df_frame_begin(sdi);
	slot = 0;
	for (ch = 0; ch < VTO_CHANNELS; ch++) {
		double vdiv;

		if (!devc->want[ch].enabled)
			continue;
		if (slot >= info.n_ch)
			break;
		vdiv = vdiv_volts(devc->want[ch].vdiv_idx);
		for (i = 0; i < n; i++) {
			int16_t s;

			if (vto_frame_read_sample(devc->framebuf, VTO_FRAME_BYTES,
					slot, i, info.wave_len, &s) != 0) {
				sr_err("Sample %u of slot %d is outside the frame.",
					i, slot);
				return SR_ERR_DATA;
			}
			devc->samples[i] = (float)vto_sample_to_volts(s, vdiv,
					(double)devc->want[ch].probe);
		}
		send_analog(sdi, devc->ch[ch], devc->samples, n,
				devc->want[ch].coupling);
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

static int piece_len(int piece)
{
	if (piece < 30)
		return 65536;
	return 46080;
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

	/* Keep the status endpoint from filling up. */
	{
		uint8_t st[512];
		int transferred = 0;

		libusb_bulk_transfer(hdl, VTO_EP_STATUS, st, sizeof(st),
				&transferred, 1);
	}

	len = piece_len(devc->piece);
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
		if (devc->frames_got == 0 && devc->piece == 0 &&
				devc->mode_prog == VTO_MODE_AUTO &&
				devc->timeouts >= 8) {
			sr_err("No frames arrived in auto mode. "
				"The scope may still be stopped, or the "
				"init sequence did not arm the FPGA.");
			devc->stop_requested = 1;
		} else if (devc->mode_prog != VTO_MODE_AUTO &&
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
	if (devc->piece < 31)
		return TRUE;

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
	if (devc->mode_prog == VTO_MODE_SINGLE)
		send_r240(sdi, 0x11, 2);
	return TRUE;
}

SR_PRIV int vto_acquisition_start(const struct sr_dev_inst *sdi)
{
	struct dev_context *devc;
	struct drv_context *drvc;
	libusb_device_handle *hdl;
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
	ret = apply_settings(sdi);
	if (ret != SR_OK)
		return ret;
	/* Latch register writes, then run or single. */
	if (send_r240(sdi, 0x55, 0) != SR_OK)
		return SR_ERR_IO;
	hdl = vto_hdl(sdi);
	drain_in(hdl, VTO_EP_DATA, "EP6");
	drain_in(hdl, VTO_EP_STATUS, "EP4");
	run_param = (devc->mode_prog == VTO_MODE_SINGLE) ? 2 : 1;
	if (send_r240(sdi, 0x11, run_param) != SR_OK)
		return SR_ERR_IO;

	devc->filled = 0;
	devc->piece = 0;
	devc->timeouts = 0;
	devc->frames_got = 0;
	devc->settle_drop = 3;
	devc->meta_sent = 0;
	devc->header_sent = 0;
	devc->stop_requested = 0;
	devc->acq_state = VTO_ACQ_RUNNING;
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
