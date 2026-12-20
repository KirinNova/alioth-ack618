#!/system/bin/sh
# BakaSU / KernelSU installer for Redmi K40 (alioth) ACK 6.18 runtime payload

ui_print "- Installing Redmi K40 (alioth) ACK 6.18 runtime payload (v2.0)"
ui_print "- SELinux Enforcing; ext-kgsl is loaded by the boot image's alioth-init-wrap"
ui_print "- This module does not load msm_kgsl.ko by itself"

if [ ! -d "/data/adb/ksu" ] && [ -z "${KSU:-}" ]; then
  ui_print "! Warning: KernelSU / BakaSU environment not detected; module still extracted."
fi

set_perm "$MODPATH/post-fs-data.sh" 0 0 0755
set_perm "$MODPATH/service.sh" 0 0 0755
[ -f "$MODPATH/sepolicy.rule" ] && set_perm "$MODPATH/sepolicy.rule" 0 0 0600
ui_print "- Done. Reboot into ACK 6.18 (BakaSU) kernel to activate."
