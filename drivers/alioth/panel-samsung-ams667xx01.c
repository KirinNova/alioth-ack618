// SPDX-License-Identifier: GPL-2.0-only
// Copyright (c) 2025 Vitalii Skorkin <nikroksm@mail.ru>

#include <linux/backlight.h>
#include <linux/delay.h>
#include <linux/gpio/consumer.h>
#include <linux/module.h>
#include <linux/mutex.h>
#include <linux/of.h>
#include <linux/regulator/consumer.h>

#include <video/mipi_display.h>

#include <drm/display/drm_dsc.h>
#include <drm/display/drm_dsc_helper.h>
#include <drm/drm_crtc.h>
#include <drm/drm_mipi_dsi.h>
#include <drm/drm_modes.h>
#include <drm/drm_panel.h>

static bool cont_splash = true;
module_param_named(cont_splash, cont_splash, bool, 0444);
MODULE_PARM_DESC(cont_splash, "Adopt live bootloader AMS667XX01 panel state on first boot");

struct ams667xx01 {
	struct drm_panel panel;
	struct drm_connector *connector;
	enum drm_panel_orientation orientation;
	struct mipi_dsi_device *dsi;
	const struct panel_desc *desc;
	struct regulator_bulk_data supplies[2];
	struct gpio_desc *reset_gpio;
	struct mutex lock;
	u32 current_fps;
	u16 last_nonzero_bl;
	bool prepared;
	bool cont_splash_done;
	bool splash_adopted;
};

static struct ams667xx01 *g_alioth_panel_ctx;

#if IS_ENABLED(CONFIG_DRM_MSM)
extern void psyche_register_seamless_fps_ops(bool (*is_prepared)(void),
					     int (*set_fps)(u32 fps));
extern int msm_dsi_host_cmd_tx_batch(struct mipi_dsi_host *host,
				     const struct mipi_dsi_msg *msgs,
				     size_t count);
#else
static inline void psyche_register_seamless_fps_ops(bool (*is_prepared)(void),
						    int (*set_fps)(u32 fps))
{
}

static inline int msm_dsi_host_cmd_tx_batch(struct mipi_dsi_host *host,
					    const struct mipi_dsi_msg *msgs,
					    size_t count)
{
	return -EOPNOTSUPP;
}
#endif

struct panel_desc {
	unsigned int width_mm;
	unsigned int height_mm;

	unsigned int bpc;
	unsigned int lanes;
	unsigned long mode_flags;
	enum mipi_dsi_pixel_format format;

	const struct drm_display_mode *modes;
	unsigned int num_modes;
	const struct mipi_dsi_device_info dsi_info;
	int (*init_sequence)(struct ams667xx01 *ctx);

	struct drm_dsc_config* dsc;
};

static inline
struct ams667xx01 *to_ams667xx01(struct drm_panel *panel)
{
	return container_of(panel, struct ams667xx01, panel);
}

static void ams667xx01_reset(struct ams667xx01 *ctx)
{
	/* Matches official qcom,mdss-dsi-reset-sequence = <0 12>, <1 10> */
	gpiod_set_value_cansleep(ctx->reset_gpio, 1);
	usleep_range(12000, 13000);
	gpiod_set_value_cansleep(ctx->reset_gpio, 0);
	usleep_range(10000, 11000);
}

static int ams667xx01_get_current_mode(struct ams667xx01 *ctx)
{
	struct drm_connector *connector = ctx->connector;
	struct drm_crtc_state *crtc_state;
	int i;

	/* Return the default (first) mode if no info available yet.
	 * connector is only set once get_modes() has run, and prepare()
	 * can reach this before that, e.g. when fbcon brings the display
	 * up early.
	 */
	if (!connector || !connector->state || !connector->state->crtc)
		return 0;

	crtc_state = connector->state->crtc->state;

	for (i = 0; i < ctx->desc->num_modes; i++) {
		if (drm_mode_match(&crtc_state->mode,
				   &ctx->desc->modes[i],
				   DRM_MODE_MATCH_TIMINGS | DRM_MODE_MATCH_CLOCK))
			return i;
	}

	return 0;
}

/*
 * Official Xiaomi K40 (k11a-38-08-0a-dsc-cmd) sends every 2-byte vendor DCS
 * command as MIPI_DSI_DCS_LONG_WRITE (0x39), never SHORT_WRITE_PARAM (0x15).
 * Matches psyche_dcs_vendor_write2() in panel-psyche-l3a.c.
 */
static void alioth_dcs_write2(struct mipi_dsi_multi_context *ctx,
			      u8 cmd, u8 val)
{
	struct mipi_dsi_device *dsi = ctx->dsi;
	const u8 payload[] = { cmd, val };
	struct mipi_dsi_msg msg = {
		.channel = dsi->channel,
		.type = MIPI_DSI_DCS_LONG_WRITE,
		.flags = (dsi->mode_flags & MIPI_DSI_MODE_LPM) ? MIPI_DSI_MSG_USE_LPM : 0,
		.tx_buf = payload,
		.tx_len = sizeof(payload),
	};
	ssize_t ret;

	if (ctx->accum_err)
		return;

	ret = dsi->host->ops->transfer(dsi->host, &msg);
	if (ret < 0) {
		dev_err(&dsi->dev, "AMS667XX01 DCS 0x%02x 0x%02x failed: %zd\n",
			cmd, val, ret);
		ctx->accum_err = ret;
	}
}

/*
 * Official Xiaomi K40 (k11a-38-08-0a-dsc-cmd) qcom,mdss-dsi-timing-switch-command:
 *   60 Hz: 0x60=0x00, 0xd1=0x2e, post-delay 17 ms
 *   90 Hz: 0x60=0x10, 0xd1=0x6e, post-delay 9 ms
 *  120 Hz: 0x60=0x10, 0xd1=0x2e, post-delay 0 ms
 */
static int ams667xx01_apply_fps_locked(struct ams667xx01 *ctx, u32 fps,
				       bool seamless)
{
	const bool is_90 = (fps >= 85 && fps <= 95);
	const bool is_high = (fps >= 85);
	const u8 payload[][3] = {
		{ 0x60, is_high ? 0x10 : 0x00 },
		{ 0xf0, 0x5a, 0x5a },
		{ 0xfc, 0x5a, 0x5a },
		{ 0xb0, 0x16 },
		{ 0xd1, is_90 ? 0x6e : 0x2e },
		{ 0xfc, 0xa5, 0xa5 },
		{ 0xf0, 0xa5, 0xa5 },
	};
	static const u8 lens[] = { 2, 3, 3, 2, 2, 3, 3 };
	struct mipi_dsi_msg msgs[ARRAY_SIZE(payload)] = {};
	unsigned long saved_flags;
	unsigned int i;
	int ret = 0;

	if (!ctx->prepared)
		return 0;

	saved_flags = ctx->dsi->mode_flags;
	ctx->dsi->mode_flags |= MIPI_DSI_MODE_LPM;

	for (i = 0; i < ARRAY_SIZE(payload); i++) {
		msgs[i].channel = ctx->dsi->channel;
		msgs[i].type = MIPI_DSI_DCS_LONG_WRITE;
		msgs[i].flags = MIPI_DSI_MSG_USE_LPM;
		msgs[i].tx_buf = payload[i];
		msgs[i].tx_len = lens[i];
	}

	if (IS_BUILTIN(CONFIG_DRM_MSM) && IS_ENABLED(CONFIG_DRM_MSM_DSI) && seamless) {
		ret = msm_dsi_host_cmd_tx_batch(ctx->dsi->host, msgs,
						ARRAY_SIZE(msgs));
	} else {
		for (i = 0; i < ARRAY_SIZE(msgs); i++) {
			ssize_t rc = ctx->dsi->host->ops->transfer(ctx->dsi->host, &msgs[i]);

			if (rc < 0) {
				ret = rc;
				break;
			}
		}
	}

	if (!ret) {
		if (!is_high)
			usleep_range(17000, 17500);
		else if (is_90)
			usleep_range(9000, 9500);
		ctx->current_fps = !is_high ? 60 : (is_90 ? 90 : 120);
	} else {
		ctx->current_fps = 0;
	}

	ctx->dsi->mode_flags = saved_flags;
	return ret;
}

static bool ams667xx01_is_prepared_cb(void)
{
	struct ams667xx01 *ctx = READ_ONCE(g_alioth_panel_ctx);

	return ctx && READ_ONCE(ctx->prepared);
}

static int ams667xx01_seamless_set_fps_cb(u32 fps)
{
	struct ams667xx01 *ctx = READ_ONCE(g_alioth_panel_ctx);
	int ret;

	if (!ctx)
		return -ENODEV;

	mutex_lock(&ctx->lock);
	if (!ctx->prepared) {
		mutex_unlock(&ctx->lock);
		return -ENODEV;
	}
	if (ctx->current_fps == fps) {
		mutex_unlock(&ctx->lock);
		return 0;
	}

	{
		u32 prev_fps = ctx->current_fps;

		ret = ams667xx01_apply_fps_locked(ctx, fps, true);
		dev_info_ratelimited(&ctx->dsi->dev,
				     "AMS667XX01 seamless fps %u -> %u rc=%d\n",
				     prev_fps, fps, ret);
	}
	mutex_unlock(&ctx->lock);

	return ret;
}

static int alioth_init_sequence(struct ams667xx01 *ctx)
{
	struct mipi_dsi_multi_context dsi_ctx = { .dsi = ctx->dsi };

	int cur_mode = ams667xx01_get_current_mode(ctx);
	int cur_vrefresh = drm_mode_vrefresh(&ctx->desc->modes[cur_mode]);

	mipi_dsi_dcs_exit_sleep_mode_multi(&dsi_ctx);
	mipi_dsi_usleep_range(&dsi_ctx, 10000, 11000);
	alioth_dcs_write2(&dsi_ctx, MIPI_DCS_SET_TEAR_ON, MIPI_DSI_DCS_TEAR_MODE_VBLANK);
	alioth_dcs_write2(&dsi_ctx, 0x9d, 0x01);
	mipi_dsi_dcs_write_seq_multi(&dsi_ctx, 0x9e,
					 0x11, 0x00, 0x00, 0x89, 0x30, 0x80, 0x09,
					 0x60, 0x04, 0x38, 0x00, 0x08, 0x02, 0x1c,
					 0x02, 0x1c, 0x02, 0x00, 0x02, 0x0e, 0x00,
					 0x20, 0x00, 0xbb, 0x00, 0x07, 0x00, 0x0c,
					 0x0d, 0xb7, 0x0c, 0xb7, 0x18, 0x00, 0x10,
					 0xf0, 0x03, 0x0c, 0x20, 0x00, 0x06, 0x0b,
					 0x0b, 0x33, 0x0e, 0x1c, 0x2a, 0x38, 0x46,
					 0x54, 0x62, 0x69, 0x70, 0x77, 0x79, 0x7b,
					 0x7d, 0x7e, 0x01, 0x02, 0x01, 0x00, 0x09,
					 0x40, 0x09, 0xbe, 0x19, 0xfc, 0x19, 0xfa,
					 0x19, 0xf8, 0x1a, 0x38, 0x1a, 0x78, 0x1a,
					 0xb6, 0x2a, 0xf6, 0x2b, 0x34, 0x2b, 0x74,
					 0x3b, 0x74, 0x6b, 0xf4, 0x00, 0x00, 0x00,
					 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00,
					 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00,
					 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00,
					 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00,
					 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00,
					 0x00, 0x00);
	mipi_dsi_dcs_set_column_address_multi(&dsi_ctx, 0x0000, 0x0437);
	mipi_dsi_dcs_set_page_address_multi(&dsi_ctx, 0x0000, 0x095f);
	mipi_dsi_dcs_write_seq_multi(&dsi_ctx, 0xf0, 0x5a, 0x5a);
	alioth_dcs_write2(&dsi_ctx, 0xb0, 0x01);
	alioth_dcs_write2(&dsi_ctx, 0xb7, 0x4f);
	mipi_dsi_dcs_write_seq_multi(&dsi_ctx, 0xf0, 0xa5, 0xa5);
	mipi_dsi_dcs_write_seq_multi(&dsi_ctx, 0xf0, 0x5a, 0x5a);
	alioth_dcs_write2(&dsi_ctx, 0xb0, 0x02);
	if (cur_vrefresh == 120 || cur_vrefresh == 60) {
		mipi_dsi_dcs_write_seq_multi(&dsi_ctx, 0xec, 0x00, 0xc0, 0xc3, 0x43);
	} else {
		mipi_dsi_dcs_write_seq_multi(&dsi_ctx, 0xec, 0x00, 0xc2, 0xc2, 0x42);
	}
	alioth_dcs_write2(&dsi_ctx, 0xb0, 0x0d);
	alioth_dcs_write2(&dsi_ctx, 0xec, 0x19);
	alioth_dcs_write2(&dsi_ctx, 0xb0, 0x06);
	if (cur_vrefresh == 120 || cur_vrefresh == 60) {
		alioth_dcs_write2(&dsi_ctx, 0xe4, 0xd0);
	} else {
		alioth_dcs_write2(&dsi_ctx, 0xe4, 0x10);
	}
	mipi_dsi_dcs_write_seq_multi(&dsi_ctx, 0xf0, 0xa5, 0xa5);
	mipi_dsi_dcs_write_seq_multi(&dsi_ctx, 0xf0, 0x5a, 0x5a);
	alioth_dcs_write2(&dsi_ctx, 0xb0, 0x36);
	alioth_dcs_write2(&dsi_ctx, 0xd3, 0x0f);
	alioth_dcs_write2(&dsi_ctx, 0xf7, 0x03);
	mipi_dsi_dcs_write_seq_multi(&dsi_ctx, 0xf0, 0xa5, 0xa5);
	mipi_dsi_dcs_write_seq_multi(&dsi_ctx, 0xf0, 0x5a, 0x5a);
	mipi_dsi_dcs_write_seq_multi(&dsi_ctx, 0xfc, 0x5a, 0x5a);
	alioth_dcs_write2(&dsi_ctx, 0xb0, 0x01);
	mipi_dsi_dcs_write_seq_multi(&dsi_ctx, 0xe4, 0xa6, 0x75, 0xa3);
	mipi_dsi_dcs_write_seq_multi(&dsi_ctx, 0xe9,
					 0x11, 0x75, 0xa6, 0x75, 0xa3, 0x8d, 0x06,
					 0x20, 0x8c, 0xa2, 0x4e, 0x00, 0x32, 0x32);
	mipi_dsi_dcs_write_seq_multi(&dsi_ctx, 0xfc, 0xa5, 0xa5);
	mipi_dsi_dcs_write_seq_multi(&dsi_ctx, 0xf0, 0xa5, 0xa5);
	mipi_dsi_dcs_write_seq_multi(&dsi_ctx, 0xf0, 0x5a, 0x5a);
	mipi_dsi_dcs_write_seq_multi(&dsi_ctx, 0xdf, 0x83, 0x00, 0x10);
	alioth_dcs_write2(&dsi_ctx, 0xb0, 0x01);
	alioth_dcs_write2(&dsi_ctx, 0xe6, 0x01);
	mipi_dsi_dcs_write_seq_multi(&dsi_ctx, 0xf0, 0xa5, 0xa5);
	mipi_dsi_dcs_write_seq_multi(&dsi_ctx, 0xf0, 0x5a, 0x5a);
	alioth_dcs_write2(&dsi_ctx, 0xb0, 0x08);
	alioth_dcs_write2(&dsi_ctx, 0xd4, 0x05);
	mipi_dsi_dcs_write_seq_multi(&dsi_ctx, 0xf0, 0xa5, 0xa5);
	mipi_dsi_dcs_write_seq_multi(&dsi_ctx, 0xf0, 0x5a, 0x5a);
	mipi_dsi_dcs_write_seq_multi(&dsi_ctx, 0xfc, 0x5a, 0x5a);
	alioth_dcs_write2(&dsi_ctx, 0xb0, 0x16);
	if (cur_vrefresh == 120 || cur_vrefresh == 60) {
		alioth_dcs_write2(&dsi_ctx, 0xd1, 0x2e);
	} else {
		alioth_dcs_write2(&dsi_ctx, 0xd1, 0x6e);
	}
	mipi_dsi_dcs_write_seq_multi(&dsi_ctx, 0xfc, 0xa5, 0xa5);
	mipi_dsi_dcs_write_seq_multi(&dsi_ctx, 0xf0, 0xa5, 0xa5);
	mipi_dsi_msleep(&dsi_ctx, 90);
	mipi_dsi_dcs_write_seq_multi(&dsi_ctx, 0xf0, 0x5a, 0x5a);
	alioth_dcs_write2(&dsi_ctx, 0xb0, 0x06);
	if (cur_vrefresh == 120 || cur_vrefresh == 60) {
		alioth_dcs_write2(&dsi_ctx, 0xb7, 0x10);
	} else {
		alioth_dcs_write2(&dsi_ctx, 0xb7, 0x20);
	}
	alioth_dcs_write2(&dsi_ctx, 0xb0, 0x05);
	alioth_dcs_write2(&dsi_ctx, 0xb7, 0x93);
	mipi_dsi_dcs_write_seq_multi(&dsi_ctx, 0xf0, 0xa5, 0xa5);
	alioth_dcs_write2(&dsi_ctx, MIPI_DCS_WRITE_CONTROL_DISPLAY, 0x20);
	/* Match official k11a.dtsi: 0x51 0x00 0x00 before 0x29, 0x60 fps select after 0x29 */
	mipi_dsi_dcs_write_seq_multi(&dsi_ctx, MIPI_DCS_SET_DISPLAY_BRIGHTNESS,
					 0x00, 0x00);

	return dsi_ctx.accum_err;
}

static const struct drm_display_mode alioth_modes[] = {
	/* timing@0: 60 Hz PREFERRED boot mode matching ABL cont_splash handoff & k11a.dtsi */
	{
		.clock = (1080 + 16 + 8 + 8) * (2400 + 600 + 32 + 560) * 60 / 1000,
		.hdisplay = 1080,
		.hsync_start = 1080 + 16,
		.hsync_end = 1080 + 16 + 8,
		.htotal = 1080 + 16 + 8 + 8,
		.vdisplay = 2400,
		.vsync_start = 2400 + 600,
		.vsync_end = 2400 + 600 + 32,
		.vtotal = 2400 + 600 + 32 + 560,
		.type = DRM_MODE_TYPE_DRIVER | DRM_MODE_TYPE_PREFERRED,
	},
	/* timing@1: 90 Hz */
	{
		.clock = (1080 + 16 + 8 + 8) * (2400 + 300 + 16 + 280) * 90 / 1000,
		.hdisplay = 1080,
		.hsync_start = 1080 + 16,
		.hsync_end = 1080 + 16 + 8,
		.htotal = 1080 + 16 + 8 + 8,
		.vdisplay = 2400,
		.vsync_start = 2400 + 300,
		.vsync_end = 2400 + 300 + 16,
		.vtotal = 2400 + 300 + 16 + 280,
		.type = DRM_MODE_TYPE_DRIVER,
	},
	/*
	 * timing@2: 120 Hz (command-mode virtual vertical porch: vbp+vpw = 36 > SM8250
	 * min_prefill_lines = 35 so upstream dpu_plane.c does not apply a 35/16
	 * (2.1875x) video-mode prefill bandwidth penalty that overflows max_bw_high).
	 */
	{
		.clock = (1080 + 16 + 8 + 8) * (2400 + 12 + 12 + 24) * 120 / 1000,
		.hdisplay = 1080,
		.hsync_start = 1080 + 16,
		.hsync_end = 1080 + 16 + 8,
		.htotal = 1080 + 16 + 8 + 8,
		.vdisplay = 2400,
		.vsync_start = 2400 + 12,
		.vsync_end = 2400 + 12 + 12,
		.vtotal = 2400 + 12 + 12 + 24,
		.type = DRM_MODE_TYPE_DRIVER,
	},
};

static struct drm_dsc_config alioth_dsc_config = {
	.dsc_version_major = 1,
	.dsc_version_minor = 1,
	.slice_width = 540,
	.slice_height = 8,
	.slice_count = 2,
	.bits_per_component = 8,
	.bits_per_pixel = 8 << 4,
	.block_pred_enable = true,
};

static const struct panel_desc alioth_desc = {
	.modes = alioth_modes,
	.num_modes = ARRAY_SIZE(alioth_modes),
	.dsi_info = {
		.type = "alioth",
		.channel = 0,
		.node = NULL,
	},
	.width_mm = 70,
	.height_mm = 155,
	.bpc = 8,
	.lanes = 4,
	.format = MIPI_DSI_FMT_RGB888,
	.mode_flags = MIPI_DSI_CLOCK_NON_CONTINUOUS | MIPI_DSI_MODE_LPM,
	.init_sequence = alioth_init_sequence,
	.dsc = &alioth_dsc_config,
};

static int ams667xx01_prepare(struct drm_panel *panel)
{
	struct ams667xx01 *ctx = to_ams667xx01(panel);
	struct device *dev = &ctx->dsi->dev;
	bool adopted_splash = false;
	int ret;

	ret = regulator_bulk_enable(ARRAY_SIZE(ctx->supplies), ctx->supplies);
	if (ret < 0) {
		dev_err(dev, "Failed to enable regulators: %d\n", ret);
		return ret;
	}

	if (!ctx->cont_splash_done) {
		ctx->cont_splash_done = true;
		if (cont_splash) {
			u8 mode = 0;
			u8 bl[2] = {};
			int pm_ret;

			pm_ret = mipi_dsi_dcs_get_power_mode(ctx->dsi, &mode);
			if (pm_ret) {
				usleep_range(2000, 3000);
				pm_ret = mipi_dsi_dcs_get_power_mode(ctx->dsi, &mode);
			}
			if (!pm_ret && mode == 0x9c) {
				ssize_t bl_ret = mipi_dsi_dcs_read(ctx->dsi,
								   MIPI_DCS_GET_DISPLAY_BRIGHTNESS,
								   bl, sizeof(bl));
				u16 abl_bl = (bl_ret == sizeof(bl)) ?
					     (((u16)bl[0] << 8) | bl[1]) : 0;

				if (abl_bl > 0 && abl_bl <= 2047 && ctx->panel.backlight)
					ctx->panel.backlight->props.brightness = abl_bl;
				dev_info(dev,
					 "AMS667XX01 cont_splash handoff: panel already awake (0x0a=%#x, 0x52=%zd:[%02x %02x], bl=%u), skipping reset & init\n",
					 mode, bl_ret, bl[0], bl[1],
					 ctx->panel.backlight ? ctx->panel.backlight->props.brightness : 0);
				adopted_splash = true;
			} else {
				dev_info(dev,
					 "AMS667XX01 cont_splash fallback: 0x0a read rc=%d mode=%#x, running full init\n",
					 pm_ret, mode);
				if (!pm_ret && (mode & 0x10)) {
					mipi_dsi_dcs_set_display_off(ctx->dsi);
					msleep(20);
					mipi_dsi_dcs_enter_sleep_mode(ctx->dsi);
					msleep(120);
				}
			}
		}
	}

	if (!adopted_splash) {
		/* Official vddio qcom,supply-post-on-sleep = <20> */
		usleep_range(20000, 21000);

		ams667xx01_reset(ctx);

		ret = ctx->desc->init_sequence(ctx);
		if (ret < 0) {
			dev_err(dev, "Failed to initialize panel: %d\n", ret);
			goto err_disable;
		}

		/*
		 * Official k11a.dtsi configures DSC exclusively via Samsung DCS
		 * 0x9d/0x9e inside alioth_init_sequence(); sending standard MIPI
		 * 0x0A PPS / 0x07 compression_mode afterwards corrupts the DDIC.
		 */
		msleep(28);
	}

	mutex_lock(&ctx->lock);
	ctx->prepared = true;
	ctx->splash_adopted = adopted_splash;
	ctx->current_fps = adopted_splash ? 60 :
		drm_mode_vrefresh(&ctx->desc->modes[ams667xx01_get_current_mode(ctx)]);
	mutex_unlock(&ctx->lock);

	if (!adopted_splash)
		dev_info(dev, "AMS667XX01 full prepare complete (fps=%u)\n",
			 ctx->current_fps);

	return 0;

err_disable:
	gpiod_set_value_cansleep(ctx->reset_gpio, 1);
	regulator_bulk_disable(ARRAY_SIZE(ctx->supplies), ctx->supplies);
	return ret;
}

static int ams667xx01_enable(struct drm_panel *panel)
{
	struct ams667xx01 *ctx = to_ams667xx01(panel);
	struct mipi_dsi_device *dsi = ctx->dsi;
	struct device *dev = &dsi->dev;
	u32 want_fps = drm_mode_vrefresh(&ctx->desc->modes[ams667xx01_get_current_mode(ctx)]);
	bool adopted;
	int ret;

	mutex_lock(&ctx->lock);
	adopted = ctx->splash_adopted;
	ctx->splash_adopted = false;
	if (adopted) {
		if (ctx->prepared && want_fps != ctx->current_fps) {
			ret = ams667xx01_apply_fps_locked(ctx, want_fps, false);
			dev_info(dev, "AMS667XX01 splash enable fps %uHz rc=%d\n",
				 want_fps, ret);
		}
		mutex_unlock(&ctx->lock);
		return 0;
	}
	mutex_unlock(&ctx->lock);

	ret = mipi_dsi_dcs_set_display_on(dsi);
	if (ret < 0) {
		dev_err(dev, "Failed to set display on: %d\n", ret);
		return ret;
	}

	/* Official k11a.dtsi sends 0x60 frequency select (0x39 LONG_WRITE) immediately after 0x29 */
	{
		struct mipi_dsi_multi_context dsi_ctx = { .dsi = dsi };
		u8 fps_reg = (want_fps == 120 || want_fps == 90) ? 0x10 : 0x00;

		alioth_dcs_write2(&dsi_ctx, 0x60, fps_reg);
		if (dsi_ctx.accum_err)
			dev_warn(dev, "AMS667XX01 post-0x29 0x60=%#x failed: %d\n",
				 fps_reg, dsi_ctx.accum_err);
	}

	msleep(28);

	/*
	 * Ensure panel backlight is visibly lit on wake/early boot.
	 * Userspace writes brightness=0 during screen-off, and drm_panel_enable()
	 * immediately calls backlight_enable() after ->enable() returns. Update
	 * bl->props.brightness in place when it is 0 so backlight_enable() does
	 * not immediately re-zero the panel 0.15ms after wake.
	 */
	if (ctx->panel.backlight) {
		struct backlight_device *bl = ctx->panel.backlight;
		u16 br;

		mutex_lock(&ctx->lock);
		br = bl->props.brightness;
		if (!br) {
			br = ctx->last_nonzero_bl ? ctx->last_nonzero_bl : 1023;
			bl->props.brightness = br;
		}
		dsi->mode_flags &= ~MIPI_DSI_MODE_LPM;
		mipi_dsi_dcs_set_display_brightness_large(dsi, br);
		dsi->mode_flags |= MIPI_DSI_MODE_LPM;
		mutex_unlock(&ctx->lock);
		dev_info(dev, "AMS667XX01 enabled (fps=%u, bl=%u)\n",
			 want_fps, br);
	}

	return ret;
}

static int ams667xx01_disable(struct drm_panel *panel)
{
	struct ams667xx01 *ctx = to_ams667xx01(panel);
	struct mipi_dsi_device *dsi = ctx->dsi;
	struct mipi_dsi_multi_context dsi_ctx = { .dsi = ctx->dsi };
	int ret;

	ret = mipi_dsi_dcs_set_display_off(dsi);
	if (ret < 0)
		dev_err(panel->dev, "failed to set display off: %d\n", ret);

	msleep(20);

	alioth_dcs_write2(&dsi_ctx, MIPI_DCS_WRITE_CONTROL_DISPLAY, 0x20);

	ret = mipi_dsi_dcs_enter_sleep_mode(dsi);
	if (ret < 0)
		dev_err(panel->dev, "failed to enter sleep mode: %d\n", ret);

	msleep(120);
	dev_info(panel->dev, "AMS667XX01 disabled (rc=%d)\n", ret);

	return ret;
}

static int ams667xx01_unprepare(struct drm_panel *panel)
{
	struct ams667xx01 *ctx = to_ams667xx01(panel);

	mutex_lock(&ctx->lock);
	ctx->prepared = false;
	ctx->splash_adopted = false;
	ctx->current_fps = 0;
	mutex_unlock(&ctx->lock);

	gpiod_set_value_cansleep(ctx->reset_gpio, 1);
	/* Official qcom,mdss-dsi-reset-powerdown-delay = <10> */
	usleep_range(10000, 11000);
	regulator_bulk_disable(ARRAY_SIZE(ctx->supplies), ctx->supplies);

	return 0;
}

static int ams667xx01_get_modes(struct drm_panel *panel,
					   struct drm_connector *connector)
{
	struct ams667xx01 *ctx = to_ams667xx01(panel);
	struct drm_display_mode *mode;
	unsigned int i;

	for (i = 0; i < ctx->desc->num_modes; i++) {
		const struct drm_display_mode *m = &ctx->desc->modes[i];

		mode = drm_mode_duplicate(connector->dev, m);
		if (!mode) {
			dev_err(panel->dev, "failed to add mode %ux%u@%u\n",
				m->hdisplay, m->vdisplay, drm_mode_vrefresh(m));
			return -ENOMEM;
		}

		drm_mode_set_name(mode);
		drm_mode_probed_add(connector, mode);
	}

	connector->display_info.width_mm = ctx->desc->width_mm;
	connector->display_info.height_mm = ctx->desc->height_mm;
	connector->display_info.bpc = ctx->desc->bpc;
	ctx->connector = connector;

	return ctx->desc->num_modes;
}

static enum drm_panel_orientation ams667xx01_get_orientation(struct drm_panel *panel)
{
	return to_ams667xx01(panel)->orientation;
}

static const struct drm_panel_funcs ams667xx01_panel_funcs = {
	.prepare = ams667xx01_prepare,
	.enable = ams667xx01_enable,
	.disable = ams667xx01_disable,
	.unprepare = ams667xx01_unprepare,
	.get_modes = ams667xx01_get_modes,
	.get_orientation = ams667xx01_get_orientation,
};

static int ams667xx01_bl_update_status(struct backlight_device *bl)
{
	struct mipi_dsi_device *dsi = bl_get_data(bl);
	struct ams667xx01 *ctx = mipi_dsi_get_drvdata(dsi);
	u16 brightness = backlight_get_brightness(bl);
	int ret;

	mutex_lock(&ctx->lock);
	if (brightness > 0)
		ctx->last_nonzero_bl = brightness;
	if (!ctx->prepared) {
		mutex_unlock(&ctx->lock);
		return 0;
	}

	dsi->mode_flags &= ~MIPI_DSI_MODE_LPM;

	ret = mipi_dsi_dcs_set_display_brightness_large(dsi, brightness);
	dsi->mode_flags |= MIPI_DSI_MODE_LPM;
	mutex_unlock(&ctx->lock);
	if (ret < 0) {
		dev_err_ratelimited(&dsi->dev, "AMS667XX01 bl=%u failed: %d\n",
				    brightness, ret);
		return ret;
	}
	dev_info_ratelimited(&dsi->dev, "AMS667XX01 bl=%u\n", brightness);

	return 0;
}

static const struct backlight_ops ams667xx01_bl_ops = {
	.update_status = ams667xx01_bl_update_status,
};

static struct backlight_device *
ams667xx01_create_backlight(struct mipi_dsi_device *dsi)
{
	struct device *dev = &dsi->dev;
	const struct backlight_properties props = {
		.type = BACKLIGHT_RAW,
		.brightness = 1023,
		.max_brightness = 2047,
	};

	/* Native QCOM SDM HWC / Android Lights HAL backlight device name */
	return devm_backlight_device_register(dev, "panel0-backlight", dev, dsi,
						  &ams667xx01_bl_ops, &props);
}

static int ams667xx01_probe(struct mipi_dsi_device *dsi)
{
	struct device *dev = &dsi->dev;
	struct ams667xx01 *ctx;
	int ret;

	ctx = devm_drm_panel_alloc(dev, struct ams667xx01, panel,
				   &ams667xx01_panel_funcs,
				   DRM_MODE_CONNECTOR_DSI);
	if (IS_ERR(ctx))
		return PTR_ERR(ctx);

	ctx->supplies[0].supply = "vddio";
	ctx->supplies[1].supply = "vci";
	ret = devm_regulator_bulk_get(dev, ARRAY_SIZE(ctx->supplies),
					  ctx->supplies);
	if (ret < 0)
		return dev_err_probe(dev, ret, "Failed to get regulators\n");

	ctx->reset_gpio = devm_gpiod_get(dev, "reset", GPIOD_OUT_LOW);
	if (IS_ERR(ctx->reset_gpio))
		return dev_err_probe(dev, PTR_ERR(ctx->reset_gpio),
					 "Failed to get reset-gpios\n");

	ctx->desc = of_device_get_match_data(dev);
	if (!ctx->desc)
		return -ENODEV;

	ret = of_drm_get_panel_orientation(dev->of_node, &ctx->orientation);
	if (ret < 0)
		return dev_err_probe(dev, ret, "Failed to get orientation\n");

	mutex_init(&ctx->lock);
	ctx->last_nonzero_bl = 1023;
	ctx->dsi = dsi;
	mipi_dsi_set_drvdata(dsi, ctx);

	ctx->panel.prepare_prev_first = true;

	ctx->panel.backlight = ams667xx01_create_backlight(dsi);
	if (IS_ERR(ctx->panel.backlight))
		return dev_err_probe(dev, PTR_ERR(ctx->panel.backlight),
					 "Failed to create backlight\n");

	drm_panel_add(&ctx->panel);

	dsi->lanes = ctx->desc->lanes;
	dsi->format = ctx->desc->format;
	dsi->mode_flags = ctx->desc->mode_flags;

	dsi->dsc = ctx->desc->dsc;

	ret = devm_mipi_dsi_attach(dev, dsi);
	if (ret < 0) {
		drm_panel_remove(&ctx->panel);
		return dev_err_probe(dev, ret, "Failed to attach to DSI host\n");
	}

	WRITE_ONCE(g_alioth_panel_ctx, ctx);
	psyche_register_seamless_fps_ops(ams667xx01_is_prepared_cb,
					 ams667xx01_seamless_set_fps_cb);

	return 0;
}

static void ams667xx01_remove(struct mipi_dsi_device *dsi)
{
	struct ams667xx01 *ctx = mipi_dsi_get_drvdata(dsi);

	if (READ_ONCE(g_alioth_panel_ctx) == ctx) {
		psyche_register_seamless_fps_ops(NULL, NULL);
		WRITE_ONCE(g_alioth_panel_ctx, NULL);
	}
	drm_panel_remove(&ctx->panel);
}

static const struct of_device_id ams667xx01_of_match[] = {
	{
		.compatible = "xiaomi,alioth-ams667xx01",
		.data = &alioth_desc,
	},
	{},
};
MODULE_DEVICE_TABLE(of, ams667xx01_of_match);

static struct mipi_dsi_driver ams667xx01_driver = {
	.probe = ams667xx01_probe,
	.remove = ams667xx01_remove,
	.driver = {
		.name = "panel-samsung-ams667xx01",
		.of_match_table = ams667xx01_of_match,
	},
};
module_mipi_dsi_driver(ams667xx01_driver);

MODULE_AUTHOR("Vitalii Skorkin <nikroksm@mail.ru>");
MODULE_DESCRIPTION("DRM driver for SAMSUNG AMS667XX01 dsi panel");
MODULE_LICENSE("GPL");
