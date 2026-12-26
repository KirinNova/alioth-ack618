#!/system/bin/sh
# Redmi K40 (alioth / SM8250-AC) ACK 6.18 runtime post-fs-data script
# Shared by ramdisk/runtime/ and bakasu-module/; keep both copies identical
# (scripts/check-repo.sh verifies this before every build).
# Architecture: out-of-tree ext-kgsl (/dev/kgsl-3d0) + stock Adreno EGL/Vulkan +
#               stock QCOM SDM Composer (SDE compat layer in msm_drm).
# 100% Magisk-free & strictly SELinux Enforcing.

LOG=/data/local/tmp/alioth_runtime_pfd.log

# Guard: activate only on ACK 6.18 kernels
case "$(uname -r)" in
    6.18*) ;;
    *) exit 0 ;;
esac

# Atomic single-run lock per boot (prevents double execution)
mkdir /dev/.alioth_pfd_lock 2>/dev/null || exit 0

echo "=== alioth_ack618 runtime post-fs-data (ext-kgsl + stock SDM) on $(uname -r) ===" > "$LOG"
chmod 0644 "$LOG" 2>/dev/null || true
echo "ctx=$(cat /proc/self/attr/current 2>/dev/null) uid=$(id -u 2>/dev/null)" >> "$LOG"

# Locate BakaSU / KernelSU resetprop if present on /data/adb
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

# Clear any stale graphics EGL property from an earlier boot image
if [ -n "$RESETPROP" ]; then
    "$RESETPROP" -p -d persist.graphics.egl 2>/dev/null || true
fi

# 1. HyperOS 4 / Android 17 memcg groups, VM limits & Stock SDM Composer stability properties
if [ -d /dev/memcg ]; then
    mkdir -p /dev/memcg/mimd/critical0 /dev/memcg/mimd/critical1 /dev/memcg/mimd/critical2 \
             /dev/memcg/camera/service 2>/dev/null || true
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

# Relabel ACK 6.18 3d00000.gpu gpu_model node to match stock vendor_file_contexts
if [ -r /sys/class/kgsl/kgsl-3d0/gpu_model ]; then
    GPU_MODEL_REAL=$(readlink -f /sys/class/kgsl/kgsl-3d0/gpu_model 2>/dev/null || echo /sys/class/kgsl/kgsl-3d0/gpu_model)
    chcon u:object_r:vendor_sysfs_kgsl_gpu_model:s0 "$GPU_MODEL_REAL" 2>/dev/null || true
    echo "gpu_model labeled: $(ls -Z "$GPU_MODEL_REAL" 2>/dev/null)" >> "$LOG"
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

# Relabel ACK 6.18 ae00000.display-subsystem backlight nodes to vendor_sysfs_graphics
# so Lights HAL and QCOM SDM Composer can write brightness under SELinux Enforcing
if [ -d /sys/class/backlight/panel0-backlight ]; then
    BL_DIR=$(readlink -f /sys/class/backlight/panel0-backlight 2>/dev/null || echo /sys/class/backlight/panel0-backlight)
    for bf in brightness max_brightness bl_power; do
        [ -e "$BL_DIR/$bf" ] || continue
        chown system:system "$BL_DIR/$bf" 2>/dev/null || true
        chmod 0664 "$BL_DIR/$bf" 2>/dev/null || true
        chcon u:object_r:vendor_sysfs_graphics:s0 "$BL_DIR/$bf" 2>/dev/null || true
    done
    echo "backlight labeled: $(ls -lZ "$BL_DIR/brightness" 2>/dev/null)" >> "$LOG"
fi

# 3. Fingerprint device nodes (Goodix + FPC1020/1540)
if [ -c /dev/goodix_fp ]; then
    chown system:system /dev/goodix_fp 2>/dev/null || true
    chmod 0666 /dev/goodix_fp 2>/dev/null || true
    echo "goodix_fp ready: $(ls -lZ /dev/goodix_fp 2>/dev/null)" >> "$LOG"
fi

if [ -d /sys/devices/platform/soc/soc:fpc1020 ]; then
    FPC_DIR=/sys/devices/platform/soc/soc:fpc1020
    for f in irq_enable wakeup_enable hw_reset regulator_enable compatible_all device_prepare fingerdown_wait clk_enable; do
        [ -e "$FPC_DIR/$f" ] || continue
        chown system:system "$FPC_DIR/$f" 2>/dev/null || true
        chmod 0664 "$FPC_DIR/$f" 2>/dev/null || true
    done
    if [ -e "$FPC_DIR/irq" ]; then
        chown system:system "$FPC_DIR/irq" 2>/dev/null || true
        chmod 0444 "$FPC_DIR/irq" 2>/dev/null || true
    fi
    echo "fpc1020 sysfs ready: $FPC_DIR" >> "$LOG"
fi

# 4. PM8150L dual-LED flash/torch sysfs permissions & SELinux labels
for led in /sys/class/leds/*flash* /sys/class/leds/*torch*; do
    [ -d "$led" ] || continue
    LED_REAL=$(readlink -f "$led" 2>/dev/null || echo "$led")
    for f in brightness max_brightness trigger flash_strobe flash_timeout flash_brightness max_flash_brightness; do
        [ -e "$LED_REAL/$f" ] || continue
        chown system:camera "$LED_REAL/$f" 2>/dev/null || true
        chmod 0664 "$LED_REAL/$f" 2>/dev/null || true
        chcon u:object_r:sysfs_leds:s0 "$LED_REAL/$f" 2>/dev/null || true
    done
    echo "flash led ready: $LED_REAL" >> "$LOG"
done

# 4b. Bluetooth UART permissions & SELinux label (hsuart0 = &uart6 registers /dev/ttyHS0 directly)
if [ -c /dev/ttyHS0 ]; then
    chown bluetooth:bluetooth /dev/ttyHS0 2>/dev/null || true
    chmod 0660 /dev/ttyHS0 2>/dev/null || true
    chcon u:object_r:hci_attach_dev:s0 /dev/ttyHS0 2>/dev/null || true
    echo "bt uart /dev/ttyHS0 ready: $(ls -lZ /dev/ttyHS0 2>/dev/null)" >> "$LOG"
elif [ -c /dev/ttyHS1 ]; then
    chown bluetooth:bluetooth /dev/ttyHS1 2>/dev/null || true
    chmod 0660 /dev/ttyHS1 2>/dev/null || true
    chcon u:object_r:hci_attach_dev:s0 /dev/ttyHS1 2>/dev/null || true
    if [ ! -e /dev/ttyHS0 ]; then
        ln -sf /dev/ttyHS1 /dev/ttyHS0 2>/dev/null || true
        chcon -h u:object_r:hci_attach_dev:s0 /dev/ttyHS0 2>/dev/null || true
        echo "Linked /dev/ttyHS1 -> /dev/ttyHS0" >> "$LOG"
    fi
fi

# 4c. Create /dev/wlan control node expected by stock android.hardware.wifi@1.0-service
# (mainline ath11k_pci does not create qca_cld3's /dev/wlan; cloning /dev/null satisfies access/write checks)
if [ ! -e /dev/wlan ]; then
    mknod /dev/wlan c 1 3 2>/dev/null || true
    chmod 0666 /dev/wlan 2>/dev/null || true
    restorecon /dev/wlan 2>/dev/null || chcon u:object_r:vendor_wlan_device:s0 /dev/wlan 2>/dev/null || true
    echo "wlan ctrl node ready: $(ls -lZ /dev/wlan 2>/dev/null)" >> "$LOG"
fi

# 5. Stage Qualcomm vendor firmware paths & bring up built-in remoteprocs, SDX55M MHI, and QCA6390 Wi-Fi
# Built-in drivers probe at 0.7s-2.0s before /vendor and /vendor/firmware_mnt mount.
FW_STAGE=/dev/alioth_fw
mkdir -p "$FW_STAGE/qcom/sdx55m" "$FW_STAGE/ath11k/QCA6390/hw2.0" "$FW_STAGE/qcom/vpu-1.0" 2>/dev/null || true

stage_fw_link() {
    dest="$1"
    shift
    [ -e "$dest" ] && return 0
    for src in "$@"; do
        if [ -r "$src" ]; then
            ln -sf "$src" "$dest" 2>/dev/null && echo "fw link: $dest -> $src" >> "$LOG" && return 0
        fi
    done
    return 1
}

stage_fw_link "$FW_STAGE/qcom/sdx55m/sbl1.mbn" \
    /vendor/firmware_mnt/image/sdx55m/sbl1.mbn \
    /vendor/firmware/qcom/sdx55m/sbl1.mbn \
    /vendor/firmware_mnt/image/qcom/sdx55m/sbl1.mbn \
    /vendor/firmware_mnt/image/sbl1.mbn || true

stage_fw_link "$FW_STAGE/ath11k/QCA6390/hw2.0/amss.bin" \
    /vendor/firmware_mnt/image/qca6390/amss20.bin \
    /vendor/firmware/ath11k/QCA6390/hw2.0/amss.bin \
    /vendor/firmware/wlan/qca_cld/qca6390/amss.bin \
    /vendor/firmware_mnt/image/amss20.bin \
    /vendor/firmware_mnt/image/amss.bin || true

stage_fw_link "$FW_STAGE/ath11k/QCA6390/hw2.0/m3.bin" \
    /vendor/firmware_mnt/image/qca6390/m3.bin \
    /vendor/firmware/ath11k/QCA6390/hw2.0/m3.bin \
    /vendor/firmware/wlan/qca_cld/qca6390/m3.bin \
    /vendor/firmware_mnt/image/m3.bin || true

# Link raw single-board BDF ELF (bd_k11a.elf for Redmi K40 CN M2012K11AC) as board.bin,
# NOT board-2.bin (ath11k expects QCA-ATH11K-BOARD multi-board magic in board-2.bin and
# falls back to raw board.bin when board-2.bin is absent).
stage_fw_link "$FW_STAGE/ath11k/QCA6390/hw2.0/board.bin" \
    /vendor/firmware_mnt/image/qca6390/bd_k11a.elf \
    /vendor/firmware_mnt/image/qca6390/bdwlan.elf \
    /vendor/firmware/wlan/qca_cld/qca6390/bd_k11a.elf \
    /vendor/firmware/wlan/qca_cld/qca6390/bdwlan.elf || true

stage_fw_link "$FW_STAGE/ath11k/QCA6390/hw2.0/regdb.bin" \
    /vendor/firmware_mnt/image/qca6390/regdb.bin || true

stage_fw_link "$FW_STAGE/qcom/vpu-1.0/venus.mbn" \
    /vendor/firmware_mnt/image/venus.mbn \
    /vendor/firmware/venus.mbn \
    /vendor/firmware_mnt/image/qcom/vpu-1.0/venus.mbn || true

stage_fw_link "$FW_STAGE/aw8697_haptic.bin" \
    /vendor/firmware/aw8697_haptic.bin \
    /vendor/firmware_mnt/image/aw8697_haptic.bin || true

if [ -w /sys/module/firmware_class/parameters/path ]; then
    # firmware_class.path accepts a single directory; kernel fw_path[] already searches /vendor/firmware_mnt/image & /vendor/firmware
    echo "$FW_STAGE" > /sys/module/firmware_class/parameters/path 2>>"$LOG" || true
    echo "firmware_class.path=$(cat /sys/module/firmware_class/parameters/path 2>/dev/null)" >> "$LOG"
fi

# 5b. Stop legacy userspace qrtr-ns (Linux 6.18 CONFIG_QRTR=y runs in-kernel qrtr_ns)
# and load embedded mhi_pci_generic.ko AFTER sbl1.mbn is staged so SDX55M probes once cleanly
if [ "$(getprop init.svc.vendor.qrtr-ns 2>/dev/null)" = "running" ]; then
    setprop ctl.stop vendor.qrtr-ns 2>/dev/null || true
    echo "Stopped legacy vendor.qrtr-ns (in-kernel qrtr_ns active)" >> "$LOG"
fi
if [ ! -d /sys/bus/pci/drivers/mhi-pci-generic ] && [ -r "$FW_STAGE/qcom/sdx55m/sbl1.mbn" ]; then
    SCRIPT_DIR="${0%/*}"
    for mhi_ko in "$SCRIPT_DIR/mhi_pci_generic.ko" /data/adb/modules/alioth_ack618/mhi_pci_generic.ko; do
        if [ -r "$mhi_ko" ]; then
            if insmod "$mhi_ko" 2>>"$LOG"; then
                echo "Loaded embedded $mhi_ko for SDX55M 5G modem" >> "$LOG"
            else
                echo "WARN: insmod $mhi_ko failed (rc=$?)" >> "$LOG"
            fi
            break
        fi
    done
fi

# Ensure esoc/subsys sysfs nodes are world-readable for modem/wifi/GNSS daemons
for sdir in /sys/bus/esoc/devices/esoc* /sys/bus/msm_subsys/devices/subsys*; do
    [ -d "$sdir" ] || continue
    chmod 0444 "$sdir/esoc_name" "$sdir/esoc_link" "$sdir/esoc_link_info" "$sdir/name" "$sdir/state" 2>/dev/null || true
done

# Keep PCIe root/endpoint devices (QCA6390 + SDX55M) out of runtime suspend
for pdev in /sys/bus/pci/devices/*; do
    [ -w "$pdev/power/control" ] && echo on > "$pdev/power/control" 2>/dev/null || true
done

# Set /dev/esoc-0 permissions for vendor mdm_helper / rild / per_mgr
if [ -c /dev/esoc-0 ]; then
    chown system:radio /dev/esoc-0 2>/dev/null || true
    chmod 0660 /dev/esoc-0 2>/dev/null || true
    echo "esoc-0 ready: $(ls -lZ /dev/esoc-0 2>/dev/null)" >> "$LOG"
fi

# Patch /vendor/etc/data/netmgr_config.xml via read-only bind-mount (from K30 Pro 6.18 radio.h):
# Disable downstream-only rmnet_perf/shs/kfc/rsc/rsb/mhip/GRO/GSO offloads incompatible with mainline rmnet
NETMGR_ORIG=/vendor/etc/data/netmgr_config.xml
NETMGR_STAGE=/dev/alioth_netmgr_config.xml
if [ -r "$NETMGR_ORIG" ] && ! grep -q " $NETMGR_ORIG " /proc/mounts 2>/dev/null; then
    sed         -e 's/rmnet_perf="[^"]*"/rmnet_perf="0"/g'         -e 's/rmnet_shs="[^"]*"/rmnet_shs="0"/g'         -e 's/kfc_mode="[^"]*"/kfc_mode="0"/g'         -e 's/kfc_qmap="[^"]*"/kfc_qmap="0"/g'         -e 's/rsc="[^"]*"/rsc="0"/g'         -e 's/rsb="[^"]*"/rsb="0"/g'         -e 's/mhip="[^"]*"/mhip="0"/g'         -e 's/dataformat_dl_gro_enabled="[^"]*"/dataformat_dl_gro_enabled="0"/g'         -e 's/dataformat_ul_gso_enabled="[^"]*"/dataformat_ul_gso_enabled="0"/g'         -e 's/qos_via_idl="[^"]*"/qos_via_idl="0"/g'         -e 's/dataformat_agg_dl_pkt="[^"]*"/dataformat_agg_dl_pkt="1"/g'         -e 's/dataformat_agg_dl_size="[^"]*"/dataformat_agg_dl_size="4096"/g'         -e 's/dataformat_dl_data_aggregation_protocol="[^"]*"/dataformat_dl_data_aggregation_protocol="5"/g'         -e 's/dataformat_ul_data_aggregation_protocol="[^"]*"/dataformat_ul_data_aggregation_protocol="5"/g'         "$NETMGR_ORIG" > "$NETMGR_STAGE" 2>/dev/null
    if [ -s "$NETMGR_STAGE" ]; then
        chmod 0644 "$NETMGR_STAGE" 2>/dev/null || true
        chcon u:object_r:vendor_configs_file:s0 "$NETMGR_STAGE" 2>/dev/null || chcon u:object_r:vendor_file:s0 "$NETMGR_STAGE" 2>/dev/null || true
        if mount -o bind,ro "$NETMGR_STAGE" "$NETMGR_ORIG" 2>>"$LOG"; then
            echo "Bind-mounted patched netmgr_config.xml (QMAP v5 basic mode)" >> "$LOG"
        fi
    fi
fi

# Expose Qualcomm legacy Sahara pipe symlink alongside wwan0firehose0
if [ -c /dev/wwan0firehose0 ] && [ ! -e /dev/mhi_0306_02.01.00_pipe_2 ]; then
    ln -sf /dev/wwan0firehose0 /dev/mhi_0306_02.01.00_pipe_2 2>/dev/null || true
fi

# Rebind qcom-venus once venus.mbn is staged (initial probe at ~0.7s precedes /vendor/firmware_mnt)
if [ -r "$FW_STAGE/qcom/vpu-1.0/venus.mbn" ] && [ -d /sys/bus/platform/devices/aa00000.video-codec ] &&    [ ! -d /sys/bus/platform/drivers/qcom-venus/aa00000.video-codec ]; then
    echo aa00000.video-codec > /sys/bus/platform/drivers/qcom-venus/bind 2>>"$LOG" &&         echo "Rebound qcom-venus (aa00000.video-codec)" >> "$LOG" || true
fi

echo "=== alioth_ack618 runtime post-fs-data done ===" >> "$LOG"
