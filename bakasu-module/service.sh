#!/system/bin/sh
# Redmi K40 (alioth / SM8250-AC) ACK 6.18 BakaSU/KernelSU late_start service script
# Replaces Magisk overlay.d/init.ack618.rc boot_completed and service-stop triggers.

LOG=/data/local/tmp/alioth_bakasu_service.log
echo "=== alioth_ack618 BakaSU service.sh on $(uname -r) ===" > "$LOG"

# Guard: only run on mainline MSM DRM kernels
if [ -c /dev/kgsl-3d0 ]; then
    echo "Stock KGSL kernel detected; exiting." >> "$LOG"
    exit 0
fi

# Stop conflicting Xiaomi/QTI proprietary display & legacy services during early boot
stop_proprietary_services() {
    for svc in \
        vendor.displayfeature-hal-1-0 \
        vendor.xiaomi.hardware.displayfeature_aidl-service \
        vendor.qti.hardware.display.color-service \
        vendor.qti.hardware.display.demura-service \
        vendor.qti.hardware.display.config-service \
        vendor.qdcmss \
        vendor.dataqti \
        loc_sys_service; do
        if [ "$(getprop "init.svc.$svc" 2>/dev/null)" = "running" ]; then
            stop "$svc" 2>/dev/null || true
            echo "Stopped $svc" >> "$LOG"
        fi
    done
}

# Poll during boot animation so proprietary display services don't stall SurfaceFlinger
for _t in 1 2 3 4 5 6 7 8 9 10 11 12; do
    stop_proprietary_services
    [ "$(getprop sys.boot_completed 2>/dev/null)" = "1" ] && break
    sleep 2
done

# Post-boot MGLRU, uclamp, FastRPC symlinks, and CS35L41 speaker mixer init
[ -w /sys/kernel/mm/lru_gen/enabled ] && echo y > /sys/kernel/mm/lru_gen/enabled 2>/dev/null || true
[ -w /dev/cpuctl/top-app/cpu.uclamp.latency_sensitive ] && echo 1 > /dev/cpuctl/top-app/cpu.uclamp.latency_sensitive 2>/dev/null || true
[ -w /dev/cpuctl/top-app/cpu.uclamp.min ] && echo 25 > /dev/cpuctl/top-app/cpu.uclamp.min 2>/dev/null || true
[ -w /dev/cpuctl/foreground/cpu.uclamp.latency_sensitive ] && echo 1 > /dev/cpuctl/foreground/cpu.uclamp.latency_sensitive 2>/dev/null || true
[ -w /dev/cpuctl/background/cpu.uclamp.max ] && echo 50 > /dev/cpuctl/background/cpu.uclamp.max 2>/dev/null || true

if [ -c /dev/adsprpc-smd ]; then
    ln -sf /dev/adsprpc-smd /dev/sdsprpc-smd
    chcon -h --reference=/dev/adsprpc-smd /dev/sdsprpc-smd 2>/dev/null || chcon -h u:object_r:qdsp_device:s0 /dev/sdsprpc-smd 2>/dev/null || true
    chmod 0666 /dev/adsprpc-smd 2>/dev/null || true
fi
if [ -c /dev/fastrpc-cdsp ]; then
    ln -sf /dev/fastrpc-cdsp /dev/cdsprpc-smd
    chcon -h --reference=/dev/fastrpc-cdsp /dev/cdsprpc-smd 2>/dev/null || chcon -h u:object_r:qdsp_device:s0 /dev/cdsprpc-smd 2>/dev/null || true
    chmod 0666 /dev/fastrpc-cdsp 2>/dev/null || true
fi

if command -v tinymix >/dev/null 2>&1; then
    tinymix 'LCV DSP1 Preload Switch' 1 2>>"$LOG" || true
    tinymix 'RCV DSP1 Preload Switch' 1 2>>"$LOG" || true
    tinymix 'LCV PCM Source' 'DSP' 2>>"$LOG" || true
    tinymix 'RCV PCM Source' 'DSP' 2>>"$LOG" || true
    tinymix 'LCV Digital PCM Volume' 817 2>>"$LOG" || true
    tinymix 'RCV Digital PCM Volume' 817 2>>"$LOG" || true
    tinymix 'LCV Analog PCM Volume' 12 2>>"$LOG" || true
    tinymix 'RCV Analog PCM Volume' 12 2>>"$LOG" || true
fi

# Re-assert DWC3 runtime PM awake after boot_completed so ADB stays connected
for udev in /sys/bus/platform/devices/a6f8800.usb /sys/bus/platform/devices/a600000.dwc3 /sys/bus/platform/devices/88e3000.phy; do
    [ -w "$udev/power/control" ] && echo on > "$udev/power/control" 2>/dev/null || true
done

stop_proprietary_services
echo "=== alioth_ack618 BakaSU service.sh done ===" >> "$LOG"
