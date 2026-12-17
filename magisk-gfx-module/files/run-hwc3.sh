#!/system/bin/sh
# Wrapper bound over /vendor/bin/hw/vendor.qti.hardware.display.composer-service
# Launches mainline drm_hwcomposer (HWC3-DRM) targeting the SM8250 msm_dpu DSI-1 card.

for dsi_conn in /sys/class/drm/card*-DSI-1; do
    [ -e "$dsi_conn" ] || continue
    card_name=$(basename "$dsi_conn" | sed 's/-DSI-1$//')
    setprop vendor.hwc.drm.device "/dev/dri/$card_name"
    break
done

export TU_DEBUG="sysmem,unaligned_store"
exec /data/vendor/display/hwc3/hwc3-drm "$@"
