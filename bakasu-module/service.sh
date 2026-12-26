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

# Bring up QCA6390 Wi-Fi (ath11k_pci) + factory MAC + wlan.driver.status after boot_completed
# (SDX55M loads via embedded mhi_pci_generic.ko in post-fs-data.sh; slpi/cdsp remain deferred)
(
    if [ -d /sys/bus/pci/devices/0000:01:00.0 ] && [ ! -d /sys/class/net/wlan0 ]; then
        [ -e /sys/bus/pci/drivers/ath11k_pci/0000:01:00.0 ] && \
            echo 0000:01:00.0 > /sys/bus/pci/drivers/ath11k_pci/unbind 2>>"$LOG" || true
        sleep 1
        echo 0000:01:00.0 > /sys/bus/pci/drivers/ath11k_pci/bind 2>>"$LOG" || true
        echo "post-boot ath11k_pci bind triggered" >> "$LOG"
        for _w in $(seq 1 15); do
            [ -d /sys/class/net/wlan0 ] && break
            sleep 1
        done
    fi

    if [ -d /sys/class/net/wlan0 ]; then
        RAW_MAC=$(sed -n 's/^wlan0=\([0-9a-fA-F]\{12\}\).*/\1/p' /mnt/vendor/persist/wlan_mac.bin 2>/dev/null | head -n 1)
        if [ -n "$RAW_MAC" ]; then
            FMT_MAC=$(echo "$RAW_MAC" | sed 's/\(..\)\(..\)\(..\)\(..\)\(..\)\(..\)/\1:\2:\3:\4:\5:\6/')
            ip link set wlan0 address "$FMT_MAC" 2>>"$LOG" || true
            echo "wlan0 MAC set from persist" >> "$LOG"
        fi
        setprop wlan.driver.status ok 2>>"$LOG" || true
        echo "wlan0 ready: $(ip link show wlan0 2>/dev/null | tr '\n' ' ')" >> "$LOG"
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

# Bring up ADSP remoteproc (verified clean on 6.18: msm/adsp/audio_pd UP) so APR/q6asm
# registers the SM8250 dual-CS35L41 sound card. Keep slpi & cdsp deferred until TZ/XPU fix.
for rp in /sys/class/remoteproc/remoteproc*; do
    [ -r "$rp/name" ] || continue
    if [ "$(cat "$rp/name" 2>/dev/null)" = "adsp" ]; then
        if [ "$(cat "$rp/state" 2>/dev/null)" = "offline" ]; then
            echo start > "$rp/state" 2>>"$LOG" || true
            echo "Started ADSP remoteproc ($rp): state=$(cat "$rp/state" 2>/dev/null)" >> "$LOG"
            for _a in 1 2 3 4 5; do
                grep -q '[0-9]' /proc/asound/cards 2>/dev/null && break
                sleep 1
            done
        fi
        break
    fi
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

# Bring up SDX55M 5G modem Mission Mode (AMSS) in background after ADSP is online
# Uses stock /vendor/bin/ks directly (kernel wwan_core.c splits >32 KiB writes natively)
# Stages real UFS EFS partitions (mdm1m9kefs1..3 / modemst1/modemst2/fsg) as read-only
# RAM copies in /dev/alioth_sdx55_ks so real device EFS partitions are never modified.
(
    KS_LOG=/data/local/tmp/alioth_modem_ks.log
    FW_SDX55=/vendor/firmware_mnt/image/sdx55m
    KS_STAGE=/dev/alioth_sdx55_ks
    KS_WORK=/dev/alioth_sdx55_work

    if [ "$(getprop init.svc.vendor.qrtr-ns 2>/dev/null)" = "running" ]; then
        setprop ctl.stop vendor.qrtr-ns 2>/dev/null || true
    fi

    # Fallback insmod in case /vendor/firmware_mnt was not yet ready during post-fs-data.sh
    if [ ! -d /sys/bus/pci/drivers/mhi-pci-generic ] && [ -r "$FW_SDX55/sbl1.mbn" ]; then
        mkdir -p /dev/alioth_fw/qcom/sdx55m 2>/dev/null || true
        ln -sf "$FW_SDX55/sbl1.mbn" /dev/alioth_fw/qcom/sdx55m/sbl1.mbn 2>/dev/null || true
        [ -w /sys/module/firmware_class/parameters/path ] && \
            echo /dev/alioth_fw > /sys/module/firmware_class/parameters/path 2>/dev/null || true
        SCRIPT_DIR="${0%/*}"
        for mhi_ko in "$SCRIPT_DIR/mhi_pci_generic.ko" /data/adb/modules/alioth_ack618/mhi_pci_generic.ko; do
            if [ -r "$mhi_ko" ]; then
                insmod "$mhi_ko" 2>>"$LOG" && echo "service.sh loaded $mhi_ko" >> "$LOG"
                break
            fi
        done
    fi

    for _m in $(seq 1 60); do
        [ -c /dev/wwan0firehose0 ] && break
        sleep 1
    done
    if [ -c /dev/wwan0firehose0 ] && [ -x /vendor/bin/ks ] && [ -d "$FW_SDX55" ]; then
        mkdir -p "$KS_STAGE" "$KS_WORK" 2>/dev/null || true
        chmod 0755 "$KS_STAGE" "$KS_WORK" 2>/dev/null || true

        for _fw in "$FW_SDX55"/*; do
            [ -e "$_fw" ] || continue
            ln -sf "$_fw" "$KS_STAGE/$(basename "$_fw")" 2>/dev/null || true
        done

        BYNAME=""
        for _cand in /dev/block/bootdevice/by-name /dev/block/platform/soc/1d84000.ufshc/by-name /dev/block/by-name; do
            if [ -d "$_cand" ]; then
                BYNAME="$_cand"
                break
            fi
        done

        stage_efs_copy() {
            _dest="$1"
            shift
            for _src in "$@"; do
                if [ -b "$_src" ] || [ -r "$_src" ]; then
                    rm -f "$_dest" 2>/dev/null || true
                    if dd if="$_src" of="$_dest" bs=1M 2>/dev/null && [ -s "$_dest" ]; then
                        chmod 0444 "$_dest" 2>/dev/null || true
                        echo "staged $_dest from $_src ($(wc -c < "$_dest" 2>/dev/null) bytes)" >> "$KS_LOG"
                        return 0
                    fi
                fi
            done
            return 1
        }

        echo "=== SDX55M kickstart start (byname=${BYNAME:-none}) ===" > "$KS_LOG"
        chmod 0644 "$KS_LOG" 2>/dev/null || true
        if [ -n "$BYNAME" ]; then
            stage_efs_copy "$KS_STAGE/efs1.bin" "$BYNAME/mdm1m9kefs1" "$BYNAME/modemst1" /mnt/vendor/mdm1m9kefs1 || true
            stage_efs_copy "$KS_STAGE/efs2.bin" "$BYNAME/mdm1m9kefs2" "$BYNAME/modemst2" /mnt/vendor/mdm1m9kefs2 || true
            stage_efs_copy "$KS_STAGE/efs3.bin" "$BYNAME/mdm1m9kefs3" "$BYNAME/fsg" /mnt/vendor/mdm1m9kefs3 || true
            stage_efs_copy "$KS_STAGE/efsc.bin" "$BYNAME/mdm1m9kefsc" "$BYNAME/fsc" /mnt/vendor/mdm1m9kefsc || true
        else
            stage_efs_copy "$KS_STAGE/efs1.bin" /mnt/vendor/mdm1m9kefs1 || true
            stage_efs_copy "$KS_STAGE/efs2.bin" /mnt/vendor/mdm1m9kefs2 || true
            stage_efs_copy "$KS_STAGE/efs3.bin" /mnt/vendor/mdm1m9kefs3 || true
            stage_efs_copy "$KS_STAGE/efsc.bin" /mnt/vendor/mdm1m9kefsc || true
        fi

        [ -e /dev/mhi_0306_02.01.00_pipe_2 ] || ln -sf /dev/wwan0firehose0 /dev/mhi_0306_02.01.00_pipe_2 2>/dev/null || true
        set --
        for _pair in \
            21:sbl1.mbn 23:aop.mbn 25:tz.mbn 33:hyp.mbn \
            34:mdmddr.mbn 36:multi_image_qti.mbn 37:multi_image.mbn \
            38:xbl_cfg.elf 40:apdp.mbn 41:devcfg.mbn 42:sec.elf \
            6:apps.mbn 8:qdsp6sw.mbn 29:acdb.mbn \
            16:efs1.bin 17:efs2.bin 20:efs3.bin; do
            _file="${_pair#*:}"
            if [ -r "$KS_STAGE/$_file" ]; then
                set -- "$@" -s "$_pair"
            else
                echo "WARN: skipping missing Sahara image $_pair" >> "$KS_LOG"
            fi
        done

        timeout -s KILL 45 /vendor/bin/ks \
            -p /dev/wwan0firehose0 \
            -w "$KS_WORK/" \
            -b "$KS_STAGE/" \
            "$@" >> "$KS_LOG" 2>&1
        KS_RC=$?
        echo "ks_rc=$KS_RC" >> "$KS_LOG"
        if [ "$KS_RC" -eq 0 ]; then
            for _e in $(seq 1 20); do
                _st=$(cat /sys/bus/msm_subsys/devices/subsys0/state 2>/dev/null || echo "")
                if [ "$_st" = "ONLINE" ] && [ -c /dev/wwan0fastboot0 ]; then
                    break
                fi
                sleep 1
            done
            for _wdev in /dev/wwan0fastboot0 /dev/wwan0qcdm0 /dev/wwan0qmi0 /dev/wwan0at0; do
                [ -c "$_wdev" ] || continue
                chown radio:radio "$_wdev" 2>/dev/null || true
                chmod 0660 "$_wdev" 2>/dev/null || true
            done
            [ -c /dev/wwan0fastboot0 ] && ln -sf /dev/wwan0fastboot0 /dev/mhi_0306_02.01.00_pipe_10 2>/dev/null || true
            [ -c /dev/wwan0qcdm0 ] && ln -sf /dev/wwan0qcdm0 /dev/mhi_0306_02.01.00_pipe_4 2>/dev/null || true
            [ -c /dev/wwan0qmi0 ] && ln -sf /dev/wwan0qmi0 /dev/mhi_0306_02.01.00_pipe_14 2>/dev/null || true
            [ -c /dev/wwan0at0 ] && ln -sf /dev/wwan0at0 /dev/mhi_0306_02.01.00_pipe_32 2>/dev/null || true

            for sdir in /sys/bus/esoc/devices/esoc* /sys/bus/msm_subsys/devices/subsys*; do
                [ -d "$sdir" ] || continue
                chmod 0444 "$sdir/esoc_name" "$sdir/esoc_link" "$sdir/esoc_link_info" "$sdir/name" "$sdir/state" 2>/dev/null || true
            done
            if [ -c /dev/esoc-0 ]; then
                chown system:radio /dev/esoc-0 2>/dev/null || true
                chmod 0660 /dev/esoc-0 2>/dev/null || true
            fi

            # Restart vendor radio/QMI daemons so libmdmdetect + qcrild re-probe ONLINE SDX55M over QRTR_MHI
            for _svc in vendor.pd_mapper vendor.per_mgr vendor.netmgrd vendor.dataqti \
                        vendor.qcrild vendor.qcrild2 vendor.ril-daemon \
                        vendor.imsqmidaemon vendor.imsdatadaemon; do
                if [ -n "$(getprop "init.svc.$_svc" 2>/dev/null)" ]; then
                    setprop ctl.restart "$_svc" 2>/dev/null || true
                    echo "restarted $_svc" >> "$KS_LOG"
                fi
            done
            echo "subsys0_state=$(cat /sys/bus/msm_subsys/devices/subsys0/state 2>/dev/null || echo unknown)" >> "$KS_LOG"
        fi
        echo "SDX55M ks finished (rc=$KS_RC, subsys0=$(cat /sys/bus/msm_subsys/devices/subsys0/state 2>/dev/null || echo unknown))" >> "$LOG"
    else
        echo "SDX55M ks skipped (firehose=$( [ -c /dev/wwan0firehose0 ] && echo 1 || echo 0 ) ks=$( [ -x /vendor/bin/ks ] && echo 1 || echo 0 ) fw=$( [ -d "$FW_SDX55" ] && echo 1 || echo 0 ))" >> "$LOG"
    fi
) &

# Re-assert panel0-backlight, PM8150L torch LED, and /dev/esoc-0 permissions/labels
# after sys.boot_completed (init/ueventd restorecon can revert early post-fs-data labels)
if [ -d /sys/class/backlight/panel0-backlight ]; then
    BL_DIR=$(readlink -f /sys/class/backlight/panel0-backlight 2>/dev/null || echo /sys/class/backlight/panel0-backlight)
    for bf in brightness max_brightness bl_power; do
        [ -e "$BL_DIR/$bf" ] || continue
        chown system:system "$BL_DIR/$bf" 2>/dev/null || true
        chmod 0664 "$BL_DIR/$bf" 2>/dev/null || true
        chcon u:object_r:vendor_sysfs_graphics:s0 "$BL_DIR/$bf" 2>/dev/null || true
    done
fi
for led in /sys/class/leds/*flash* /sys/class/leds/*torch*; do
    [ -d "$led" ] || continue
    LED_REAL=$(readlink -f "$led" 2>/dev/null || echo "$led")
    for f in brightness max_brightness trigger flash_strobe flash_timeout flash_brightness max_flash_brightness; do
        [ -e "$LED_REAL/$f" ] || continue
        chown system:camera "$LED_REAL/$f" 2>/dev/null || true
        chmod 0664 "$LED_REAL/$f" 2>/dev/null || true
        chcon u:object_r:sysfs_leds:s0 "$LED_REAL/$f" 2>/dev/null || true
    done
done
if [ -c /dev/esoc-0 ]; then
    chown system:radio /dev/esoc-0 2>/dev/null || true
    chmod 0660 /dev/esoc-0 2>/dev/null || true
fi

# Re-assert DWC3 runtime PM awake after boot_completed so ADB stays connected
keep_usb_awake

echo "=== alioth_ack618 runtime service.sh done ===" >> "$LOG"
