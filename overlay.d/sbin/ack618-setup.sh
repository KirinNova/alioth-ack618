#!/system/bin/sh
# Redmi K40 (alioth / SM8250-AC) ACK 6.18 post-fs-data setup for HyperOS 4
LOG=/data/local/tmp/ack618_setup.log
if ! mkdir /dev/.ack618_setup_done 2>/dev/null; then
  echo "=== ack618-setup skipped (already ran) ===" >> "$LOG"
  exit 0
fi
echo "=== alioth ack618-setup on $(uname -r) ===" > "$LOG"

# Graphics & HyperOS / Turnip baseline properties
if [ -x /debug_ramdisk/resetprop ]; then
  /debug_ramdisk/resetprop ro.hardware.egl angle 2>>"$LOG"
  /debug_ramdisk/resetprop ro.hwui.use_vulkan true 2>>"$LOG"
  /debug_ramdisk/resetprop debug.hwui.renderer skiavk 2>>"$LOG"
  /debug_ramdisk/resetprop ro.bluetooth.a2dp_offload.supported false 2>>"$LOG"
  /debug_ramdisk/resetprop persist.bluetooth.a2dp_offload.disabled true 2>>"$LOG"
  /debug_ramdisk/resetprop ro.product.vendor.device alioth 2>>"$LOG"
  /debug_ramdisk/resetprop ro.product.vendor.name alioth 2>>"$LOG"
  /debug_ramdisk/resetprop ro.vendor.qspm.enable false 2>>"$LOG"
  /debug_ramdisk/resetprop sys.use_memfd false 2>>"$LOG"
  /debug_ramdisk/resetprop persist.vendor.radio.hw_mbn_update 0 2>>"$LOG"
  /debug_ramdisk/resetprop persist.vendor.radio.sw_mbn_update 0 2>>"$LOG"
  /debug_ramdisk/resetprop persist.radio.modem_mbn_check 0 2>>"$LOG"
fi

# Expose panel backlight sysfs nodes to HyperOS lights HAL
for bl in /sys/class/backlight/*; do
  [ -d "$bl" ] || continue
  chmod 0666 "$bl/brightness" "$bl/bl_power" 2>/dev/null || true
done

# Deploy the mainline DRM graphics stack (HWC3-DRM + Turnip) only when running
# on a mainline MSM DRM kernel (no /dev/kgsl-3d0) and skip paths already bound
# by the Magisk module's own post-fs-data.sh to prevent double mounts / ETXTBSY.
if [ -c /dev/kgsl-3d0 ]; then
  echo "KGSL device present; skipping mainline DRM HWC3/Turnip bind-mounts" >> "$LOG"
else
  GFX_MOD=""
  for m in /data/adb/modules/*; do
    [ -f "$m/files/android.hardware.composer.hwc3-service.drm" ] && GFX_MOD="$m" && break
    [ -f "$m/files/vulkan.freedreno.so" ] && GFX_MOD="$m" && break
  done
  for dsi_conn in /sys/class/drm/card*-DSI-1; do
    [ -e "$dsi_conn" ] || continue
    card_name=$(basename "$dsi_conn" | sed 's/-DSI-1$//')
    setprop vendor.hwc.drm.device "/dev/dri/$card_name"
    echo "HWC3 DRM device: /dev/dri/$card_name" >> "$LOG"
    break
  done
  mkdir -p /data/vendor/display/hwc3
  if [ -n "$GFX_MOD" ] && [ -f "$GFX_MOD/files/hwc3-drm.xml" ] &&      ! grep -q " /vendor/etc/vintf/manifest/vendor.qti.hardware.display.composer-service.xml " /proc/mounts 2>/dev/null; then
    cp -f "$GFX_MOD/files/hwc3-drm.xml" /data/vendor/display/hwc3/hwc3-drm.xml
    chmod 0644 /data/vendor/display/hwc3/hwc3-drm.xml
    chcon u:object_r:vendor_configs_file:s0 /data/vendor/display/hwc3/hwc3-drm.xml 2>/dev/null || true
    mount --bind /data/vendor/display/hwc3/hwc3-drm.xml /vendor/etc/vintf/manifest/vendor.qti.hardware.display.composer-service.xml 2>>"$LOG"
  fi
  if [ -n "$GFX_MOD" ] && [ -f "$GFX_MOD/files/empty-manifest.xml" ] &&      [ -f /vendor/etc/vintf/manifest/android.hardware.thermal@2.0-service.qti.xml ] &&      ! grep -q " /vendor/etc/vintf/manifest/android.hardware.thermal@2.0-service.qti.xml " /proc/mounts 2>/dev/null; then
    cp -f "$GFX_MOD/files/empty-manifest.xml" /data/vendor/display/hwc3/empty-manifest.xml
    chmod 0644 /data/vendor/display/hwc3/empty-manifest.xml
    chcon u:object_r:vendor_configs_file:s0 /data/vendor/display/hwc3/empty-manifest.xml 2>/dev/null || true
    mount --bind /data/vendor/display/hwc3/empty-manifest.xml /vendor/etc/vintf/manifest/android.hardware.thermal@2.0-service.qti.xml 2>>"$LOG"
  fi
  if [ -n "$GFX_MOD" ] && [ -f "$GFX_MOD/files/android.hardware.composer.hwc3-service.drm" ] &&      ! grep -q " /vendor/bin/hw/vendor.qti.hardware.display.composer-service " /proc/mounts 2>/dev/null; then
    cp -f "$GFX_MOD/files/android.hardware.composer.hwc3-service.drm" /data/vendor/display/hwc3/hwc3-drm
    chmod 0755 /data/vendor/display/hwc3 /data/vendor/display/hwc3/hwc3-drm
    chown system:graphics /data/vendor/display/hwc3 /data/vendor/display/hwc3/hwc3-drm 2>/dev/null || true
    chcon u:object_r:hal_graphics_composer_default_exec:s0 /data/vendor/display/hwc3/hwc3-drm 2>/dev/null || true
    RUN_HWC=""
    for r in "$GFX_MOD/files/run-hwc3.sh" /debug_ramdisk/run-hwc3.sh; do
      [ -f "$r" ] && RUN_HWC="$r" && break
    done
    if [ -n "$RUN_HWC" ]; then
      cp -f "$RUN_HWC" /data/vendor/display/hwc3/run-hwc3.sh
      chmod 0755 /data/vendor/display/hwc3/run-hwc3.sh
      chown system:graphics /data/vendor/display/hwc3/run-hwc3.sh 2>/dev/null || true
      chcon u:object_r:hal_graphics_composer_default_exec:s0 /data/vendor/display/hwc3/run-hwc3.sh 2>/dev/null || true
      mount --bind /data/vendor/display/hwc3/run-hwc3.sh /vendor/bin/hw/vendor.qti.hardware.display.composer-service 2>>"$LOG"
      echo "Deployed HWC3-DRM from $GFX_MOD" >> "$LOG"
    else
      echo "HWC3-DRM binary found but run-hwc3.sh is missing" >> "$LOG"
    fi
  fi
  VK_SRC=""
  for v in "$GFX_MOD/files/vulkan.freedreno.so" "$GFX_MOD/files/vulkan.adreno_yuvfix.so" /debug_ramdisk/vulkan.freedreno.so; do
    [ -f "$v" ] && VK_SRC="$v" && break
  done
  if [ -n "$VK_SRC" ] && ! grep -q " /vendor/lib64/hw/vulkan.adreno.so " /proc/mounts 2>/dev/null; then
    cp -f "$VK_SRC" /data/vendor/display/hwc3/vulkan.freedreno.so
    chmod 0644 /data/vendor/display/hwc3/vulkan.freedreno.so
    chcon u:object_r:same_process_hal_file:s0 /data/vendor/display/hwc3/vulkan.freedreno.so 2>/dev/null || true
    mount --bind /data/vendor/display/hwc3/vulkan.freedreno.so /vendor/lib64/hw/vulkan.adreno.so 2>>"$LOG"
    echo "Deployed Turnip from $VK_SRC" >> "$LOG"
  fi
  if [ -z "$GFX_MOD" ]; then
    echo "HWC3-DRM module not found; stock Qualcomm composer/KGSL path will be used" >> "$LOG"
  fi
fi

# Stage DSP / Venus / Audio / Haptics firmware
mkdir -p /data/vendor/firmware/update /data/vendor/firmware/update/cirrus
for pat in adsp slpi cdsp venus; do
  for f in /vendor/firmware_mnt/image/${pat}.*; do
    [ -f "$f" ] && ln -sf "$f" /data/vendor/firmware/update/$(basename "$f")
  done
done

# AW8697 SRAM waveform firmware + CS35L41 DSP1 Speaker Protection + EQ firmware
[ -f /vendor/firmware/aw8697_haptic.bin ] && cp -f /vendor/firmware/aw8697_haptic.bin /data/vendor/firmware/update/aw8697_haptic.bin
if [ -f /vendor/firmware/cs35l41-dsp1-spk-prot-revb2.wmfw ]; then
  rm -f /data/vendor/firmware/update/cirrus/cs35l41-dsp1-spk-prot.wmfw /data/vendor/firmware/update/cirrus/cs35l41-dsp1-spk-prot.bin
  cp -f /vendor/firmware/cs35l41-dsp1-spk-prot-revb2.wmfw /data/vendor/firmware/update/cirrus/cs35l41-dsp1-spk-prot.wmfw
  cp -f /vendor/firmware/cs35l41-dsp1-spk-prot-revb2.bin /data/vendor/firmware/update/cirrus/cs35l41-dsp1-spk-prot.bin
  chmod 0644 /data/vendor/firmware/update/cirrus/* /data/vendor/firmware/update/aw8697_haptic.bin 2>/dev/null || true
fi

# Stage Adreno a650 GPU, QCA6390 Wi-Fi/BT, and SDX55M 5G modem firmware
mkdir -p /data/vendor/firmware/update/qca /data/vendor/firmware/update/ath11k/QCA6390/hw2.0 /data/vendor/firmware/update/qcom
[ -d /vendor/firmware_mnt/image/sdx55m ] && ln -sfn /vendor/firmware_mnt/image/sdx55m /data/vendor/firmware/update/qcom/sdx55m
for f in /vendor/firmware/a650_zap.*; do
  [ -f "$f" ] && cp -f "$f" "/data/vendor/firmware/update/$(basename "$f")" && chmod 0644 "/data/vendor/firmware/update/$(basename "$f")"
done
for f in /vendor/firmware/qcom/a650_*; do
  [ -f "$f" ] && cp -f "$f" "/data/vendor/firmware/update/qcom/$(basename "$f")" && chmod 0644 "/data/vendor/firmware/update/qcom/$(basename "$f")"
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
setprop wlan.driver.status ok

for rf in regulatory.db regulatory.db.p7s; do
  [ -f "/vendor/firmware/$rf" ] && [ ! -f "/data/vendor/firmware/update/$rf" ] && cp -f "/vendor/firmware/$rf" "/data/vendor/firmware/update/$rf" && chmod 0644 "/data/vendor/firmware/update/$rf"
done
[ -f /data/vendor/firmware/update/regulatory.db ] && iw reg reload 2>>"$LOG" || true

# AW8697 haptic sysfs permissions for HyperOS VibratorManagerService
for node in activate duration gain vmax state index ram_vbat_comp activate_mode effect_id auto_boost seq loop rtp; do
  chmod 0666 "/sys/bus/i2c/devices/2-005a/$node" 2>/dev/null || true
  chown system:system "/sys/bus/i2c/devices/2-005a/$node" 2>/dev/null || true
done

# Side-mounted Goodix fingerprint & xiaomi-touch permissions
chmod 0666 /dev/goodix_fp /dev/xiaomi-touch 2>/dev/null || true
chown system:system /dev/goodix_fp /dev/xiaomi-touch 2>/dev/null || true

# IR Blaster permissions
chmod 0666 /dev/lirc0 2>/dev/null || true
chown system:system /dev/lirc0 2>/dev/null || true

# Expose QCA6390 UART to Android Bluetooth HAL (/dev/ttyHS0)
for tty in /dev/ttyHS1 /dev/ttyHS0 /dev/ttyMSM1; do
  if [ -c "$tty" ]; then
    [ "$tty" != "/dev/ttyHS0" ] && ln -sf "$tty" /dev/ttyHS0
    chmod 0666 "$tty" /dev/btpower 2>/dev/null || true
    chown bluetooth:bluetooth "$tty" /dev/btpower 2>/dev/null || true
    break
  fi
done

# Auto-boot ADSP/SLPI/CDSP remoteprocs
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
    chmod 0666 "$src" "$dst" 2>/dev/null || true
  fi
done

# Bind ath11k Wi-Fi if firmware staged after initial probe
if [ -f /data/vendor/firmware/update/ath11k/QCA6390/hw2.0/amss.bin ] && [ ! -e /sys/class/net/wlan0 ]; then
  echo 0000:01:00.0 > /sys/bus/pci/drivers/ath11k_pci/bind 2>/dev/null || true
fi

# SDX55M 5G Modem MHI bring-up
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

echo "=== alioth ack618-setup done ===" >> "$LOG"
