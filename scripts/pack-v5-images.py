#!/usr/bin/env python3
"""
Patch alioth DTBs with the 3 v5.0 hardening fixes, pack Android Boot v3 and
Vendor Boot v3 images, verify headers, and assemble the v5.0 Windows test kit zip.
"""
import gzip
import hashlib
import os
import shutil
import struct
import subprocess
import sys
import zipfile

WORK = "/working_dir/c_c1c51788353a99bc/work"
KIT_DIR = os.path.join(WORK, "v5_kit")
OUT_DIR = "/working_dir/c_c1c51788353a99bc/artifacts/file_generation/ttl=63d/output"

STOCK_CMDLINE_FULL = (
    "console=ttyMSM0,115200n8 androidboot.hardware=qcom androidboot.console=ttyMSM0 "
    "androidboot.memcg=1 lpm_levels.sleep_disabled=1 video=vfb:640x400,bpp=32,memsize=3072000 "
    "msm_rtb.filter=0x237 service_locator.enable=1 androidboot.usbcontroller=a600000.dwc3 "
    "swiotlb=2048 loop.max_part=7 cgroup.memory=nokmem,nosocket reboot=panic_warm buildvariant=user "
    "pd_ignore_unused clk_ignore_unused"
)

STOCK_CMDLINE_CONSOLE = (
    "androidboot.hardware=qcom androidboot.console=ttyMSM0 "
    "androidboot.memcg=1 lpm_levels.sleep_disabled=1 video=vfb:640x400,bpp=32,memsize=3072000 "
    "msm_rtb.filter=0x237 service_locator.enable=1 androidboot.usbcontroller=a600000.dwc3 "
    "swiotlb=2048 loop.max_part=7 cgroup.memory=nokmem,nosocket reboot=panic_warm buildvariant=user "
    "console=tty0 fbcon=font:TER16x32 loglevel=7 ignore_loglevel pd_ignore_unused clk_ignore_unused"
)


def align(n, p):
    return ((n + p - 1) // p) * p


def pad(b, p):
    rem = len(b) % p
    return b if rem == 0 else b + b"\x00" * (p - rem)


def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def run(cmd):
    subprocess.run(cmd, check=True)


def patch_dtb(src_dtb, dst_dtb):
    shutil.copy2(src_dtb, dst_dtb)
    # 1. Add all 3 qcom,msm-id pairs
    run(["fdtput", "-t", "x", dst_dtb, "/", "qcom,msm-id",
         "0x164", "0x20001", "0x164", "0x20000", "0x164", "0x10000"])
    # 2. Replace /memory@80000000 with standard /memory node
    subprocess.run(["fdtput", "-r", dst_dtb, "/memory@80000000"], check=False)
    subprocess.run(["fdtput", "-c", dst_dtb, "/memory"], check=False)
    run(["fdtput", "-t", "s", dst_dtb, "/memory", "device_type", "memory"])
    run(["fdtput", "-t", "x", dst_dtb, "/memory", "reg", "0", "0", "0", "0"])
    # 3. Remove domain-idle-states from cpu_pd0..7 and cluster_pd
    for i in range(8):
        subprocess.run(["fdtput", "-d", dst_dtb, f"/psci/power-domain-cpu{i}", "domain-idle-states"], check=False)
    subprocess.run(["fdtput", "-d", dst_dtb, "/psci/power-domain-cpu-cluster0", "domain-idle-states"], check=False)

    # Verify via dtc decompile
    dts_txt = subprocess.check_output(["dtc", "-I", "dtb", "-O", "dts", dst_dtb], stderr=subprocess.DEVNULL).decode("utf-8", errors="replace")
    assert "qcom,msm-id = <0x164 0x20001 0x164 0x20000 0x164 0x10000>;" in dts_txt, f"msm-id check failed on {dst_dtb}"
    assert "\tmemory {" in dts_txt and 'device_type = "memory";' in dts_txt, f"/memory check failed on {dst_dtb}"
    assert "\tmemory@80000000 {" not in dts_txt, f"/memory@80000000 still present in {dst_dtb}"
    # Ensure no domain-idle-states property remains inside psci
    psci_idx = dts_txt.find("\tpsci {")
    assert psci_idx != -1
    psci_end = dts_txt.find("\n\t};", psci_idx)
    assert "domain-idle-states =" not in dts_txt[psci_idx:psci_end], f"domain-idle-states still in psci of {dst_dtb}"
    assert "__symbols__" in dts_txt, f"__symbols__ missing in {dst_dtb}"
    print(f"[OK] Patched & verified DTB: {dst_dtb} ({os.path.getsize(dst_dtb)} bytes)")


def pack_boot_v3(kernel_bytes, ramdisk_bytes, out_path, os_version=0x1A000181, cmdline=""):
    assert kernel_bytes[0x38:0x3C] == b"ARMd", "Kernel is not an uncompressed ARM64 Image!"
    page_size = 4096
    header_size = 1580
    header_version = 3
    cmd_b = cmdline.encode("utf-8")
    assert len(cmd_b) < 1536
    hdr = bytearray()
    hdr += b"ANDROID!"
    hdr += struct.pack("<IIII", len(kernel_bytes), len(ramdisk_bytes), os_version, header_size)
    hdr += struct.pack("<4I", 0, 0, 0, 0)
    hdr += struct.pack("<I", header_version)
    hdr += cmd_b.ljust(1536, b"\x00")
    assert len(hdr) == header_size

    out = pad(bytes(hdr), page_size) + pad(kernel_bytes, page_size) + pad(ramdisk_bytes, page_size)
    with open(out_path, "wb") as f:
        f.write(out)
    print(f"[OK] Packed boot v3: {out_path} ({len(out)} bytes, kernel={len(kernel_bytes)}, ramdisk={len(ramdisk_bytes)})")


def pack_vendor_boot_v3(vendor_ramdisk_bytes, dtb_bytes, cmdline, out_path):
    assert dtb_bytes[:4] == b"\xd0\x0d\xfe\xed", "Invalid DTB magic!"
    page_size = 4096
    header_version = 3
    kernel_addr = 0x8000
    ramdisk_addr = 0x1000000
    tags_addr = 0x100
    dtb_addr = 0x1F00000
    header_size = 2112

    cmd_b = cmdline.encode("utf-8")
    assert len(cmd_b) < 2048
    hdr = bytearray()
    hdr += b"VNDRBOOT"
    hdr += struct.pack("<IIIII", header_version, page_size, kernel_addr, ramdisk_addr, len(vendor_ramdisk_bytes))
    hdr += cmd_b.ljust(2048, b"\x00")
    hdr += struct.pack("<I", tags_addr)
    hdr += b"\x00" * 16
    hdr += struct.pack("<IIQ", header_size, len(dtb_bytes), dtb_addr)
    assert len(hdr) == header_size

    out = pad(bytes(hdr), page_size) + pad(vendor_ramdisk_bytes, page_size) + pad(dtb_bytes, page_size)
    with open(out_path, "wb") as f:
        f.write(out)
    print(f"[OK] Packed vendor_boot v3: {out_path} ({len(out)} bytes, vramdisk={len(vendor_ramdisk_bytes)}, dtb={len(dtb_bytes)})")


def main():
    art_dir = sys.argv[1]
    # Find Image.gz, full dtb, console dtb
    img_gz = None
    full_dtb = None
    console_dtb = None
    for root, _, files in os.walk(art_dir):
        for fn in files:
            p = os.path.join(root, fn)
            if fn == "Image.gz":
                img_gz = p
            elif fn.endswith("-console.dtb"):
                console_dtb = p
            elif fn.endswith(".dtb") and "console" not in fn:
                full_dtb = p
    assert img_gz and full_dtb and console_dtb, f"Missing artifacts in {art_dir}: img_gz={img_gz}, full={full_dtb}, console={console_dtb}"
    print(f"Found artifacts:\n  Image.gz: {img_gz}\n  full_dtb: {full_dtb}\n  console_dtb: {console_dtb}")

    # Decompress Image.gz -> raw ARM64 Image
    with gzip.open(img_gz, "rb") as f:
        kernel_bytes = f.read()
    print(f"Decompressed Image: {len(kernel_bytes)} bytes, magic={kernel_bytes[0x38:0x3c]}")

    # Patch both DTBs
    patched_console_dtb = os.path.join(WORK, "alioth-v5-console.dtb")
    patched_full_dtb = os.path.join(WORK, "alioth-v5-full.dtb")
    patch_dtb(console_dtb, patched_console_dtb)
    patch_dtb(full_dtb, patched_full_dtb)

    # Load stock ramdisks
    with open(os.path.join(WORK, "stock_ramdisk.img"), "rb") as f:
        stock_ramdisk = f.read()
    with open(os.path.join(WORK, "stock_vendor_ramdisk.img"), "rb") as f:
        stock_vramdisk = f.read()

    # Pack all 3 images into KIT_DIR/images
    img_dir = os.path.join(KIT_DIR, "images")
    os.makedirs(img_dir, exist_ok=True)
    boot_out = os.path.join(img_dir, "boot-alioth-ack618.img")
    vboot_con_out = os.path.join(img_dir, "vendor_boot-alioth-ack618-console.img")
    vboot_full_out = os.path.join(img_dir, "vendor_boot-alioth-ack618-full.img")

    pack_boot_v3(kernel_bytes, stock_ramdisk, boot_out)
    pack_vendor_boot_v3(stock_vramdisk, open(patched_console_dtb, "rb").read(), STOCK_CMDLINE_CONSOLE, vboot_con_out)
    pack_vendor_boot_v3(stock_vramdisk, open(patched_full_dtb, "rb").read(), STOCK_CMDLINE_FULL, vboot_full_out)

    # Copy individual images to OUT_DIR as well for GitHub Release upload
    os.makedirs(OUT_DIR, exist_ok=True)
    for p in (boot_out, vboot_con_out, vboot_full_out):
        shutil.copy2(p, os.path.join(OUT_DIR, os.path.basename(p)))

    # Write SHA256SUMS.txt inside kit
    sums_lines = []
    for rel in [
        "images/boot-alioth-ack618.img",
        "images/vendor_boot-alioth-ack618-console.img",
        "images/vendor_boot-alioth-ack618-full.img",
        "backup/vendor_boot-stock.img",
    ]:
        fp = os.path.join(KIT_DIR, rel)
        sums_lines.append(f"{sha256_file(fp)}  {rel}")
    with open(os.path.join(KIT_DIR, "SHA256SUMS.txt"), "w", encoding="utf-8", newline="\r\n") as f:
        f.write("\n".join(sums_lines) + "\n")

    # Build final zip
    zip_name = "alioth-ack618-v5.0-win-test-kit.zip"
    zip_path = os.path.join(OUT_DIR, zip_name)
    if os.path.exists(zip_path):
        os.remove(zip_path)
    with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as zf:
        for root, _, files in os.walk(KIT_DIR):
            for fn in sorted(files):
                full_p = os.path.join(root, fn)
                arcname = os.path.join("alioth-ack618-v5.0-win-test-kit", os.path.relpath(full_p, KIT_DIR))
                zf.write(full_p, arcname)
    print(f"[OK] Created zip: {zip_path} ({os.path.getsize(zip_path)} bytes, sha256={sha256_file(zip_path)})")


if __name__ == "__main__":
    main()
