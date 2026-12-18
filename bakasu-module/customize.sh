#!/system/bin/sh
# BakaSU / KernelSU installer script for Redmi K40 (alioth) ACK 6.18 (SELinux Enforcing)
ui_print "- Installing Redmi K40 (alioth) ACK 6.18 BakaSU Module (v1.6-bakasu-enforcing)"
ui_print "- Mode: 100% Magisk-free, SELinux Enforcing (sepolicy.rule + direct ELF HWC3-DRM)"

if [ ! -d "/data/adb/ksu" ] && [ -z "${KSU:-}" ]; then
  ui_print "! Warning: KernelSU / BakaSU environment not detected; module still extracted."
fi

set_perm "$MODPATH/post-fs-data.sh" 0 0 0755
set_perm "$MODPATH/service.sh" 0 0 0755
[ -f "$MODPATH/files/android.hardware.composer.hwc3-service.drm" ] && \
  set_perm "$MODPATH/files/android.hardware.composer.hwc3-service.drm" 0 2000 0755
[ -f "$MODPATH/files/vulkan.freedreno.so" ] && \
  set_perm "$MODPATH/files/vulkan.freedreno.so" 0 0 0644
if [ -d "$MODPATH/files/hwc3-lib64" ]; then
  set_perm_recursive "$MODPATH/files/hwc3-lib64" 0 0 0755 0644
fi
ui_print "- Done. Reboot into ACK 6.18 (BakaSU) kernel to activate."
