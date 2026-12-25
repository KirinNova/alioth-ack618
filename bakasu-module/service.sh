#!/system/bin/sh
# Redmi K40 (alioth / SM8250-AC) ACK 6.18 runtime service script
# Shared by ramdisk/runtime/ and bakasu-module/; keep both copies identical
# (scripts/check-repo.sh verifies this before every build).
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

# Re-check offline remoteprocs, SDX55M MHI, and QCA6390 Wi-Fi asynchronously after boot_completed
(
    for rp in /sys/class/remoteproc/remoteproc*; do
        [ -d "$rp" ] || continue
        if [ "$(cat "$rp/state" 2>/dev/null)" = "offline" ]; then
            echo start > "$rp/state" 2>>"$LOG" || true
            echo "post-boot remoteproc $(basename "$rp"): $(cat "$rp/state" 2>/dev/null)" >> "$LOG"
        fi
    done

    if [ -d /sys/bus/pci/devices/0002:01:00.0 ] && [ ! -d /sys/bus/mhi/devices/mhi0 ]; then
        [ -e /sys/bus/pci/drivers/mhi-pci-generic/0002:01:00.0 ] && \
            echo 0002:01:00.0 > /sys/bus/pci/drivers/mhi-pci-generic/unbind 2>>"$LOG" || true
        echo 0002:01:00.0 > /sys/bus/pci/drivers/mhi-pci-generic/bind 2>>"$LOG" || true
        echo "post-boot mhi-pci-generic rebind triggered" >> "$LOG"
    fi

    if [ -d /sys/bus/pci/devices/0000:01:00.0 ] && [ ! -d /sys/class/net/wlan0 ]; then
        [ -e /sys/bus/pci/drivers/ath11k_pci/0000:01:00.0 ] && \
            echo 0000:01:00.0 > /sys/bus/pci/drivers/ath11k_pci/unbind 2>>"$LOG" || true
        echo 0000:01:00.0 > /sys/bus/pci/drivers/ath11k_pci/bind 2>>"$LOG" || true
        echo "post-boot ath11k_pci rebind triggered" >> "$LOG"
    fi
) &

# Label the real per-domain FastRPC nodes. Never alias one DSP domain to another:
# the 4.19 client opens adsprpc-smd/sdsprpc-smd/cdsprpc-smd by domain.
for dev in adsprpc-smd adsprpc-smd-secure sdsprpc-smd sdsprpc-smd-secure \
           cdsprpc-smd cdsprpc-smd-secure mdsprpc-smd mdsprpc-smd-secure; do
    [ -c "/dev/$dev" ] || continue
    chmod 0666 "/dev/$dev" 2>/dev/null || true
    chcon u:object_r:qdsp_device:s0 "/dev/$dev" 2>/dev/null || true
done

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
