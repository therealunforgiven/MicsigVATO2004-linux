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

#include <config.h>
#include <stdint.h>
#include <glib.h>
#include <libusb.h>
#include <libsigrok/libsigrok.h>
#include "libsigrok-internal.h"
#include "protocol.h"

static const uint32_t scanopts[] = {
	SR_CONF_CONN,
};

static const uint32_t drvopts[] = {
	SR_CONF_OSCILLOSCOPE,
};

static const uint32_t devopts[] = {
	SR_CONF_CONTINUOUS,
	SR_CONF_LIMIT_FRAMES | SR_CONF_GET | SR_CONF_SET,
	SR_CONF_LIMIT_SAMPLES | SR_CONF_GET | SR_CONF_SET,
	SR_CONF_LIMIT_MSEC | SR_CONF_GET | SR_CONF_SET,
	SR_CONF_SAMPLERATE | SR_CONF_GET | SR_CONF_SET | SR_CONF_LIST,
	SR_CONF_TIMEBASE | SR_CONF_GET | SR_CONF_SET | SR_CONF_LIST,
	SR_CONF_NUM_HDIV | SR_CONF_GET,
	SR_CONF_NUM_VDIV | SR_CONF_GET,
	SR_CONF_BUFFERSIZE | SR_CONF_GET | SR_CONF_SET | SR_CONF_LIST,
	SR_CONF_CAPTURE_RATIO | SR_CONF_GET,
	SR_CONF_TRIGGER_SOURCE | SR_CONF_GET | SR_CONF_SET | SR_CONF_LIST,
	SR_CONF_TRIGGER_SLOPE | SR_CONF_GET | SR_CONF_SET | SR_CONF_LIST,
	SR_CONF_TRIGGER_LEVEL | SR_CONF_GET | SR_CONF_SET,
	SR_CONF_DEVICE_MODE | SR_CONF_GET | SR_CONF_SET | SR_CONF_LIST,
};

static const uint32_t devopts_cg[] = {
	SR_CONF_VDIV | SR_CONF_GET | SR_CONF_SET | SR_CONF_LIST,
	SR_CONF_COUPLING | SR_CONF_GET | SR_CONF_SET | SR_CONF_LIST,
	SR_CONF_PROBE_FACTOR | SR_CONF_GET | SR_CONF_SET | SR_CONF_LIST,
};

static const char *channel_names[] = {
	"CH1", "CH2", "CH3", "CH4",
};

/* Confirmed delivered rate at depth 500k (250 MSa/s clock, depth/5 samples). */
static const uint64_t samplerates[] = {
	SR_MHZ(50),
};

static int vdiv_find(GVariant *data)
{
	uint64_t p, q;

	g_variant_get(data, "(tt)", &p, &q);
	return vto_vdiv_find(p, q);
}

static int timebase_find(GVariant *data)
{
	uint64_t p, q;

	g_variant_get(data, "(tt)", &p, &q);
	return vto_timebase_find(p, q);
}

static GVariant *vdiv_list(void)
{
	uint64_t table[VTO_VDIV_COUNT][2];
	unsigned i, n;

	n = vto_vdiv_count();
	for (i = 0; i < n; i++) {
		const struct vto_vdiv_info *d = vto_vdiv_get(i);

		table[i][0] = d->num;
		table[i][1] = d->den;
	}
	return std_gvar_tuple_array(table, n);
}

static GVariant *timebase_list(void)
{
	uint64_t table[16][2];
	unsigned i, n;

	n = vto_timebase_count();
	if (n > 16)
		n = 16;
	for (i = 0; i < n; i++) {
		const struct vto_tb_step *s = vto_timebase_get(i);

		table[i][0] = s->num;
		table[i][1] = s->den;
	}
	return std_gvar_tuple_array(table, n);
}

static const uint64_t depths[] = {
	1000, 2500, 5000, 10000, 25000, 50000, 100000, 500000,
};

static const uint64_t probe_factors[] = {
	1, 2, 5, 10, 20, 50, 100,
};

static const char *trigger_sources[] = {
	"CH1", "CH2", "CH3", "CH4",
};

static const char *trigger_slopes[] = {
	"r", "f", "e",
};

static const char *couplings[] = {
	"DC", "AC", "GND",
};

/* device_mode is the trigger sweep. libsigrok has no sweep-mode key. */
static const char *device_modes[] = {
	"Auto", "Normal", "Single",
};

static uint64_t gcd_u64(uint64_t a, uint64_t b)
{
	while (b) {
		uint64_t t = a % b;

		a = b;
		b = t;
	}
	return a ? a : 1;
}

static int cg_index(const struct sr_dev_inst *sdi,
		const struct sr_channel_group *cg)
{
	GSList *l;
	int idx;

	idx = 0;
	for (l = sdi->channel_groups; l; l = l->next, idx++) {
		if (l->data == (gpointer)cg)
			return idx;
	}
	return -1;
}

static struct sr_dev_inst *vto_dev_new(void)
{
	struct sr_dev_inst *sdi;
	struct dev_context *devc;
	unsigned i;

	sdi = g_malloc0(sizeof(*sdi));
	sdi->status = SR_ST_INACTIVE;
	sdi->vendor = g_strdup("Micsig");
	sdi->model = g_strdup("VTO2004/VATO2004");
	sdi->inst_type = SR_INST_USB;

	for (i = 0; i < ARRAY_SIZE(channel_names); i++) {
		struct sr_channel *ch;
		struct sr_channel_group *cg;

		ch = sr_channel_new(sdi, (int)i, SR_CHANNEL_ANALOG, TRUE,
				channel_names[i]);
		cg = sr_channel_group_new(sdi, channel_names[i], NULL);
		cg->channels = g_slist_append(NULL, ch);
	}

	devc = g_malloc0(sizeof(*devc));
	vto_state_init(devc);
	sdi->priv = devc;
	return sdi;
}

static void clear_helper(void *priv)
{
	vto_dev_clear(priv);
}

static int dev_clear(const struct sr_dev_driver *di)
{
	return std_dev_clear_with_callback(di, clear_helper);
}

static GSList *scan(struct sr_dev_driver *di, GSList *options)
{
	struct drv_context *drvc;
	struct sr_dev_inst *sdi;
	GSList *l, *devices, *conn_devices;
	struct sr_config *src;
	libusb_device **devlist;
	const char *conn;
	int i;

	drvc = di->context;
	devices = NULL;
	conn = NULL;
	conn_devices = NULL;
	for (l = options; l; l = l->next) {
		src = l->data;
		if (src->key == SR_CONF_CONN) {
			conn = g_variant_get_string(src->data, NULL);
			break;
		}
	}
	if (conn)
		conn_devices = sr_usb_find(drvc->sr_ctx->libusb_ctx, conn);

	libusb_get_device_list(drvc->sr_ctx->libusb_ctx, &devlist);
	for (i = 0; devlist && devlist[i]; i++) {
		struct libusb_device_descriptor des;
		int bus, addr;

		if (libusb_get_device_descriptor(devlist[i], &des) != 0)
			continue;
		bus = libusb_get_bus_number(devlist[i]);
		addr = libusb_get_device_address(devlist[i]);
		if (conn) {
			for (l = conn_devices; l; l = l->next) {
				struct sr_usb_dev_inst *usb = l->data;

				if (usb->bus == bus && usb->address == addr)
					break;
			}
			if (!l)
				continue;
		}
		if (des.idVendor != 0x04b4 || des.idProduct != 0x1004)
			continue;

		sdi = vto_dev_new();
		sdi->conn = sr_usb_dev_inst_new(bus, addr, NULL);
		sdi->connection_id = g_strdup_printf("%d.%d", bus, addr);
		devices = g_slist_append(devices, sdi);
	}
	libusb_free_device_list(devlist, 1);
	g_slist_free_full(conn_devices, (GDestroyNotify)sr_usb_dev_inst_free);

	return std_scan_complete(di, devices);
}

static int config_get(uint32_t key, GVariant **data,
		const struct sr_dev_inst *sdi, const struct sr_channel_group *cg)
{
	struct dev_context *devc;
	int idx, ret;

	if (cg) {
		if (!sdi)
			return SR_ERR_ARG;
		devc = sdi->priv;
		idx = cg_index(sdi, cg);
		if (idx < 0 || idx >= VTO_CHANNELS)
			return SR_ERR_ARG;
		switch (key) {
		case SR_CONF_VDIV: {
			const struct vto_vdiv_info *d;

			d = vto_vdiv_get((unsigned)devc->want[idx].vdiv_idx);
			if (!d)
				return SR_ERR_ARG;
			*data = g_variant_new("(tt)", d->num, d->den);
			break;
		}
		case SR_CONF_COUPLING:
			*data = g_variant_new_string(
					couplings[devc->want[idx].coupling]);
			break;
		case SR_CONF_PROBE_FACTOR:
			*data = g_variant_new_uint64(devc->want[idx].probe);
			break;
		default:
			return SR_ERR_NA;
		}
		return SR_OK;
	}

	if (!sdi)
		return SR_ERR_ARG;
	devc = sdi->priv;
	ret = sr_sw_limits_config_get(&devc->limits, key, data);
	if (ret == SR_OK)
		return SR_OK;

	switch (key) {
	case SR_CONF_SAMPLERATE:
		*data = g_variant_new_uint64(devc->reported_rate);
		break;
	case SR_CONF_TIMEBASE: {
		const struct vto_tb_step *step;

		step = vto_timebase_get((unsigned)devc->tb_idx);
		if (step) {
			*data = g_variant_new("(tt)", step->num, step->den);
		} else {
			uint64_t p = devc->depth_want;
			uint64_t q = VTO_ACQ_HZ * 10ull;
			uint64_t g = gcd_u64(p, q);

			*data = g_variant_new("(tt)", p / g, q / g);
		}
		break;
	}
	case SR_CONF_NUM_HDIV:
	case SR_CONF_NUM_VDIV:
		*data = g_variant_new_int32(10);
		break;
	case SR_CONF_BUFFERSIZE:
		*data = g_variant_new_uint64(devc->depth_want);
		break;
	case SR_CONF_CAPTURE_RATIO:
		*data = g_variant_new_uint64(50);
		break;
	case SR_CONF_TRIGGER_SOURCE:
		*data = g_variant_new_string(trigger_sources[devc->src_want]);
		break;
	case SR_CONF_TRIGGER_SLOPE:
		*data = g_variant_new_string(
				trigger_slopes[devc->slope_want]);
		break;
	case SR_CONF_TRIGGER_LEVEL:
		*data = g_variant_new_double(devc->level_want);
		break;
	case SR_CONF_DEVICE_MODE:
		*data = g_variant_new_string(device_modes[devc->mode_want]);
		break;
	case SR_CONF_CONN:
		if (!sdi->connection_id)
			return SR_ERR_NA;
		*data = g_variant_new_string(sdi->connection_id);
		break;
	default:
		return SR_ERR_NA;
	}
	return SR_OK;
}

static int config_set(uint32_t key, GVariant *data,
		const struct sr_dev_inst *sdi, const struct sr_channel_group *cg)
{
	struct dev_context *devc;
	int idx;

	devc = sdi->priv;
	if (cg) {
		idx = cg_index(sdi, cg);
		if (idx < 0 || idx >= VTO_CHANNELS)
			return SR_ERR_ARG;
		switch (key) {
		case SR_CONF_VDIV:
			idx = cg_index(sdi, cg);
			if (idx < 0)
				return SR_ERR_ARG;
			{
				int v = vdiv_find(data);

				if (v < 0)
					return SR_ERR_ARG;
				/*
				 * Stored until acquisition applies it. The USB
				 * sequence is R164, R240 0x22/0x0c, the shift
				 * register, ADC 0x2A, then R240 0x22/0x0a and
				 * 0x22/0x0c. Register 12 is not rewritten.
				 */
				devc->want[idx].vdiv_idx = v;
			}
			break;
		case SR_CONF_COUPLING:
			idx = std_str_idx(data, ARRAY_AND_SIZE(couplings));
			if (idx < 0)
				return SR_ERR_ARG;
			{
				int ch = cg_index(sdi, cg);

				devc->want[ch].coupling = idx;
			}
			break;
		case SR_CONF_PROBE_FACTOR:
			idx = std_u64_idx(data, ARRAY_AND_SIZE(probe_factors));
			if (idx < 0)
				return SR_ERR_ARG;
			{
				int ch = cg_index(sdi, cg);

				devc->want[ch].probe = probe_factors[idx];
			}
			break;
		default:
			return SR_ERR_NA;
		}
		return SR_OK;
	}

	if (sr_sw_limits_config_set(&devc->limits, key, data) == SR_OK)
		return SR_OK;

	switch (key) {
	case SR_CONF_SAMPLERATE:
		if (std_u64_idx(data, ARRAY_AND_SIZE(samplerates)) < 0)
			return SR_ERR_ARG;
		devc->reported_rate = samplerates[0];
		break;
	case SR_CONF_TIMEBASE: {
		const struct vto_tb_step *step;

		idx = timebase_find(data);
		if (idx < 0)
			return SR_ERR_ARG;
		step = vto_timebase_get((unsigned)idx);
		devc->tb_idx = idx;
		devc->depth_want = step->depth;
		break;
	}
	case SR_CONF_BUFFERSIZE:
		idx = std_u64_idx(data, ARRAY_AND_SIZE(depths));
		if (idx < 0)
			return SR_ERR_ARG;
		devc->depth_want = depths[idx];
		break;
	case SR_CONF_TRIGGER_SOURCE:
		idx = std_str_idx(data, ARRAY_AND_SIZE(trigger_sources));
		if (idx < 0)
			return SR_ERR_ARG;
		devc->src_want = idx;
		break;
	case SR_CONF_TRIGGER_SLOPE:
		idx = std_str_idx(data, ARRAY_AND_SIZE(trigger_slopes));
		if (idx < 0)
			return SR_ERR_ARG;
		devc->slope_want = idx;
		break;
	case SR_CONF_TRIGGER_LEVEL:
		devc->level_want = g_variant_get_double(data);
		devc->level_set = 1;
		break;
	case SR_CONF_DEVICE_MODE:
		idx = std_str_idx(data, ARRAY_AND_SIZE(device_modes));
		if (idx < 0)
			return SR_ERR_ARG;
		devc->mode_want = idx;
		/* Leaving Normal drops the level that Normal programmed.
		 * Auto uses the idle trigger pair until a new level is set. */
		if (idx == 0)
			devc->level_set = 0;
		break;
	default:
		return SR_ERR_NA;
	}
	return SR_OK;
}

static int config_list(uint32_t key, GVariant **data,
		const struct sr_dev_inst *sdi, const struct sr_channel_group *cg)
{
	if (cg) {
		switch (key) {
		case SR_CONF_DEVICE_OPTIONS:
			*data = std_gvar_array_u32(ARRAY_AND_SIZE(devopts_cg));
			break;
		case SR_CONF_VDIV:
			*data = vdiv_list();
			break;
		case SR_CONF_COUPLING:
			*data = g_variant_new_strv(ARRAY_AND_SIZE(couplings));
			break;
		case SR_CONF_PROBE_FACTOR:
			*data = std_gvar_array_u64(ARRAY_AND_SIZE(probe_factors));
			break;
		default:
			return SR_ERR_NA;
		}
		return SR_OK;
	}

	switch (key) {
	case SR_CONF_SCAN_OPTIONS:
	case SR_CONF_DEVICE_OPTIONS:
		return STD_CONFIG_LIST(key, data, sdi, cg, scanopts, drvopts,
				devopts);
	case SR_CONF_SAMPLERATE:
		*data = std_gvar_samplerates(ARRAY_AND_SIZE(samplerates));
		break;
	case SR_CONF_TIMEBASE:
		*data = timebase_list();
		break;
	case SR_CONF_BUFFERSIZE:
		*data = std_gvar_array_u64(ARRAY_AND_SIZE(depths));
		break;
	case SR_CONF_TRIGGER_SOURCE:
		*data = g_variant_new_strv(ARRAY_AND_SIZE(trigger_sources));
		break;
	case SR_CONF_TRIGGER_SLOPE:
		*data = g_variant_new_strv(ARRAY_AND_SIZE(trigger_slopes));
		break;
	case SR_CONF_DEVICE_MODE:
		*data = g_variant_new_strv(ARRAY_AND_SIZE(device_modes));
		break;
	default:
		return SR_ERR_NA;
	}
	(void)sdi;
	return SR_OK;
}

static struct sr_dev_driver micsig_vto2004_driver_info = {
	.name = "micsig-vto2004",
	.longname = "Micsig VTO2004/VATO2004",
	.api_version = 1,
	.init = std_init,
	.cleanup = std_cleanup,
	.scan = scan,
	.dev_list = std_dev_list,
	.dev_clear = dev_clear,
	.config_get = config_get,
	.config_set = config_set,
	.config_list = config_list,
	.dev_open = vto_dev_open,
	.dev_close = vto_dev_close,
	.dev_acquisition_start = vto_acquisition_start,
	.dev_acquisition_stop = vto_acquisition_stop,
	.context = NULL,
};
SR_REGISTER_DEV_DRIVER(micsig_vto2004_driver_info);
