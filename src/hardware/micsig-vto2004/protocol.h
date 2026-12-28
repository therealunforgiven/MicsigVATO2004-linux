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

#ifndef LIBSIGROK_HARDWARE_MICSIG_VTO2004_PROTOCOL_H
#define LIBSIGROK_HARDWARE_MICSIG_VTO2004_PROTOCOL_H

#include <stdint.h>
#include <glib.h>
#include <libusb.h>
#include <libsigrok/libsigrok.h>
#include "libsigrok-internal.h"
#include "frame.h"

#define LOG_PREFIX "micsig-vto2004"

enum {
	VTO_ACQ_IDLE = 0,
	VTO_ACQ_RUNNING = 1,
};

/* What the user asked for, and what was last written to the scope. */
struct vto_ch {
	int vdiv_idx;
	int coupling;
	int enabled;
	uint64_t probe;
};

struct dev_context {
	struct sr_sw_limits limits;

	uint16_t fx2_version;
	int ready;
	unsigned r240_next;
	unsigned frame_sync;

	struct vto_ch want[VTO_CHANNELS];
	struct vto_ch prog[VTO_CHANNELS];
	uint64_t depth_want;
	uint64_t depth_prog;
	int tb_idx;
	struct vto_cal cal;
	uint32_t r7_div_prog;
	int src_want;
	int src_prog;
	int slope_want;
	int slope_prog;
	int mode_want;
	int mode_prog;
	int level_set;
	double level_want;
	int level_prog_set;
	double level_prog;
	int level_warned;
	uint32_t r55[5];
	uint32_t r0_prog;
	int r241_prog[VTO_CHANNELS];
	int header_sent;
	int first_frame_logged;
	int range_log_pending;
	int relay_latched;
	uint16_t r164_ch1;
	int offset_state;
	uint16_t offset_code0;
	double offset_zero0;

	uint64_t reported_rate;

	struct sr_channel *ch[VTO_CHANNELS];

	uint8_t *framebuf;
	float *samples;
	size_t filled;
	int piece;
	int timeouts;
	int frames_got;
	int settle_drop;
	int depth_inflight;
	uint32_t last_wave_len;
	int learned_short_100k;
	int stale_100k_drops;
	int meta_sent;
	int acq_state;
	int stop_requested;
	int source_added;

	struct vto_battery battery;
	gint64 acq_started_us;
	gint64 battery_next_us;
	int battery_logged_level;
	int battery_logged_charge;
	int battery_logged_present;
};

SR_PRIV void vto_state_init(struct dev_context *devc);
SR_PRIV int vto_dev_open(struct sr_dev_inst *sdi);
SR_PRIV int vto_dev_close(struct sr_dev_inst *sdi);
SR_PRIV int vto_acquisition_start(const struct sr_dev_inst *sdi);
SR_PRIV int vto_acquisition_stop(struct sr_dev_inst *sdi);
SR_PRIV void vto_dev_clear(void *priv);

#endif
