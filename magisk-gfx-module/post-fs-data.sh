#!/system/bin/sh
# Self-contained Magisk post-fs-data hook for Redmi K40 (alioth) ACK 6.18
# Replaces stock Qualcomm KGSL HWC & Vulkan with HWC3-DRM + Mesa Turnip (MSM DRM).

MODDIR=${0%/*}
LOG=/data/local/tmp/alioth_gfx_module.log
echo "=== alioth_ack618_gfx post-fs-data on $(uname -r) ===" > "$LOG"

# Only activate on mainline MSM DRM kernels (no /dev/kgsl-3d0)
if [ -c /dev/kgsl-3d0 ]; then
    echo "Stock KGSL kernel detected (/dev/kgsl-3d0 exists); skipping mainline DRM override." >> "$LOG"
    exit 0
fi

# Baseline HyperOS 4 / ANGLE / SkiaVK / Turnip properties
RESETPROP=""
for rp in /debug_ramdisk/resetprop /sbin/resetprop /data/adb/magisk/magisk; do
    if [ -x "$rp" ]; then
        RESETPROP="$rp"
        break
    fi
done

set_ro_prop() {
    if [ -n "$RESETPROP" ]; then
        if [ "$(basename "$RESETPROP")" = "magisk" ]; then
            "$RESETPROP" resetprop "$1" "$2" 2>>"$LOG"
        else
            "$RESETPROP" "$1" "$2" 2>>"$LOG"
        fi
    else
        setprop "$1" "$2" 2>>"$LOG"
    fi
}

set_ro_prop ro.hardware.egl angle
set_ro_prop ro.hwui.use_vulkan true
set_ro_prop debug.hwui.renderer skiavk
set_ro_prop debug.renderengine.backend skiavkthreaded
set_ro_prop persist.graphics.egl angle
set_ro_prop debug.angle.backend vulkan
set_ro_prop vendor.gralloc.disable_ubwc 1
set_ro_prop debug.gralloc.gfx_ubwc_disable 1
set_ro_prop service.sf.prime_shader_cache 0
set_ro_prop sys.use_memfd false

# Locate msm_dpu DSI-1 DRM card
for dsi_conn in /sys/class/drm/card*-DSI-1; do
    [ -e "$dsi_conn" ] || continue
    card_name=$(basename "$dsi_conn" | sed 's/-DSI-1$//')
    setprop vendor.hwc.drm.device "/dev/dri/$card_name"
    echo "Detected DSI-1 DRM card: /dev/dri/$card_name" >> "$LOG"
    break
done

STAGE=/data/vendor/display/hwc3
mkdir -p "$STAGE"
chmod 0755 /data/vendor/display "$STAGE"
chown system:graphics "$STAGE" 2>/dev/null || true

# 1. Bind VINTF manifests (HWC3-DRM + disable conflicting QTI thermal@2.0)
if [ -f "$MODDIR/files/hwc3-drm.xml" ] && \
   ! grep -q " /vendor/etc/vintf/manifest/vendor.qti.hardware.display.composer-service.xml " /proc/mounts 2>/dev/null; then
    cp -f "$MODDIR/files/hwc3-drm.xml" "$STAGE/hwc3-drm.xml"
    chmod 0644 "$STAGE/hwc3-drm.xml"
    chcon u:object_r:vendor_configs_file:s0 "$STAGE/hwc3-drm.xml" 2>/dev/null || true
    mount --bind "$STAGE/hwc3-drm.xml" /vendor/etc/vintf/manifest/vendor.qti.hardware.display.composer-service.xml 2>>"$LOG"
fi
if [ -f "$MODDIR/files/empty-manifest.xml" ] && \
   [ -f /vendor/etc/vintf/manifest/android.hardware.thermal@2.0-service.qti.xml ] && \
   ! grep -q " /vendor/etc/vintf/manifest/android.hardware.thermal@2.0-service.qti.xml " /proc/mounts 2>/dev/null; then
    cp -f "$MODDIR/files/empty-manifest.xml" "$STAGE/empty-manifest.xml"
    chmod 0644 "$STAGE/empty-manifest.xml"
    chcon u:object_r:vendor_configs_file:s0 "$STAGE/empty-manifest.xml" 2>/dev/null || true
    mount --bind "$STAGE/empty-manifest.xml" /vendor/etc/vintf/manifest/android.hardware.thermal@2.0-service.qti.xml 2>>"$LOG"
fi

# 2. Deploy HWC3-DRM binary & wrapper (skip copy if already bind-mounted to avoid ETXTBSY)
if [ -f "$MODDIR/files/android.hardware.composer.hwc3-service.drm" ]; then
    if ! grep -q " /vendor/bin/hw/vendor.qti.hardware.display.composer-service " /proc/mounts 2>/dev/null; then
        cp -f "$MODDIR/files/android.hardware.composer.hwc3-service.drm" "$STAGE/hwc3-drm"
        cp -f "$MODDIR/files/run-hwc3.sh" "$STAGE/run-hwc3.sh"
        chmod 0755 "$STAGE/hwc3-drm" "$STAGE/run-hwc3.sh"
        chown system:graphics "$STAGE/hwc3-drm" "$STAGE/run-hwc3.sh" 2>/dev/null || true
        chcon u:object_r:hal_graphics_composer_default_exec:s0 "$STAGE/hwc3-drm" "$STAGE/run-hwc3.sh" 2>/dev/null || true
        mount --bind "$STAGE/run-hwc3.sh" /vendor/bin/hw/vendor.qti.hardware.display.composer-service 2>>"$LOG"
        echo "Deployed HWC3-DRM binary + run-hwc3.sh" >> "$LOG"
    else
        echo "HWC3-DRM already bind-mounted; skipped" >> "$LOG"
    fi
else
    echo "ERROR: $MODDIR/files/android.hardware.composer.hwc3-service.drm missing!" >> "$LOG"
fi

# 3. Deploy Mesa Turnip Vulkan ICD (skip copy if already bind-mounted to avoid SIGBUS)
if [ -f "$MODDIR/files/vulkan.freedreno.so" ]; then
    if ! grep -q " /vendor/lib64/hw/vulkan.adreno.so " /proc/mounts 2>/dev/null; then
        cp -f "$MODDIR/files/vulkan.freedreno.so" "$STAGE/vulkan.freedreno.so"
        chmod 0644 "$STAGE/vulkan.freedreno.so"
        chcon u:object_r:same_process_hal_file:s0 "$STAGE/vulkan.freedreno.so" 2>/dev/null || true
        mount --bind "$STAGE/vulkan.freedreno.so" /vendor/lib64/hw/vulkan.adreno.so 2>>"$LOG"
        echo "Deployed Mesa Turnip (MSM DRM) -> /vendor/lib64/hw/vulkan.adreno.so" >> "$LOG"
    else
        echo "Turnip Vulkan ICD already bind-mounted; skipped" >> "$LOG"
    fi
else
    echo "ERROR: $MODDIR/files/vulkan.freedreno.so missing!" >> "$LOG"
fi

echo "=== alioth_ack618_gfx post-fs-data done ===" >> "$LOG"
