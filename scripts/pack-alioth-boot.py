#!/usr/bin/env python3
"""Assemble a fastboot-bootable Android boot v3 image for alioth ACK 6.18.

The packed boot image contains:
  * a raw ARM64 Image (embedded alioth DTB loader included),
  * the original boot ramdisk plus an appended gzip CPIO archive carrying
    overlay.d/init.ack618.rc and overlay.d/sbin/ack618-setup.sh.

The optional vendor_boot output replaces the vendor ramdisk DTB while keeping
the stock vendor ramdisk and cmdline.  DTB hardening itself is done by CI.
"""
import argparse
import gzip
import os
import stat
import struct
import sys
from pathlib import Path

PAGE = 4096


def align(n, a=PAGE):
    return (n + a - 1) // a * a


def gzip_magic(data):
    return data[:2] == b"\x1f\x8b"


def read_boot_v3(path):
    raw = Path(path).read_bytes()
    if raw[:8] != b"ANDROID!":
        raise SystemExit(f"{path}: not an Android boot image")
    header_version = struct.unpack_from("<I", raw, 40)[0]
    if header_version != 3:
        raise SystemExit(
            f"{path}: boot header v{header_version} is not supported; "
            "this device uses boot v3 (use scripts/pack-boot.py for legacy v2)")
    kernel_size, ramdisk_size = struct.unpack_from("<II", raw, 8)
    os_version, header_size = struct.unpack_from("<II", raw, 16)
    kernel_off = align(header_size)
    ramdisk_off = kernel_off + align(kernel_size)
    kernel = raw[kernel_off:kernel_off + kernel_size]
    ramdisk = raw[ramdisk_off:ramdisk_off + ramdisk_size]
    return {
        "header": raw[:PAGE],
        "kernel": kernel,
        "ramdisk": ramdisk,
        "os_version": os_version,
        "header_size": header_size,
        "kernel_size": kernel_size,
    }


def cpio_entry(name, data, mode, ino):
    name_b = name.encode() + b"\0"
    fields = (ino, mode, 0, 0, 1, 0, len(data), 0, 0, 0, 0, len(name_b), 0)
    hdr = b"070701" + b"".join(f"{v:08x}".encode() for v in fields)
    out = hdr + name_b
    out += b"\0" * (-len(out) % 4)
    out += data
    out += b"\0" * (-len(out) % 4)
    return out


def make_overlay_cpio(overlay_dir):
    root = Path(overlay_dir)
    if not root.is_dir():
        raise SystemExit(f"overlay directory not found: {overlay_dir}")
    entries = []
    seen_dirs = set()

    def add_dir(path):
        if path in seen_dirs:
            return
        seen_dirs.add(path)
        entries.append((path, b"", 0o040755))

    all_files = []
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames.sort()
        for name in sorted(filenames):
            src = Path(dirpath) / name
            rel = src.relative_to(root).as_posix()
            arc = "overlay.d/" + rel
            parent = os.path.dirname(arc)
            while parent and parent != "overlay.d" and parent not in seen_dirs:
                add_dir(parent)
                parent = os.path.dirname(parent)
            add_dir("overlay.d")
            if '/' in rel:
                add_dir("overlay.d/" + os.path.dirname(rel))
            all_files.append((arc, src))

    # Put parents before children and directories before files.
    dirs = sorted(entries, key=lambda e: (e[0].count("/"), len(e[0])))
    ordered = list(dirs)
    for arc, src in all_files:
        mode = stat.S_IFREG | (src.stat().st_mode & 0o7777)
        ordered.append((arc, src.read_bytes(), mode))

    buf = bytearray()
    for ino, (name, data, mode) in enumerate(ordered, 1):
        buf.extend(cpio_entry(name, data, mode, ino))
    buf.extend(cpio_entry("TRAILER!!!", b"", 0, 0))
    return bytes(buf)


def append_overlay(ramdisk, overlay_dir):
    """Append overlay.d/ as a new CPIO archive (gzip member) without recompressing the stock ramdisk."""
    cpio = make_overlay_cpio(overlay_dir)
    if ramdisk[:6] == b"070701":
        return ramdisk + cpio
    if not gzip_magic(ramdisk):
        raise SystemExit(
            "boot ramdisk is neither gzip nor uncompressed CPIO; cannot safely append overlay.d")
    return ramdisk + gzip.compress(cpio, mtime=0, compresslevel=9)


def write_boot_v3(base, kernel, ramdisk, out_path):
    header = bytearray(base["header"])
    struct.pack_into("<I", header, 8, len(kernel))
    struct.pack_into("<I", header, 12, len(ramdisk))
    out = bytes(header[:PAGE])
    out += kernel + b"\0" * (align(len(kernel)) - len(kernel))
    out += ramdisk + b"\0" * (align(len(ramdisk)) - len(ramdisk))
    Path(out_path).parent.mkdir(parents=True, exist_ok=True)
    Path(out_path).write_bytes(out)
    print(f"[OK] boot v3: {out_path} total={len(out)} kernel={len(kernel)} ramdisk={len(ramdisk)}")


def read_vendor_boot_v3(path):
    raw = Path(path).read_bytes()
    if raw[:8] != b"VNDRBOOT":
        raise SystemExit(f"{path}: not a vendor_boot image")
    version, page_size = struct.unpack_from("<II", raw, 8)
    if version != 3:
        raise SystemExit(f"{path}: vendor_boot v{version} not supported (need v3)")
    rsz = struct.unpack_from("<I", raw, 24)[0]
    header_size, dtb_size = struct.unpack_from("<II", raw, 2096)
    dtb_off = align(header_size + 0, page_size)  # header is page padded
    vramdisk_off = align(header_size, page_size)
    vramdisk = raw[vramdisk_off:vramdisk_off + rsz]
    dtb_off = vramdisk_off + align(rsz, page_size)
    dtb = raw[dtb_off:dtb_off + dtb_size]
    return {
        "header": raw[:page_size],
        "page_size": page_size,
        "vramdisk": vramdisk,
        "dtb": dtb,
        "dtb_addr": struct.unpack_from("<Q", raw, 2104)[0],
    }


def write_vendor_boot_v3(base, dtb, cmdline, out_path):
    page = base["page_size"]
    header = bytearray(base["header"])
    if cmdline is not None:
        cmd = cmdline.encode()
        if len(cmd) >= 2048:
            raise SystemExit("vendor_boot cmdline too long")
        header[28:28 + 2048] = cmd + b"\0" * (2048 - len(cmd))
    struct.pack_into("<I", header, 2100, len(dtb))
    struct.pack_into("<Q", header, 2104, base["dtb_addr"])
    out = bytes(header[:page])
    out += base["vramdisk"] + b"\0" * (align(len(base["vramdisk"]), page) - len(base["vramdisk"]))
    out += dtb + b"\0" * (align(len(dtb), page) - len(dtb))
    Path(out_path).parent.mkdir(parents=True, exist_ok=True)
    Path(out_path).write_bytes(out)
    print(f"[OK] vendor_boot v3: {out_path} total={len(out)} dtb={len(dtb)}")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--base-boot", required=True, help="stock boot.img (boot header v3)")
    ap.add_argument("--base-vendor-boot", help="stock vendor_boot.img (vendor_boot v3)")
    ap.add_argument("--kernel", required=True, help="Image or Image.gz from the build")
    ap.add_argument("--dtb", help="hardened alioth DTB (required when --base-vendor-boot is used)")
    ap.add_argument("--overlay-dir", default=None, help="optional overlay.d directory (disabled by default for BakaSU)")
    ap.add_argument("--no-overlay", action="store_true", help="keep the base boot ramdisk unchanged")
    ap.add_argument("--cmdline", help="override vendor_boot cmdline")
    ap.add_argument("--out-boot", "-o", default="boot-alioth-ack618.img")
    ap.add_argument("--out-vendor-boot", default="vendor_boot-alioth-ack618.img")
    args = ap.parse_args()

    base = read_boot_v3(args.base_boot)
    kernel = Path(args.kernel).read_bytes()
    if gzip_magic(kernel):
        kernel = gzip.decompress(kernel)
    if kernel[0x38:0x3c] != b"ARMd":
        raise SystemExit("--kernel is not an uncompressed ARM64 Image")

    ramdisk = base["ramdisk"]
    if args.overlay_dir and not args.no_overlay:
        ramdisk = append_overlay(ramdisk, args.overlay_dir)
    write_boot_v3(base, kernel, ramdisk, args.out_boot)

    if args.base_vendor_boot:
        if not args.dtb:
            raise SystemExit("--dtb is required with --base-vendor-boot")
        dtb = Path(args.dtb).read_bytes()
        if dtb[:4] != b"\xd0\x0d\xfe\xed":
            raise SystemExit("--dtb is not a flattened device tree")
        vb = read_vendor_boot_v3(args.base_vendor_boot)
        write_vendor_boot_v3(vb, dtb, args.cmdline, args.out_vendor_boot)
    elif args.dtb:
        print("NOTE: boot v3 has no DTB section; --dtb ignored (kernel uses embedded DTB)",
              file=sys.stderr)


if __name__ == "__main__":
    main()
