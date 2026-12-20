#!/system/bin/sh
# Redmi K40 (alioth / SM8250-AC) ACK 6.18 embedded ramdisk late_start service script
# Runs on ACK 6.18 (ext-kgsl + stock SDM Composer). Preserves stock QTI/Xiaomi display services.

# Guard: activate only on ACK 6.18 kernels
case "$(uname -r)" in
    6.18*) ;;
    *) exit 0 ;;
esac

# Atomic single-run lock per boot (prevents double execution)
mkdir /dev/.alioth_svc_lock 2>/dev/null || exit 0

LOG=/data/local/tmp/alioth_runtime_svc.log
echo "=== alioth_ack618 runtime service.sh on $(uname -r) ===" > "$LOG"
chmod 0644 "$LOG" 2>/dev/null || true

# Keep DWC3 USB runtime PM awake early so ADB stays connected during boot
keep_usb_awake() {
    for udev in /sys/bus/platform/devices/a6f8800.usb /sys/bus/platform/devices/a600000.dwc3 /sys/bus/platform/devices/88e3000.phy; do
        [ -w "$udev/power/control" ] && echo on > "$udev/power/control" 2>/dev/null || true
    done
}
keep_usb_awake

# Wait for sys.boot_completed=1 (bounded to 60s)
for _t in $(seq 1 30); do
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
keep_usb_awake

echo "=== alioth_ack618 runtime service.sh done ===" >> "$LOG"
