#!/usr/bin/env bash
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
SRC="${SRC:?SRC must point to SM8250-AC ACK 6.18 kernel tree (psyche)}"
OUT="${OUT:-$REPO_ROOT/out-ci}"
DIST="${DIST:-$REPO_ROOT/dist}"
DTS_DIR="$SRC/arch/arm64/boot/dts/qcom"
EXPECTED_KERNEL_RELEASE="6.18.68-Ikun-KirinNova"
# Known-good BakaSU commit from the successful build of this tree.
BAKASU_REF="3048ad8f707e6b72bb9f49da910a1a8e703f085a"

# Pin kernel release to exact 6.18.68-Ikun-KirinNova (no trailing '+' or git sha)
# and stamp real build date/time (CST) instead of 1970 epoch.
sed -i 's/^SUBLEVEL = .*/SUBLEVEL = 68/' "$SRC/Makefile"
sed -i 's/^EXTRAVERSION = .*/EXTRAVERSION =/' "$SRC/Makefile"
rm -f "$SRC"/localversion* "$SRC"/.scmversion
export LOCALVERSION=""
export KBUILD_BUILD_TIMESTAMP="${KBUILD_BUILD_TIMESTAMP:-$(TZ=Asia/Shanghai date)}"
echo "=== Kernel release target: 6.18.68-Ikun-KirinNova | Build timestamp: $KBUILD_BUILD_TIMESTAMP ==="

LD_ARGS=()
if [ -n "${CLANG_DIR:-}" ] && [ -x "$CLANG_DIR/bin/clang" ]; then
  export PATH="$CLANG_DIR/bin:$PATH"
  LLVM_ARG="LLVM=$CLANG_DIR/bin/"
  CC_ARG="CC=ccache $CLANG_DIR/bin/clang"
  HOSTCC_ARG="HOSTCC=gcc"
  STRIP_BIN="$CLANG_DIR/bin/llvm-strip"
  export LLVM="$CLANG_DIR/bin/"
  chmod +x "$REPO_ROOT/scripts/ld-alioth"
  LD_ARGS=("LD=$REPO_ROOT/scripts/ld-alioth")
  echo "=== Using AOSP prebuilt Clang: $("$CLANG_DIR/bin/clang" --version | head -1) ==="
else
  LLVM_ARG="LLVM=1"
  CC_ARG="CC=ccache clang"
  HOSTCC_ARG="HOSTCC=ccache clang"
  STRIP_BIN="llvm-strip"
  export LLVM=""
  echo "=== Using system Clang: $(clang --version | head -1) ==="
fi

export PATH="/usr/lib/ccache:$PATH"
export CCACHE_DIR="${CCACHE_DIR:-$HOME/.cache/ccache}"
export CCACHE_MAXSIZE="4G"
export CCACHE_BASEDIR="$(dirname "$SRC")"
export CCACHE_NOHASHDIR=1
export CCACHE_SLOPPINESS="file_macro,time_macros,include_file_mtime,include_file_ctime"
ccache -z || true

echo "=== Installing QSEECOM + shmbridge + /dev/ion shim ==="
SRC="$SRC" bash "$REPO_ROOT/scripts/install-qseecom.sh"

echo "=== Adapting psyche SM8250-AC display/SDE/DSI/PHY/clocks/ICE/UFS/ext-kgsl for alioth ==="
python3 "$REPO_ROOT/scripts/patch-psyche-for-alioth.py" "$SRC"

echo "=== Patching SM8250 GPI / MSM VMA / SimpleDRM / UBWC ==="
python3 "$REPO_ROOT/scripts/gpi-sm8250-ee-offset.py" "$SRC/drivers/dma/qcom/gpi.c"
python3 "$REPO_ROOT/scripts/patch-msm-vma-deadlock.py" "$SRC/drivers/gpu/drm/msm/msm_gem_vma.c"
python3 "$REPO_ROOT/scripts/patch-simpledrm-abgr.py" "$SRC"
python3 - "$SRC/drivers/soc/qcom/ubwc_config.c" << 'PYEOF'
import sys
from pathlib import Path
p = Path(sys.argv[1])
s = p.read_text()
if '"qcom,kona"' not in s:
    s = s.replace(
        '\t{ .compatible = "qcom,sm8250", .data = &sm8250_data, },\n',
        '\t{ .compatible = "qcom,sm8250", .data = &sm8250_data, },\n\t{ .compatible = "qcom,kona", .data = &sm8250_data, },\n',
        1,
    )
    p.write_text(s)
    print("Patched ubwc_config.c with qcom,kona -> sm8250_data")
PYEOF

echo "=== Installing Redmi K40 (alioth) Panel (AMS667XX01), Touch (FT8756 SPI), and shared SM8250 drivers ==="
cp "$REPO_ROOT/drivers/alioth/panel-samsung-ams667xx01.c" "$SRC/drivers/gpu/drm/panel/"
cp "$REPO_ROOT/drivers/alioth/ft8756.c" "$SRC/drivers/input/touchscreen/"
cp "$REPO_ROOT/drivers/alioth/pm8150b-battery.c" "$SRC/drivers/power/supply/"
cp "$REPO_ROOT/drivers/alioth/qca6390-btpower.c" "$SRC/drivers/bluetooth/"
cp "$REPO_ROOT/drivers/alioth/aw8697-haptic.c" "$SRC/drivers/input/misc/"
cp "$REPO_ROOT/drivers/alioth/nq-nci.c" "$SRC/drivers/misc/"
cp "$REPO_ROOT/drivers/alioth/goodix-fp.c" "$SRC/drivers/misc/"
cp "$REPO_ROOT/drivers/alioth/fpc1020-fp.c" "$SRC/drivers/misc/"

python3 "$REPO_ROOT/scripts/patch-fastrpc-compat.py" "$SRC/drivers/misc/fastrpc.c"

python3 "$REPO_ROOT/scripts/patch-sm8250-cs35l41.py" "$SRC/sound/soc/qcom/sm8250.c"
python3 "$REPO_ROOT/scripts/patch-sm8250-tdm.py" "$SRC/sound/soc/qcom/sm8250.c"
python3 "$REPO_ROOT/scripts/patch-q6asm-period.py" "$SRC/sound/soc/qcom/qdsp6/q6asm-dai.c"
python3 "$REPO_ROOT/scripts/patch-ath11k-regd.py" "$SRC/drivers/net/wireless/ath/ath11k/wmi.c"

echo "=== Applying alioth Tertiary TDM audio patches (if applicable) ==="
for p in "$REPO_ROOT/patches/alioth/"*.patch; do
  [ -f "$p" ] || continue
  if git -C "$SRC" apply --check "$p" 2>/dev/null; then
    git -C "$SRC" apply "$p"
    echo "Applied $(basename "$p")"
  else
    echo "NOTE: Skipping $(basename "$p") (already applied or context changed)"
  fi
done

echo "=== Installing Q6Voice DT binding header (using psyche built-in SND_SOC_QDSP6_VOICE) ==="
cp "$REPO_ROOT/drivers/q6voice/qcom,q6voice.h" "$SRC/include/dt-bindings/sound/"
grep -q "CONFIG_SND_SOC_QDSP6_VOICE" "$SRC/sound/soc/qcom/qdsp6/Makefile" || {
  echo "ERROR: psyche kernel tree missing CONFIG_SND_SOC_QDSP6_VOICE" >&2
  exit 1
}

grep -q "panel-samsung-ams667xx01.o" "$SRC/drivers/gpu/drm/panel/Makefile" || \
  echo 'obj-$(CONFIG_DRM_MIPI_DSI) += panel-samsung-ams667xx01.o' >> "$SRC/drivers/gpu/drm/panel/Makefile"
grep -q "ft8756.o" "$SRC/drivers/input/touchscreen/Makefile" || \
  echo 'obj-$(CONFIG_INPUT_TOUCHSCREEN) += ft8756.o' >> "$SRC/drivers/input/touchscreen/Makefile"
grep -q "pm8150b-battery.o" "$SRC/drivers/power/supply/Makefile" || \
  echo 'obj-$(CONFIG_POWER_SUPPLY) += pm8150b-battery.o' >> "$SRC/drivers/power/supply/Makefile"
grep -q "qca6390-btpower.o" "$SRC/drivers/bluetooth/Makefile" || \
  echo 'obj-$(CONFIG_POWER_SEQUENCING_QCOM_WCN) += qca6390-btpower.o' >> "$SRC/drivers/bluetooth/Makefile"
grep -q "aw8697-haptic.o" "$SRC/drivers/input/misc/Makefile" || \
  echo 'obj-$(CONFIG_INPUT_FF_MEMLESS) += aw8697-haptic.o' >> "$SRC/drivers/input/misc/Makefile"
grep -q "nq-nci.o" "$SRC/drivers/misc/Makefile" || \
  echo 'obj-y += nq-nci.o' >> "$SRC/drivers/misc/Makefile"
grep -q "goodix-fp.o" "$SRC/drivers/misc/Makefile" || \
  echo 'obj-y += goodix-fp.o' >> "$SRC/drivers/misc/Makefile"
grep -q "fpc1020-fp.o" "$SRC/drivers/misc/Makefile" || \
  echo 'obj-y += fpc1020-fp.o' >> "$SRC/drivers/misc/Makefile"

python3 - "$SRC/drivers/clk/qcom/dispcc-sm8250.c" << 'PYEOF'
import sys
from pathlib import Path
p = Path(sys.argv[1])
s = p.read_text()
for clk, pdata in (
    ("disp_cc_mdss_byte0_clk_src", "disp_cc_parent_data_2"),
    ("disp_cc_mdss_pclk0_clk_src", "disp_cc_parent_data_6"),
):
    old = f'\t\t.name = "{clk}",\n\t\t.parent_data = {pdata},\n\t\t.num_parents = ARRAY_SIZE({pdata}),\n\t\t.flags = CLK_SET_RATE_PARENT,'
    new = f'\t\t.name = "{clk}",\n\t\t.parent_data = {pdata},\n\t\t.num_parents = ARRAY_SIZE({pdata}),\n\t\t.flags = CLK_SET_RATE_PARENT | CLK_OPS_PARENT_ENABLE,'
    if new in s:
        print(f"Already patched dispcc-sm8250.c: {clk} CLK_OPS_PARENT_ENABLE")
    elif old in s:
        s = s.replace(old, new, 1)
        print(f"Patched dispcc-sm8250.c: {clk} CLK_OPS_PARENT_ENABLE ({pdata})")
    else:
        sys.exit(f"ERROR: Could not locate {clk} ({pdata}) in {p}")
p.write_text(s)
PYEOF

echo "=== Installing alioth Android DTS (/soc + ICE + QSEECOM + REFGEN + ext-kgsl GPU + DRM + Touch + TDM Audio) ==="
cp "$DTS_DIR/sm8250.dtsi" "$DTS_DIR/sm8250-android-soc.dtsi"
sed -i 's/^	soc: soc@0 {/	soc: soc {/' "$DTS_DIR/sm8250-android-soc.dtsi"
sed -i 's/usb_1_dwc3: usb@a600000 {/usb_1_dwc3: dwc3@a600000 {/' "$DTS_DIR/sm8250-android-soc.dtsi"
cp "$REPO_ROOT/dts/alioth-dtbo-stubs.dtsi" "$DTS_DIR/"
cp "$REPO_ROOT/dts/sm8250-xiaomi-alioth-ack618.dts" "$DTS_DIR/"
cp "$REPO_ROOT/dts/sm8250-xiaomi-alioth-ack618-console.dts" "$DTS_DIR/"

if ! grep -q "sm8250-xiaomi-alioth-ack618.dtb" "$DTS_DIR/Makefile"; then
  echo 'dtb-$(CONFIG_ARCH_QCOM) += sm8250-xiaomi-alioth-ack618.dtb sm8250-xiaomi-alioth-ack618-console.dtb' >> "$DTS_DIR/Makefile"
fi

echo "=== Installing embedded alioth DTB loader into arch/arm64/kernel/setup.c ==="
cp "$REPO_ROOT/scripts/alioth-probe-fdt.h" "$SRC/arch/arm64/kernel/alioth-probe-fdt.h"
python3 "$REPO_ROOT/scripts/patch-setup-fdt.py" "$SRC/arch/arm64/kernel/setup.c"
echo "=== Applying SM8250 qcom-pon crash-to-bootloader failsafe ==="
python3 "$REPO_ROOT/scripts/patch-qcom-pon-failsafe.py" "$SRC/drivers/power/reset/qcom-pon.c"

echo "=== Integrating BakaSU (KernelSU downstream, pinned $BAKASU_REF) ==="
if [ -d "$SRC/KernelSU/.git" ]; then
  # The cached clone may be left on the previous pinned commit; the upstream
  # setup script runs 'git pull', which requires a branch, not a detached HEAD.
  git -C "$SRC/KernelSU" checkout -f main 2>/dev/null || true
fi
bakasu_setup="$(mktemp)"
trap 'rm -f "$bakasu_setup"' EXIT
curl -LSsf --retry 8 --retry-delay 5 --retry-all-errors --connect-timeout 20 \
  "https://raw.githubusercontent.com/Baka-SU/BakaSU/$BAKASU_REF/kernel/setup.sh" -o "$bakasu_setup"
( cd "$SRC" && bash "$bakasu_setup" "$BAKASU_REF" )
got_bakasu="$(git -C "$SRC/KernelSU" rev-parse HEAD 2>/dev/null || true)"
if [ "$got_bakasu" != "$BAKASU_REF" ]; then
  echo "ERROR: BakaSU checkout is '$got_bakasu', expected '$BAKASU_REF'" >&2
  exit 1
fi

echo "=== Staging built-in Adreno 650 & regulatory.db firmware into $SRC/firmware ==="
mkdir -p "$SRC/firmware"
cp -r "$REPO_ROOT/firmware/." "$SRC/firmware/"

echo "=== Configuring ACK 6.18 (gki_defconfig + alioth-ack618.fragment) ==="
mkdir -p "$OUT" "$DIST"
make -C "$SRC" O="$OUT" ARCH=arm64 "$LLVM_ARG" LLVM_IAS=1 "${LD_ARGS[@]}" gki_defconfig
"$SRC/scripts/kconfig/merge_config.sh" -m -O "$OUT" "$OUT/.config" "$REPO_ROOT/alioth-ack618.fragment"
make -C "$SRC" O="$OUT" ARCH=arm64 "$LLVM_ARG" LLVM_IAS=1 "${LD_ARGS[@]}" olddefconfig

echo "=== Verifying key configs are built-in (=y) ==="
for sym in CONFIG_LTO_NONE CONFIG_RELOCATABLE CONFIG_RANDOMIZE_BASE CONFIG_ARM_QCOM_CPUFREQ_HW CONFIG_ARM64_4K_PAGES CONFIG_ARM64_VA_BITS_39 CONFIG_RFKILL CONFIG_QRTR CONFIG_QRTR_SMD CONFIG_QRTR_MHI CONFIG_QCOM_IPCC CONFIG_PCI_PWRCTRL_PWRSEQ CONFIG_ATH11K_PCI CONFIG_BT_HCIUART CONFIG_RPMSG_QCOM_GLINK_SMEM CONFIG_PINCTRL_LPASS_LPI CONFIG_PINCTRL_SM8250_LPASS_LPI CONFIG_REGULATOR_QCOM_REFGEN CONFIG_QCOM_LLCC CONFIG_EROFS_FS CONFIG_F2FS_FS CONFIG_QCOM_INLINE_CRYPTO_ENGINE CONFIG_DRM_SIMPLEDRM CONFIG_FRAMEBUFFER_CONSOLE CONFIG_FONT_TER16x32 CONFIG_FB_DEVICE CONFIG_USB_DWC3_DUAL_ROLE CONFIG_USB_CONFIGFS_F_FS CONFIG_ANDROID_USB_CONFIGFS_UEVENT CONFIG_KALLSYMS_ALL CONFIG_TRACEPOINTS CONFIG_HAVE_SYSCALL_TRACEPOINTS CONFIG_KPROBES CONFIG_KRETPROBES CONFIG_KSU CONFIG_KSU_TRACEPOINT_HOOK CONFIG_KSU_MULTI_MANAGER_SUPPORT CONFIG_ASHMEM CONFIG_MHI_BUS_SAT CONFIG_SND_SOC_QDSP6_VOICE CONFIG_DEVFREQ_GOV_SIMPLE_ONDEMAND; do
  if ! grep -q "^${sym}=y$" "$OUT/.config"; then
    echo "ERROR: ${sym} is NOT =y in .config! Got: $(grep "^${sym}=" "$OUT/.config" || echo unset)"
    exit 1
  fi
done
if ! grep -q "^CONFIG_MHI_BUS_PCI_GENERIC=m$" "$OUT/.config"; then
  echo "ERROR: CONFIG_MHI_BUS_PCI_GENERIC is NOT =m in .config! Got: $(grep "^CONFIG_MHI_BUS_PCI_GENERIC=" "$OUT/.config" || echo unset)"
  exit 1
fi
if grep -q "^CONFIG_EFI=y$" "$OUT/.config"; then
  echo "ERROR: CONFIG_EFI is still =y in .config! Expected unset for K40 ABL compatibility."
  exit 1
fi
if ! grep -q '^CONFIG_CMDLINE=""$' "$OUT/.config"; then
  echo "ERROR: CONFIG_CMDLINE must stay empty so ABL/FDT chosen bootargs are used."
  exit 1
fi

echo "=== Building DTB (with -@ for __symbols__ so ABL dtbo applies if flashed to vendor_boot) ==="
make -C "$SRC" O="$OUT" ARCH=arm64 "$LLVM_ARG" LLVM_IAS=1 "${LD_ARGS[@]}" DTC_FLAGS="-@" \
  qcom/sm8250-xiaomi-alioth-ack618.dtb qcom/sm8250-xiaomi-alioth-ack618-console.dtb

echo "=== Hardening both DTBs (9 shadow symbols + 3x msm-id + /memory + remove PSCI domain-idle-states) ==="
for dtb in \
  "$OUT/arch/arm64/boot/dts/qcom/sm8250-xiaomi-alioth-ack618.dtb" \
  "$OUT/arch/arm64/boot/dts/qcom/sm8250-xiaomi-alioth-ack618-console.dtb"; do
  for sym in mdss_mdp pcie1 sdhc_2 soc spmi_bus tlmm xbl_aop_mem sde_dsi_active ts_active; do
    fdtput -t s "$dtb" /__symbols__ "$sym" "/dtbo-stubs/shadow-${sym}"
  done
  fdtput -t x "$dtb" / qcom,msm-id 0x164 0x20001 0x164 0x20000 0x164 0x10000
  fdtput -r "$dtb" /memory@80000000 2>/dev/null || true
  fdtput -c "$dtb" /memory 2>/dev/null || true
  fdtput -t s "$dtb" /memory device_type memory
  fdtput -t x "$dtb" /memory reg 0 0 0 0
  for i in 0 1 2 3 4 5 6 7; do
    fdtput -d "$dtb" "/psci/power-domain-cpu${i}" domain-idle-states 2>/dev/null || true
  done
  fdtput -d "$dtb" /psci/power-domain-cpu-cluster0 domain-idle-states 2>/dev/null || true
done

cp "$OUT/arch/arm64/boot/dts/qcom/sm8250-xiaomi-alioth-ack618.dtb" "$DIST/"
cp "$OUT/arch/arm64/boot/dts/qcom/sm8250-xiaomi-alioth-ack618-console.dtb" "$DIST/"
cp "$OUT/.config" "$DIST/effective.config"

render_dtb_inc() {
  local dtb_file="$1"
  local inc_file="$SRC/arch/arm64/kernel/alioth-probe-dtb.inc"
  local dtb_bytes
  dtb_bytes=$(stat -c %s "$dtb_file")
  echo "Embedding $dtb_file ($dtb_bytes bytes) -> $inc_file"
  if (( dtb_bytes > 262144 )); then
    echo "ERROR: DTB size $dtb_bytes exceeds SZ_256K (262144)!" >&2
    exit 1
  fi
  python3 - "$dtb_file" "$inc_file" << 'PYEOF'
from pathlib import Path
import sys
data = Path(sys.argv[1]).read_bytes()
lines = [
    "\t" + ", ".join(f"0x{b:02x}" for b in data[start:start + 16]) + ",\n"
    for start in range(0, len(data), 16)
]
Path(sys.argv[2]).write_text("".join(lines), encoding="utf-8", newline="\n")
PYEOF
}

if [ "${DTB_ONLY:-0}" != "1" ]; then
  echo "=== [1/3] Building Full E4 DRM+SDE Image + modules (embedded hardened full DTB) ==="
  render_dtb_inc "$DIST/sm8250-xiaomi-alioth-ack618.dtb"
  DIAG_KMSG_FLAG=()
  if [ "${ALIOTH_DIAG_KMSG:-1}" = "1" ]; then
    DIAG_KMSG_FLAG=("CFLAGS_n_null.o=-include $REPO_ROOT/scripts/alioth-diag-kmsg.c")
  fi
  make -C "$SRC" O="$OUT" ARCH=arm64 "$LLVM_ARG" LLVM_IAS=1 "${LD_ARGS[@]}" \
    "$CC_ARG" "$HOSTCC_ARG" "${DIAG_KMSG_FLAG[@]}" \
    -j"$(nproc)" Image Image.gz modules
  built_release="$(cat "$OUT/include/config/kernel.release" 2>/dev/null || true)"
  if [ "$built_release" != "$EXPECTED_KERNEL_RELEASE" ]; then
    echo "ERROR: kernel release is '$built_release', expected '$EXPECTED_KERNEL_RELEASE'" >&2
    exit 1
  fi
  echo "Verified kernel release: $built_release"
  cp "$OUT/arch/arm64/boot/Image" "$DIST/Image-full"
  cp "$OUT/arch/arm64/boot/Image.gz" "$DIST/Image.gz"
  [ -f "$OUT/Module.symvers" ] && cp "$OUT/Module.symvers" "$DIST/Module.symvers"

  MHI_KO_SRC="$OUT/drivers/bus/mhi/host/mhi_pci_generic.ko"
  if [ ! -f "$MHI_KO_SRC" ]; then
    echo "ERROR: expected in-tree module not found: $MHI_KO_SRC" >&2
    exit 1
  fi
  "$STRIP_BIN" --strip-debug -o "$DIST/mhi_pci_generic.ko" "$MHI_KO_SRC"
  if [ -f "$OUT/certs/signing_key.pem" ] && [ -f "$OUT/certs/signing_key.x509" ] && [ -x "$OUT/scripts/sign-file" ]; then
    "$OUT/scripts/sign-file" sha256 "$OUT/certs/signing_key.pem" "$OUT/certs/signing_key.x509" "$DIST/mhi_pci_generic.ko"
  fi
  MHI_DEPS="$(modinfo -F depends "$DIST/mhi_pci_generic.ko" || true)"
  if [ -n "$MHI_DEPS" ]; then
    echo "ERROR: mhi_pci_generic.ko has unexpected module dependencies: $MHI_DEPS" >&2
    exit 1
  fi
  MHI_VERMAGIC="$(modinfo -F vermagic "$DIST/mhi_pci_generic.ko" || true)"
  case "$MHI_VERMAGIC" in
    "$EXPECTED_KERNEL_RELEASE"*) ;;
    *)
      echo "ERROR: mhi_pci_generic.ko vermagic '$MHI_VERMAGIC' does not match '$EXPECTED_KERNEL_RELEASE'" >&2
      exit 1
      ;;
  esac
  echo "Verified mhi_pci_generic.ko: vermagic=$MHI_VERMAGIC depends=(none)"

  echo "=== [2/3] Building out-of-tree ext-kgsl (msm_kgsl.ko) against vmlinux.symvers ==="
  KGSL_BUILD="$OUT/ext-kgsl"
  rm -rf "$KGSL_BUILD"
  mkdir -p "$KGSL_BUILD"
  cp -a "$SRC/psyche/external/ext-kgsl/." "$KGSL_BUILD/"
  if [ -s "$OUT/vmlinux.symvers" ]; then
    cp "$OUT/vmlinux.symvers" "$OUT/Module.symvers"
  fi
  make -C "$OUT" ARCH=arm64 "$LLVM_ARG" LLVM_IAS=1 "${LD_ARGS[@]}" \
    M="$KGSL_BUILD" KGSL_PATH="$KGSL_BUILD" KERNEL_SRC="$SRC" \
    -j"$(nproc)" modules
  "$STRIP_BIN" --strip-debug -o "$DIST/msm_kgsl.ko" "$KGSL_BUILD/msm_kgsl.ko"
  if [ -f "$OUT/certs/signing_key.pem" ] && [ -f "$OUT/certs/signing_key.x509" ] && [ -x "$OUT/scripts/sign-file" ]; then
    "$OUT/scripts/sign-file" sha256 "$OUT/certs/signing_key.pem" "$OUT/certs/signing_key.x509" "$DIST/msm_kgsl.ko"
  fi
  KGSL_DEPS="$(modinfo -F depends "$DIST/msm_kgsl.ko" || true)"
  if [ -n "$KGSL_DEPS" ]; then
    echo "ERROR: msm_kgsl.ko has unexpected module dependencies: $KGSL_DEPS" >&2
    exit 1
  fi
  KGSL_VERMAGIC="$(modinfo -F vermagic "$DIST/msm_kgsl.ko" || true)"
  case "$KGSL_VERMAGIC" in
    "$EXPECTED_KERNEL_RELEASE"*) ;;
    *)
      echo "ERROR: msm_kgsl.ko vermagic '$KGSL_VERMAGIC' does not match '$EXPECTED_KERNEL_RELEASE'" >&2
      exit 1
      ;;
  esac
  echo "Verified msm_kgsl.ko: vermagic=$KGSL_VERMAGIC depends=(none)"

  echo "=== [3/3] Relinking Console simpledrm+fbcon Image (embedded hardened console DTB) ==="
  render_dtb_inc "$DIST/sm8250-xiaomi-alioth-ack618-console.dtb"
  rm -f "$OUT/arch/arm64/kernel/setup.o"
  make -C "$SRC" O="$OUT" ARCH=arm64 "$LLVM_ARG" LLVM_IAS=1 "${LD_ARGS[@]}" \
    "$CC_ARG" "$HOSTCC_ARG" \
    "CFLAGS_setup.o=-DALIOTH_EMBED_CONSOLE" \
    -j"$(nproc)" Image
  cp "$OUT/arch/arm64/boot/Image" "$DIST/Image-console"
fi

ccache -s || true
ls -lh "$DIST"
