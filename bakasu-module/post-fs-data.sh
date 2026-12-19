#!/system/bin/sh
# Redmi K40 (alioth / SM8250-AC) ACK 6.18 BakaSU/KernelSU post-fs-data script
# 100% Magisk-free & strictly SELinux Enforcing (uses module sepolicy.rule).

MODDIR=${0%/*}
LOG=/data/local/tmp/alioth_bakasu_module.log

# Atomic single-run lock per boot (prevents race between alioth-init-wrap and ksud)
mkdir /dev/.alioth_pfd_lock 2>/dev/null || exit 0

echo "=== alioth_ack618 BakaSU post-fs-data on $(uname -r) ===" > "$LOG"
chmod 0644 "$LOG" 2>/dev/null || true
echo "ctx=$(cat /proc/self/attr/current 2>/dev/null) uid=$(id -u 2>/dev/null)" >> "$LOG"

# Locate BakaSU / KernelSU resetprop
RESETPROP=""
for rp in /data/adb/ksu/bin/resetprop /data/adb/ap/bin/resetprop /sbin/resetprop /system/bin/resetprop; do
    if [ -x "$rp" ]; then
        RESETPROP="$rp"
        break
    fi
done

# Guard: only activate on mainline MSM DRM kernels (no /dev/kgsl-3d0)
if [ -c /dev/kgsl-3d0 ]; then
    # Ensure no leftover persist.graphics.egl=angle stalls stock KGSL Adreno boot
    if [ -n "$RESETPROP" ]; then
        "$RESETPROP" -p -d persist.graphics.egl 2>/dev/null || true
    fi
    echo "Stock KGSL kernel detected (/dev/kgsl-3d0 exists); skipping ACK 6.18 mainline bring-up." >> "$LOG"
    exit 0
fi

set_ro_prop() {
    if [ -n "$RESETPROP" ]; then
        # Always use -n (memory-only, non-persistent) so persist.* never pollutes /data/property
        # and reverting to stock boot.img never hangs on the boot logo.
        "$RESETPROP" -n "$1" "$2" 2>>"$LOG"
    else
        case "$1" in
            persist.*) ;;
            *) setprop "$1" "$2" 2>>"$LOG" ;;
        esac
    fi
}

# 1. Kernel VM / threads tuning & HyperOS 4 / ANGLE / SkiaVK / Turnip baseline props
echo 1048576 > /proc/sys/vm/max_map_count 2>/dev/null || true
echo 131072 > /proc/sys/kernel/threads-max 2>/dev/null || true

if [ -f "$MODDIR/files/vulkan.freedreno.so" ]; then
    set_ro_prop ro.hardware.egl angle
    set_ro_prop ro.hwui.use_vulkan true
    set_ro_prop debug.hwui.renderer skiavk
    set_ro_prop debug.renderengine.backend skiavk
    set_ro_prop persist.graphics.egl angle
    set_ro_prop debug.angle.backend vulkan
else
    echo "ERROR: $MODDIR/files/vulkan.freedreno.so missing! Skipping ANGLE/SkiaVK props (SurfaceFlinger requires Turnip MSM on mainline DRM)." >> "$LOG"
fi
set_ro_prop vendor.gralloc.disable_ubwc 1
set_ro_prop debug.gralloc.gfx_ubwc_disable 1
set_ro_prop service.sf.prime_shader_cache 0
set_ro_prop ro.vendor.hwc.drm.force_disable_mrr 1
set_ro_prop vendor.hwc.drm.skip_plane_damage_clips 1
set_ro_prop vendor.hwc.drm.enable_color_pipeline 0
set_ro_prop ro.surface_flinger.use_color_management false
set_ro_prop debug.sf.enable_hwc_vds 0
set_ro_prop ro.bluetooth.a2dp_offload.supported false
set_ro_prop persist.bluetooth.a2dp_offload.disabled true
set_ro_prop ro.product.vendor.device alioth
set_ro_prop ro.product.vendor.name alioth
set_ro_prop ro.vendor.qspm.enable false
set_ro_prop sys.use_memfd false
set_ro_prop vendor.usb.use_ffs_mtp 1

# Keep DWC3 USB controller & QCOM glue out of runtime suspend so ADB never drops on idle
for udev in /sys/bus/platform/devices/a6f8800.usb /sys/bus/platform/devices/a600000.dwc3 /sys/bus/platform/devices/88e3000.phy; do
    [ -w "$udev/power/control" ] && echo on > "$udev/power/control" 2>/dev/null || true
done
set_ro_prop wifi.direct.interface p2p-dev-wlan0
set_ro_prop persist.vendor.radio.hw_mbn_update 0
set_ro_prop persist.vendor.radio.sw_mbn_update 0
set_ro_prop persist.radio.modem_mbn_check 0

# 2. Enforcing device-node permissions & SELinux labels (/dev/dri, /dev/dma_heap, /dev/ion, /dev/qseecom)
chmod 0666 /dev/ion /dev/qseecom 2>/dev/null || true
chcon u:object_r:ion_device:s0 /dev/ion 2>/dev/null || true
chcon u:object_r:tee_device:s0 /dev/qseecom 2>/dev/null || true

if [ -d /dev/dma_heap ]; then
    chmod 0755 /dev/dma_heap 2>/dev/null || true
    chmod 0666 /dev/dma_heap/* 2>/dev/null || true
    chcon u:object_r:dmabuf_system_heap_device:s0 /dev/dma_heap/system 2>/dev/null || true
    if [ -c /dev/dma_heap/system ] && [ ! -e /dev/dma_heap/qcom,system ]; then
        ln -sf /dev/dma_heap/system /dev/dma_heap/qcom,system 2>/dev/null || true
        chcon -h u:object_r:dmabuf_system_heap_device:s0 /dev/dma_heap/qcom,system 2>/dev/null || true
        echo "Linked /dev/dma_heap/system -> /dev/dma_heap/qcom,system" >> "$LOG"
    fi
fi

fix_dri_nodes() {
    if [ -d /dev/dri ]; then
        chmod 0755 /dev/dri 2>/dev/null || true
        chmod 0666 /dev/dri/card* /dev/dri/renderD* 2>/dev/null || true
        chown system:graphics /dev/dri/card* /dev/dri/renderD* 2>/dev/null || true
        chcon u:object_r:graphics_device:s0 /dev/dri/card* 2>/dev/null || true
        chcon u:object_r:gpu_device:s0 /dev/dri/renderD* 2>/dev/null || true
    fi
}
fix_dri_nodes

# 3. Locate msm_dpu DSI-1 DRM card (bounded 3s wait to avoid card0/simpledrm race)
DRM_CARD=""
for _i in 1 2 3; do
    for dsi_conn in /sys/class/drm/card*-DSI-1; do
        [ -e "$dsi_conn" ] || continue
        DRM_CARD=$(basename "$dsi_conn" | sed 's/-DSI-1$//')
        break
    done
    [ -n "$DRM_CARD" ] && break
    sleep 1
done
if [ -n "$DRM_CARD" ]; then
    set_ro_prop vendor.hwc.drm.device "/dev/dri/$DRM_CARD"
    fix_dri_nodes
    echo "Detected DSI-1 DRM card: /dev/dri/$DRM_CARD" >> "$LOG"
else
    echo "WARN: DSI-1 DRM card not yet enumerated after 3s wait." >> "$LOG"
fi

# 4. Stage HWC3-DRM, 28 patchelf APEX libs, VINTF manifests, and Mesa Turnip MSM
STAGE=/data/vendor/display/hwc3
mkdir -p "$STAGE" "$STAGE/lib64"
chmod 0755 /data/vendor/display "$STAGE" "$STAGE/lib64" 2>/dev/null || true
chown system:graphics "$STAGE" "$STAGE/lib64" 2>/dev/null || true
chcon u:object_r:vendor_file:s0 "$STAGE" "$STAGE/lib64" 2>/dev/null || true

if [ -f "$MODDIR/files/hwc3-drm.xml" ] && [ -f "$MODDIR/files/android.hardware.composer.hwc3-service.drm" ]; then
    COMPOSER_XML=""
    for cand in \
        /vendor/etc/vintf/manifest/vendor.qti.hardware.display.composer-service.xml \
        /vendor/etc/vintf/manifest/*composer*.xml; do
        if [ -f "$cand" ]; then
            COMPOSER_XML="$cand"
            break
        fi
    done
    if [ -n "$COMPOSER_XML" ] && ! grep -q " $COMPOSER_XML " /proc/mounts 2>/dev/null; then
        cp -f "$MODDIR/files/hwc3-drm.xml" "$STAGE/hwc3-drm.xml"
        chmod 0644 "$STAGE/hwc3-drm.xml"
        chcon u:object_r:vendor_configs_file:s0 "$STAGE/hwc3-drm.xml" 2>/dev/null || true
        mount --bind "$STAGE/hwc3-drm.xml" "$COMPOSER_XML" 2>>"$LOG"
        echo "Bound hwc3-drm.xml -> $COMPOSER_XML" >> "$LOG"
    fi
fi

if [ -f "$MODDIR/files/empty-manifest.xml" ] && \
   [ -f /vendor/etc/vintf/manifest/android.hardware.thermal@2.0-service.qti.xml ] && \
   ! grep -q " /vendor/etc/vintf/manifest/android.hardware.thermal@2.0-service.qti.xml " /proc/mounts 2>/dev/null; then
    cp -f "$MODDIR/files/empty-manifest.xml" "$STAGE/empty-manifest.xml"
    chmod 0644 "$STAGE/empty-manifest.xml"
    chcon u:object_r:vendor_configs_file:s0 "$STAGE/empty-manifest.xml" 2>/dev/null || true
    mount --bind "$STAGE/empty-manifest.xml" /vendor/etc/vintf/manifest/android.hardware.thermal@2.0-service.qti.xml 2>>"$LOG"
fi

if [ -f "$MODDIR/files/android.hardware.composer.hwc3-service.drm" ]; then
    if [ -d "$MODDIR/files/hwc3-lib64" ] && [ ! -f "$STAGE/lib64/drm_hwcomposer_atom_reporter.so" ]; then
        cp -f "$MODDIR/files/hwc3-lib64/"*.so "$STAGE/lib64/" 2>>"$LOG"
        chmod 0644 "$STAGE/lib64/"*.so 2>/dev/null || true
        chown system:graphics "$STAGE/lib64/"*.so 2>/dev/null || true
        chcon u:object_r:same_process_hal_file:s0 "$STAGE/lib64/"*.so 2>/dev/null || \
        chcon u:object_r:vendor_file:s0 "$STAGE/lib64/"*.so 2>/dev/null || true
        echo "Staged HWC3 APEX libs ($(ls "$STAGE/lib64/"*.so 2>/dev/null | wc -l) libs)" >> "$LOG"
    fi
    COMPOSER_BIN=""
    for cand in \
        /vendor/bin/hw/vendor.qti.hardware.display.composer-service \
        /vendor/bin/hw/*display*composer* \
        /vendor/bin/hw/*graphics*composer*; do
        if [ -f "$cand" ]; then
            COMPOSER_BIN="$cand"
            break
        fi
    done
    if [ -n "$COMPOSER_BIN" ] && ! grep -q " $COMPOSER_BIN " /proc/mounts 2>/dev/null; then
        cp -f "$MODDIR/files/android.hardware.composer.hwc3-service.drm" "$STAGE/hwc3-drm"
        chmod 0755 "$STAGE/hwc3-drm"
        chown system:graphics "$STAGE/hwc3-drm" 2>/dev/null || true
        chcon u:object_r:hal_graphics_composer_default_exec:s0 "$STAGE/hwc3-drm" 2>/dev/null || true
        mount --bind "$STAGE/hwc3-drm" "$COMPOSER_BIN" 2>>"$LOG"
        echo "Deployed HWC3-DRM ELF directly -> $COMPOSER_BIN" >> "$LOG"
    fi
else
    echo "ERROR: $MODDIR/files/android.hardware.composer.hwc3-service.drm missing! Skipping HWC3-DRM & VINTF manifest override." >> "$LOG"
fi

if [ -f "$MODDIR/files/vulkan.freedreno.so" ]; then
    if ! grep -q " /vendor/lib64/hw/vulkan.adreno.so " /proc/mounts 2>/dev/null; then
        cp -f "$MODDIR/files/vulkan.freedreno.so" "$STAGE/vulkan.freedreno.so"
        chmod 0644 "$STAGE/vulkan.freedreno.so"
        chcon u:object_r:same_process_hal_file:s0 "$STAGE/vulkan.freedreno.so" 2>/dev/null || true
        mount --bind "$STAGE/vulkan.freedreno.so" /vendor/lib64/hw/vulkan.adreno.so 2>>"$LOG"
        echo "Deployed Mesa Turnip (MSM DRM) -> /vendor/lib64/hw/vulkan.adreno.so" >> "$LOG"
    fi
fi

# 5. Expose panel backlight, haptics, fingerprint, touch, IR, & BT UART nodes
for bl in /sys/class/backlight/*; do
    [ -d "$bl" ] || continue
    chmod 0666 "$bl/brightness" "$bl/bl_power" 2>/dev/null || true
done

for awdir in /sys/bus/i2c/devices/*-005a; do
    [ -d "$awdir" ] || continue
    for node in activate duration gain vmax state index ram_vbat_comp activate_mode effect_id auto_boost seq loop rtp; do
        chmod 0666 "$awdir/$node" 2>/dev/null || true
        chown system:system "$awdir/$node" 2>/dev/null || true
    done
done

chmod 0666 /dev/goodix_fp /dev/xiaomi-touch /dev/lirc0 2>/dev/null || true
chown system:system /dev/goodix_fp /dev/xiaomi-touch /dev/lirc0 2>/dev/null || true

for tty in /dev/ttyHS1 /dev/ttyHS0 /dev/ttyMSM1; do
    if [ -c "$tty" ]; then
        if [ "$tty" != "/dev/ttyHS0" ]; then
            ln -sf "$tty" /dev/ttyHS0
            chcon -h --reference="$tty" /dev/ttyHS0 2>/dev/null || chcon -h u:object_r:hci_attach_dev:s0 /dev/ttyHS0 2>/dev/null || true
        fi
        chmod 0666 "$tty" /dev/btpower 2>/dev/null || true
        chown bluetooth:bluetooth "$tty" /dev/btpower 2>/dev/null || true
        break
    fi
done

# 6. Stage K40 DSP / Venus / Audio / Haptics / Adreno a650 / QCA6390 / SDX55M firmware
mkdir -p /data/vendor/firmware/update /data/vendor/firmware/update/cirrus \
         /data/vendor/firmware/update/qca /data/vendor/firmware/update/ath11k/QCA6390/hw2.0 \
         /data/vendor/firmware/update/qcom

for pat in adsp slpi cdsp venus; do
    for f in /vendor/firmware_mnt/image/${pat}.*; do
        [ -f "$f" ] && ln -sf "$f" /data/vendor/firmware/update/$(basename "$f")
    done
done

[ -f /vendor/firmware/aw8697_haptic.bin ] && cp -f /vendor/firmware/aw8697_haptic.bin /data/vendor/firmware/update/aw8697_haptic.bin
if [ -f /vendor/firmware/cs35l41-dsp1-spk-prot-revb2.wmfw ]; then
    rm -f /data/vendor/firmware/update/cirrus/cs35l41-dsp1-spk-prot.wmfw /data/vendor/firmware/update/cirrus/cs35l41-dsp1-spk-prot.bin
    cp -f /vendor/firmware/cs35l41-dsp1-spk-prot-revb2.wmfw /data/vendor/firmware/update/cirrus/cs35l41-dsp1-spk-prot.wmfw
    cp -f /vendor/firmware/cs35l41-dsp1-spk-prot-revb2.bin /data/vendor/firmware/update/cirrus/cs35l41-dsp1-spk-prot.bin
    chmod 0644 /data/vendor/firmware/update/cirrus/* /data/vendor/firmware/update/aw8697_haptic.bin 2>/dev/null || true
fi

[ -d /vendor/firmware_mnt/image/sdx55m ] && ln -sfn /vendor/firmware_mnt/image/sdx55m /data/vendor/firmware/update/qcom/sdx55m
for f in "$MODDIR/files/firmware"/a650_* /vendor/firmware/a650_* /vendor/firmware/qcom/a650_* /vendor/firmware_mnt/image/a650_*; do
    [ -f "$f" ] || continue
    base=$(basename "$f")
    cp -f "$f" "/data/vendor/firmware/update/$base" && chmod 0644 "/data/vendor/firmware/update/$base"
    cp -f "$f" "/data/vendor/firmware/update/qcom/$base" && chmod 0644 "/data/vendor/firmware/update/qcom/$base"
done
for f in /vendor/firmware/ath11k/QCA6390/hw2.0/*; do
    [ -f "$f" ] && cp -f "$f" "/data/vendor/firmware/update/ath11k/QCA6390/hw2.0/$(basename "$f")" && chmod 0644 "/data/vendor/firmware/update/ath11k/QCA6390/hw2.0/$(basename "$f")"
done
if [ -f /vendor/firmware_mnt/image/qca6390/bdwlan.elf ]; then
    cp -f /vendor/firmware_mnt/image/qca6390/bdwlan.elf /data/vendor/firmware/update/ath11k/QCA6390/hw2.0/board.bin
    chmod 0644 /data/vendor/firmware/update/ath11k/QCA6390/hw2.0/board.bin
    rm -f /data/vendor/firmware/update/ath11k/QCA6390/hw2.0/board-2.bin
fi
ln -sf /vendor/bt_firmware/image/htbtfw20.tlv /data/vendor/firmware/update/qca/htbtfw20.tlv
ln -sf /vendor/bt_firmware/image/htnv20.bin /data/vendor/firmware/update/qca/htnv20.bin
touch /dev/wlan && chmod 0666 /dev/wlan
set_ro_prop wlan.driver.status ok

for rf in regulatory.db regulatory.db.p7s; do
    if [ -f "/vendor/firmware/$rf" ] && [ ! -f "/data/vendor/firmware/update/$rf" ]; then
        cp -f "/vendor/firmware/$rf" "/data/vendor/firmware/update/$rf" && chmod 0644 "/data/vendor/firmware/update/$rf"
    elif [ -f "$MODDIR/files/firmware/$rf" ] && [ ! -f "/data/vendor/firmware/update/$rf" ]; then
        cp -f "$MODDIR/files/firmware/$rf" "/data/vendor/firmware/update/$rf" && chmod 0644 "/data/vendor/firmware/update/$rf"
    fi
done
[ -f /data/vendor/firmware/update/regulatory.db ] && iw reg reload 2>>"$LOG" || true

# 7. Restart composer & SurfaceFlinger if they started before mount --bind completed
if pidof vendor.qti.hardware.display.composer-service >/dev/null 2>&1 || pidof surfaceflinger >/dev/null 2>&1; then
    echo "Restarting composer & surfaceflinger to pick up bound HWC3-DRM..." >> "$LOG"
    killall -9 vendor.qti.hardware.display.composer-service 2>/dev/null || true
    for svc in $(getprop | sed -n 's/^\[init\.svc\.\([^]]*composer[^]]*\)\]:.*/\1/p'); do
        setprop ctl.restart "$svc" 2>/dev/null || true
        echo "Triggered ctl.restart $svc" >> "$LOG"
    done
    sleep 1
    setprop ctl.restart surfaceflinger 2>/dev/null || true
fi

# 8. Optional DSP remoteproc & SDX55M 5G PCIe MHI bring-up (opt-in only: unconditional
#    early-boot remoteproc start / PCIe unbind causes USB drop & hard-reset on K40)
if [ -f /data/local/tmp/alioth_enable_modem ]; then
    for rp in /sys/class/remoteproc/remoteproc*; do
        if [ -w "$rp/state" ] && [ "$(cat "$rp/state" 2>/dev/null)" = "offline" ]; then
            echo start > "$rp/state" 2>>"$LOG" &
        fi
    done
    sleep 1
    for pair in "adsprpc-smd:sdsprpc-smd" "fastrpc-cdsp:cdsprpc-smd"; do
        src="/dev/${pair%%:*}"
        dst="/dev/${pair##*:}"
        if [ -c "$src" ]; then
            ln -sf "$src" "$dst"
            chcon -h --reference="$src" "$dst" 2>/dev/null || chcon -h u:object_r:qdsp_device:s0 "$dst" 2>/dev/null || true
            chmod 0666 "$src" 2>/dev/null || true
        fi
    done
    if [ -f /data/vendor/firmware/update/ath11k/QCA6390/hw2.0/amss.bin ] && [ ! -e /sys/class/net/wlan0 ]; then
        echo 0000:01:00.0 > /sys/bus/pci/drivers/ath11k_pci/bind 2>/dev/null || true
    fi
    if [ -f /data/vendor/firmware/update/qcom/sdx55m/sbl1.mbn ] && [ -e /sys/bus/pci/devices/0002:01:00.0 ]; then
        for f in l0s_aspm l1_aspm l1_1_aspm l1_2_aspm l1_1_pcipm l1_2_pcipm; do
            echo 0 > "/sys/bus/pci/devices/0002:01:00.0/link/$f" 2>/dev/null || true
        done
        echo on > /sys/bus/pci/devices/0002:01:00.0/power/control 2>/dev/null || true
        echo on > /sys/bus/pci/devices/0002:00:00.0/power/control 2>/dev/null || true
        echo 0002:01:00.0 > /sys/bus/pci/drivers/mhi-pci-generic/unbind 2>/dev/null || true
        sleep 1
        echo 0002:01:00.0 > /sys/bus/pci/drivers/mhi-pci-generic/bind 2>/dev/null || true
    fi
fi

echo "=== alioth_ack618 BakaSU post-fs-data done ===" >> "$LOG"
chmod 0644 "$LOG" 2>/dev/null || true
sync
