#!/system/bin/sh
# Redmi K40 (alioth / SM8250-AC) ACK 6.18 BakaSU/KernelSU post-fs-data script
# Architecture: out-of-tree ext-kgsl (/dev/kgsl-3d0) + stock Adreno EGL/Vulkan +
#               stock QCOM SDM Composer (SDE compat layer in msm_drm).
# 100% Magisk-free & strictly SELinux Enforcing.

MODDIR=${0%/*}
LOG=/data/local/tmp/alioth_bakasu_module.log

# Guard: activate only on ACK 6.18 kernels
case "$(uname -r)" in
    6.18*) ;;
    *) exit 0 ;;
esac

# Atomic single-run lock per boot (prevents race between alioth-init-wrap and ksud)
mkdir /dev/.alioth_pfd_lock 2>/dev/null || exit 0

echo "=== alioth_ack618 post-fs-data (ext-kgsl + stock SDM) on $(uname -r) ===" > "$LOG"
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

set_ro_prop() {
    if [ -n "$RESETPROP" ]; then
        # Always use -n (memory-only, non-persistent) so persist.* never pollutes /data/property
        "$RESETPROP" -n "$1" "$2" 2>>"$LOG"
    else
        case "$1" in
            persist.*) ;;
            *) setprop "$1" "$2" 2>>"$LOG" ;;
        esac
    fi
}

# Clean up any leftover persist.graphics.egl from earlier Turnip/ANGLE experiments
if [ -n "$RESETPROP" ]; then
    "$RESETPROP" -p -d persist.graphics.egl 2>/dev/null || true
fi

# 1. Kernel VM / threads tuning & Stock SDM Composer stability properties (matches lmi)
if [ -d /dev/memcg ]; then
    mkdir -p /dev/memcg/mimd/critical0 /dev/memcg/mimd/critical1 /dev/memcg/mimd/critical2              /dev/memcg/camera/service 2>/dev/null || true
    chown root:system /dev/memcg/mimd /dev/memcg/mimd/critical0 /dev/memcg/mimd/critical1 /dev/memcg/mimd/critical2 2>/dev/null || true
    chown system:system /dev/memcg/camera /dev/memcg/camera/service 2>/dev/null || true
fi
echo 1048576 > /proc/sys/vm/max_map_count 2>/dev/null || true
echo 131072 > /proc/sys/kernel/threads-max 2>/dev/null || true

set_ro_prop vendor.display.enable_async_powermode 0
set_ro_prop vendor.display.disable_skip_validate 1
set_ro_prop vendor.display.disable_fast_path 1

set_ro_prop ro.bluetooth.a2dp_offload.supported false
set_ro_prop persist.bluetooth.a2dp_offload.disabled true
set_ro_prop ro.vendor.qspm.enable false
set_ro_prop sys.use_memfd false
set_ro_prop vendor.usb.use_ffs_mtp 1
set_ro_prop wifi.direct.interface p2p-dev-wlan0
set_ro_prop persist.vendor.radio.hw_mbn_update 0
set_ro_prop persist.vendor.radio.sw_mbn_update 0
set_ro_prop persist.radio.modem_mbn_check 0

# Keep DWC3 USB controller & QCOM glue out of runtime suspend so ADB/USB never drops on idle
for udev in /sys/bus/platform/devices/a6f8800.usb /sys/bus/platform/devices/a600000.dwc3 /sys/bus/platform/devices/88e3000.phy; do
    [ -w "$udev/power/control" ] && echo on > "$udev/power/control" 2>/dev/null || true
done

# 2. Enforcing device-node permissions & SELinux labels
chmod 0666 /dev/ion /dev/qseecom 2>/dev/null || true
chcon u:object_r:ion_device:s0 /dev/ion 2>/dev/null || true
chcon u:object_r:tee_device:s0 /dev/qseecom 2>/dev/null || true

if [ -c /dev/kgsl-3d0 ]; then
    chmod 0666 /dev/kgsl-3d0 2>/dev/null || true
    chcon u:object_r:gpu_device:s0 /dev/kgsl-3d0 2>/dev/null || true
    echo "kgsl-3d0 ready: $(ls -lZ /dev/kgsl-3d0 2>/dev/null)" >> "$LOG"
else
    echo "WARN: /dev/kgsl-3d0 not yet present at post-fs-data" >> "$LOG"
fi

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

if [ -d /dev/dri ]; then
    chmod 0755 /dev/dri 2>/dev/null || true
    chmod 0666 /dev/dri/card* 2>/dev/null || true
    chown system:graphics /dev/dri/card* 2>/dev/null || true
    chcon u:object_r:graphics_device:s0 /dev/dri/card* 2>/dev/null || true
fi

if [ -d /sys/class/backlight/panel0-backlight ]; then
    chown system:system /sys/class/backlight/panel0-backlight/brightness 2>/dev/null || true
    chmod 0664 /sys/class/backlight/panel0-backlight/brightness 2>/dev/null || true
fi

echo "=== alioth_ack618 post-fs-data done ===" >> "$LOG"
