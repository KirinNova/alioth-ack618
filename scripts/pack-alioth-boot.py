#!/usr/bin/env python3
"""Assemble a fastboot-bootable Android boot v3 image for Redmi K40 (alioth) ACK 6.18.

Supports two modes (100% Magisk-free, strictly SELinux Enforcing):
  1. Kernel-only mode (default):
       Replaces only the ARM64 Image (with embedded hardened alioth DTB +
       CONFIG_EXTRA_FIRMWARE) while keeping the stock boot v3 ramdisk untouched.
  2. Zero-module standalone boot.img mode (--standalone-payload <dir> [--kgsl-ko <ko>]):
       Repacks the stock boot v3 ramdisk by renaming stock /init -> /init.stock,
       installing the static ARM64 ramdisk/alioth-init-wrap as /init, placing
       /msm_kgsl.ko at ramdisk root for PID 1 finit_module loading, and embedding
       /alioth_payload/* (sepolicy.rule, post-fs-data.sh, service.sh) directly
       inside boot.img so no separate BakaSU module zip is needed.

The optional --base-vendor-boot output updates the vendor_boot DTB while keeping
the stock vendor ramdisk and cmdline.

Standalone mode requires the stock boot ramdisk to contain /init and refuses to
produce an image whose payload could never execute.  When a cross compiler is
available the static init wrapper is always rebuilt from its .c source instead
of trusting a possibly stale committed binary.
"""
import argparse
import gzip
import os
import shutil
import stat
import struct
import subprocess
import sys
from pathlib import Path

PAGE = 4096
MAX_BOOT_V3_BYTES = 128 * 1024 * 1024  # Redmi K40 (alioth) 128 MiB boot partition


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
            "this device uses Android boot image header v3")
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


def cpio_entry(name, data, mode, ino, uid=0, gid=0, nlink=1, mtime=0,
               devmajor=0, devminor=0, rdevmajor=0, rdevminor=0):
    name_b = name.encode("utf-8") + b"\0"
    fields = (ino, mode, uid, gid, nlink, mtime, len(data),
              devmajor, devminor, rdevmajor, rdevminor, len(name_b), 0)
    hdr = b"070701" + b"".join(f"{v:08x}".encode("ascii") for v in fields)
    out = hdr + name_b
    out += b"\0" * (-len(out) % 4)
    out += data
    out += b"\0" * (-len(out) % 4)
    return out


def parse_newc_cpio(raw):
    """Parse one or more concatenated SVR4 newc CPIO archives into entry dicts."""
    entries = []
    pos = 0
    n = len(raw)
    while pos + 110 <= n:
        while pos < n and raw[pos] == 0:
            pos += 1
        if pos + 110 > n:
            break
        magic = raw[pos:pos + 6]
        if magic not in (b"070701", b"070702"):
            raise SystemExit(f"Unsupported CPIO magic at offset {pos}: {magic!r}")
        vals = [int(raw[pos + 6 + i * 8:pos + 14 + i * 8], 16) for i in range(13)]
        (ino, mode, uid, gid, nlink, mtime, filesize,
         devmaj, devmin, rdevmaj, rdevmin, namesize, _check) = vals
        name_start = pos + 110
        name_end = name_start + namesize
        name = raw[name_start:name_end].rstrip(b"\0").decode("utf-8", errors="surrogateescape")
        data_start = (name_end + 3) & ~3
        data_end = data_start + filesize
        data = raw[data_start:data_end]
        pos = (data_end + 3) & ~3
        if name == "TRAILER!!!":
            continue
        entries.append({
            "name": name, "data": data, "mode": mode, "uid": uid, "gid": gid,
            "nlink": nlink, "mtime": mtime, "devmaj": devmaj, "devmin": devmin,
            "rdevmaj": rdevmaj, "rdevmin": rdevmin,
        })
    return entries


def inject_standalone_payload(ramdisk, payload_dir, init_wrap_path, kgsl_ko_path=None, mhi_ko_path=None):
    """Rename stock /init -> /init.stock, install static alioth-init-wrap as /init,
    optionally embed /msm_kgsl.ko at ramdisk root, and pack payload_dir into /alioth_payload/."""
    payload_root = Path(payload_dir)
    if not payload_root.is_dir():
        raise SystemExit(f"Standalone payload directory not found: {payload_dir}")
    init_wrap = Path(init_wrap_path)
    init_wrap_src = init_wrap.with_suffix(".c")
    cc = shutil.which("aarch64-linux-gnu-gcc")
    if init_wrap_src.is_file() and cc:
        # A Git checkout can give both files the same mtime, so do not rely
        # on the timestamp: rebuild whenever the compiler is available.
        print(f"[INFO] Rebuilding {init_wrap} from {init_wrap_src} via {cc}")
        subprocess.run(
            [cc, "-O2", "-Wall", "-Wextra", "-Werror", "-static", "-s",
             "-o", str(init_wrap), str(init_wrap_src)],
            check=True,
        )
    elif init_wrap_src.is_file():
        print("WARN: aarch64-linux-gnu-gcc is not installed; using the committed "
              "init-wrap binary (rebuild it before release if the .c changed)",
              file=sys.stderr)
    if not init_wrap.is_file():
        raise SystemExit(f"Static ARM64 init wrapper not found: {init_wrap}")
    wrap_bytes = init_wrap.read_bytes()
    if wrap_bytes[:4] != b"\x7fELF":
        raise SystemExit(f"{init_wrap}: not a valid ELF binary")

    kgsl_bytes = None
    if kgsl_ko_path:
        kp = Path(kgsl_ko_path)
        if not kp.is_file():
            raise SystemExit(f"ext-kgsl module not found: {kgsl_ko_path}")
        kgsl_bytes = kp.read_bytes()
        if kgsl_bytes[:4] != b"\x7fELF":
            raise SystemExit(f"{kgsl_ko_path}: not a valid ELF kernel module")

    mhi_bytes = None
    if mhi_ko_path:
        mp = Path(mhi_ko_path)
        if not mp.is_file():
            raise SystemExit(f"mhi_pci_generic module not found: {mhi_ko_path}")
        mhi_bytes = mp.read_bytes()
        if mhi_bytes[:4] != b"\x7fELF":
            raise SystemExit(f"{mhi_ko_path}: not a valid ELF kernel module")

    was_gzip = gzip_magic(ramdisk)
    raw_cpio = gzip.decompress(ramdisk) if was_gzip else ramdisk
    entries = parse_newc_cpio(raw_cpio)

    has_stock_init = any(e["name"] in ("init.stock", "./init.stock") for e in entries)
    renamed = False
    cleaned = []
    for e in entries:
        nm = e["name"].lstrip("./")
        if nm == "alioth_payload" or nm.startswith("alioth_payload/") or nm == "msm_kgsl.ko":
            continue
        if nm == "init" and not has_stock_init:
            e["name"] = "init.stock"
            renamed = True
        elif nm == "init" and has_stock_init:
            continue
        cleaned.append(e)

    if not renamed and not has_stock_init:
        raise SystemExit(
            "ERROR: stock boot v3 ramdisk has no /init (vendor_boot carries it?); "
            "the standalone payload cannot run without wrapping /init")
    cleaned.append({
        "name": "init", "data": wrap_bytes, "mode": stat.S_IFREG | 0o755,
        "uid": 0, "gid": 0, "nlink": 1, "mtime": 0,
        "devmaj": 0, "devmin": 0, "rdevmaj": 0, "rdevmin": 0,
    })

    if kgsl_bytes is not None:
        cleaned.append({
            "name": "msm_kgsl.ko", "data": kgsl_bytes, "mode": stat.S_IFREG | 0o644,
            "uid": 0, "gid": 0, "nlink": 1, "mtime": 0,
            "devmaj": 0, "devmin": 0, "rdevmaj": 0, "rdevmin": 0,
        })

    seen_dirs = set()

    def ensure_dir(rel_dir):
        if rel_dir in seen_dirs:
            return
        parent = os.path.dirname(rel_dir)
        if parent:
            ensure_dir(parent)
        seen_dirs.add(rel_dir)
        cleaned.append({
            "name": rel_dir, "data": b"", "mode": stat.S_IFDIR | 0o755,
            "uid": 0, "gid": 0, "nlink": 2, "mtime": 0,
            "devmaj": 0, "devmin": 0, "rdevmaj": 0, "rdevmin": 0,
        })

    ensure_dir("alioth_payload")
    added_files = 0
    for dirpath, dirnames, filenames in os.walk(payload_root):
        dirnames[:] = sorted(d for d in dirnames if d != "firmware")
        for fname in sorted(filenames):
            src = Path(dirpath) / fname
            rel = src.relative_to(payload_root).as_posix()
            arc = "alioth_payload/" + rel
            ensure_dir(os.path.dirname(arc))
            mode = stat.S_IFREG | (src.stat().st_mode & 0o777)
            if fname.endswith(".sh"):
                mode = stat.S_IFREG | 0o755
            if mhi_bytes is not None and rel == "mhi_pci_generic.ko":
                continue
            cleaned.append({
                "name": arc, "data": src.read_bytes(), "mode": mode,
                "uid": 0, "gid": 0, "nlink": 1, "mtime": 0,
                "devmaj": 0, "devmin": 0, "rdevmaj": 0, "rdevmin": 0,
            })
            added_files += 1

    if mhi_bytes is not None:
        cleaned.append({
            "name": "alioth_payload/mhi_pci_generic.ko", "data": mhi_bytes,
            "mode": stat.S_IFREG | 0o644,
            "uid": 0, "gid": 0, "nlink": 1, "mtime": 0,
            "devmaj": 0, "devmin": 0, "rdevmaj": 0, "rdevmin": 0,
        })
        added_files += 1

    buf = bytearray()
    for ino, e in enumerate(cleaned, 1):
        buf.extend(cpio_entry(
            e["name"], e["data"], e["mode"], ino,
            e["uid"], e["gid"], e["nlink"], e["mtime"],
            e["devmaj"], e["devmin"], e["rdevmaj"], e["rdevmin"],
        ))
    buf.extend(cpio_entry("TRAILER!!!", b"", 0, 0))
    print(f"[OK] ramdisk standalone payload: {added_files} files injected "
          f"(init_wrapped={renamed or has_stock_init}, kgsl_ko={kgsl_bytes is not None})")
    return gzip.compress(bytes(buf), mtime=0, compresslevel=6) if was_gzip else bytes(buf)


DEFAULT_BOOT_CMDLINE = (
    "panic=0 "
    "androidboot.selinux=enforcing "
    "psyche.ashmem=2 "
    "msm.skip_gpu=1 "
    "msm.psyche_dsi_stock_rate=1 "
    "initcall_blacklist=amba_stub_drv_init,regulator_init_complete,of_platform_sync_state_init "
    "usbcore.autosuspend=-1 "
    "kernelsu.allow_shell=1"
)


def write_boot_v3(base, kernel, ramdisk, out_path, boot_cmdline=None):
    header = bytearray(base["header"])
    if boot_cmdline is not None:
        cb = boot_cmdline.encode("ascii")
        if len(cb) >= 1536:
            raise SystemExit("boot v3 cmdline too long")
        header[44:44 + 1536] = cb + b"\0" * (1536 - len(cb))
    struct.pack_into("<I", header, 8, len(kernel))
    struct.pack_into("<I", header, 12, len(ramdisk))
    out = bytes(header[:PAGE])
    out += kernel + b"\0" * (align(len(kernel)) - len(kernel))
    out += ramdisk + b"\0" * (align(len(ramdisk)) - len(ramdisk))
    if len(out) > MAX_BOOT_V3_BYTES:
        raise SystemExit(
            f"ERROR: packed boot.img ({len(out)} bytes) exceeds K40 128 MiB boot partition!"
        )
    Path(out_path).parent.mkdir(parents=True, exist_ok=True)
    Path(out_path).write_bytes(out)
    print(f"[OK] boot v3: {out_path} total={len(out)} ({len(out)/1048576:.1f} MiB) "
          f"kernel={len(kernel)} ramdisk={len(ramdisk)}")


def read_vendor_boot_v3(path):
    raw = Path(path).read_bytes()
    if raw[:8] != b"VNDRBOOT":
        raise SystemExit(f"{path}: not a vendor_boot image")
    version, page_size = struct.unpack_from("<II", raw, 8)
    if version != 3:
        raise SystemExit(f"{path}: vendor_boot v{version} not supported (need v3)")
    rsz = struct.unpack_from("<I", raw, 24)[0]
    header_size, dtb_size = struct.unpack_from("<II", raw, 2096)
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
    repo_root = Path(__file__).resolve().parent.parent
    ap = argparse.ArgumentParser()
    ap.add_argument("--base-boot", required=True, help="stock boot.img (boot header v3)")
    ap.add_argument("--base-vendor-boot", help="stock vendor_boot.img (vendor_boot v3)")
    ap.add_argument("--kernel", required=True, help="Image or Image.gz from the build")
    ap.add_argument("--dtb", help="hardened alioth DTB (required when --base-vendor-boot is used)")
    ap.add_argument("--standalone-payload", default=None,
                    help="directory (e.g. ramdisk/runtime) to embed directly into boot.img ramdisk (zero-module mode)")
    ap.add_argument("--kgsl-ko", default=None,
                    help="path to msm_kgsl.ko to embed at ramdisk root /msm_kgsl.ko for PID 1 loading")
    ap.add_argument("--mhi-ko", default=None,
                    help="path to mhi_pci_generic.ko to embed into /alioth_payload/ for post-fs-data SDX55M loading")
    ap.add_argument("--init-wrap", default=str(repo_root / "ramdisk/alioth-init-wrap"),
                    help="static ARM64 alioth-init-wrap binary for --standalone-payload")
    ap.add_argument("--boot-cmdline", default=DEFAULT_BOOT_CMDLINE,
                    help="override boot v3 header cmdline (default sets msm.skip_gpu=1 + BakaSU shell)")
    ap.add_argument("--cmdline", help="override vendor_boot cmdline")
    ap.add_argument("--out-boot", "-o", default="boot-alioth-ack618.img")
    ap.add_argument("--out-vendor-boot", default="vendor_boot-alioth-ack618.img")
    args = ap.parse_args()

    if args.kgsl_ko and not args.standalone_payload:
        raise SystemExit("--kgsl-ko is only embedded with --standalone-payload")
    if args.mhi_ko and not args.standalone_payload:
        raise SystemExit("--mhi-ko is only embedded with --standalone-payload")

    if args.standalone_payload and not args.mhi_ko:
        for base_path in (args.kgsl_ko, args.kernel):
            if not base_path:
                continue
            cand = Path(base_path).resolve().parent / "mhi_pci_generic.ko"
            if cand.is_file():
                args.mhi_ko = str(cand)
                print(f"[INFO] Auto-detected mhi_pci_generic.ko alongside {base_path}: {cand}")
                break
        if not args.mhi_ko:
            print("WARN: --mhi-ko not provided and mhi_pci_generic.ko not found next to --kernel/--kgsl-ko; "
                  "SDX55M 5G modem will not probe without it", file=sys.stderr)

    base = read_boot_v3(args.base_boot)
    kernel = Path(args.kernel).read_bytes()
    if gzip_magic(kernel):
        kernel = gzip.decompress(kernel)
    if kernel[0x38:0x3c] != b"ARMd":
        raise SystemExit("--kernel is not an uncompressed ARM64 Image")

    ramdisk = base["ramdisk"]
    if args.standalone_payload:
        ramdisk = inject_standalone_payload(
            ramdisk, args.standalone_payload, args.init_wrap, args.kgsl_ko, args.mhi_ko
        )
    write_boot_v3(base, kernel, ramdisk, args.out_boot, args.boot_cmdline)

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
