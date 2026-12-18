#!/usr/bin/env python3
"""Idempotently patch drivers/power/reset/qcom-pon.c with SM8250 crash-to-bootloader failsafe.

Pre-arms PMIC PON_SOFT_RB_SPARE (and SM8250 OCIMEM restart_reason on bootloader reboot)
so an unexpected kernel panic or watchdog reset drops cleanly into Fastboot instead of
hanging on a black screen, while graceful reboot clears the failsafe via a priority-128
reboot notifier.
"""

import sys
from pathlib import Path


def main() -> int:
    if len(sys.argv) != 2:
        print(f"Usage: {sys.argv[0]} <path/to/qcom-pon.c>", file=sys.stderr)
        return 1

    p = Path(sys.argv[1])
    src = p.read_text(encoding="utf-8")

    if "SM8250_IMEM_RESTART_REASON_PHYS" in src:
        print(f"qcom-pon.c already patched for SM8250 bootloader failsafe: {p}")
        return 0

    if "#include <linux/io.h>" not in src:
        anchor = "#include <linux/errno.h>\n"
        if anchor not in src:
            print("ERROR: #include <linux/errno.h> anchor not found in qcom-pon.c", file=sys.stderr)
            return 1
        src = src.replace(anchor, anchor + "#include <linux/io.h>\n", 1)

    define_anchor = "#define NO_REASON_SHIFT\t\t\t0\n"
    if define_anchor not in src:
        print("ERROR: NO_REASON_SHIFT anchor not found in qcom-pon.c", file=sys.stderr)
        return 1
    src = src.replace(
        define_anchor,
        define_anchor
        + "\n/* SM8250 OCIMEM restart_reason physical address & bootloader cookie */\n"
        + "#define SM8250_IMEM_RESTART_REASON_PHYS\t0x146bf65cULL\n"
        + "#define QCOM_RESTART_REASON_BOOTLOADER\t0x77665500U\n",
        1,
    )

    struct_anchor = "\tlong reason_shift;\n};"
    if struct_anchor not in src:
        print("ERROR: struct qcom_pon reason_shift anchor not found", file=sys.stderr)
        return 1
    src = src.replace(
        struct_anchor,
        "\tstruct notifier_block clear_nb;\n"
        "\tlong reason_shift;\n"
        "\tu32 bootloader_magic;\n"
        "\tvoid __iomem *imem_restart_reason;\n};",
        1,
    )

    write_anchor = "\tret = regmap_update_bits(pon->regmap,"
    if write_anchor not in src:
        print("ERROR: qcom_pon_reboot_mode_write regmap_update_bits anchor not found", file=sys.stderr)
        return 1
    src = src.replace(
        write_anchor,
        "\tif (pon->imem_restart_reason) {\n"
        "\t\tu32 cookie = (pon->bootloader_magic && magic == pon->bootloader_magic)\n"
        "\t\t\t     ? QCOM_RESTART_REASON_BOOTLOADER : 0;\n"
        "\t\twritel(cookie, pon->imem_restart_reason);\n"
        "\t}\n\n" + write_anchor,
        1,
    )

    probe_anchor = "static int qcom_pon_probe(struct platform_device *pdev)"
    if probe_anchor not in src:
        print("ERROR: qcom_pon_probe anchor not found", file=sys.stderr)
        return 1
    clear_fn = (
        "static int qcom_pon_clear_reboot_notify(struct notifier_block *nb,\n"
        "\t\t\t\t\tunsigned long action, void *data)\n"
        "{\n"
        "\tstruct qcom_pon *pon = container_of(nb, struct qcom_pon, clear_nb);\n\n"
        "\t(void)action;\n"
        "\t(void)data;\n"
        "\t/* Clear pre-armed crash failsafe before reboot_mode_notify (priority 0) runs */\n"
        "\tqcom_pon_reboot_mode_write(&pon->reboot_mode, 0);\n"
        "\treturn NOTIFY_DONE;\n"
        "}\n\n"
    )
    src = src.replace(probe_anchor, clear_fn + probe_anchor, 1)

    reg_anchor = "\t\t\tdev_err(&pdev->dev, \"can't register reboot mode\\n\");\n\t\t\treturn error;\n\t\t}"
    if reg_anchor not in src:
        print("ERROR: reboot mode register error anchor not found", file=sys.stderr)
        return 1
    failsafe_block = (
        "\n\t\tif (!of_property_read_u32(pdev->dev.of_node, \"mode-bootloader\",\n"
        "\t\t\t\t\t  &pon->bootloader_magic) &&\n"
        "\t\t    pon->bootloader_magic) {\n"
        "\t\t\tif (of_machine_is_compatible(\"qcom,sm8250\"))\n"
        "\t\t\t\tpon->imem_restart_reason = ioremap(\n"
        "\t\t\t\t\tSM8250_IMEM_RESTART_REASON_PHYS, 4);\n"
        "\t\t\tpon->clear_nb.notifier_call = qcom_pon_clear_reboot_notify;\n"
        "\t\t\tpon->clear_nb.priority = 128;\n"
        "\t\t\tdevm_register_reboot_notifier(&pdev->dev, &pon->clear_nb);\n"
        "\t\t\t/* Pre-arm PMIC PON_SOFT_RB_SPARE as crash failsafe */\n"
        "\t\t\tregmap_update_bits(pon->regmap,\n"
        "\t\t\t\t\t   pon->baseaddr + PON_SOFT_RB_SPARE,\n"
        "\t\t\t\t\t   GENMASK(7, pon->reason_shift),\n"
        "\t\t\t\t\t   pon->bootloader_magic << pon->reason_shift);\n"
        "\t\t}"
    )
    src = src.replace(reg_anchor, reg_anchor + failsafe_block, 1)

    p.write_text(src, encoding="utf-8", newline="\n")
    print(f"Patched {p} with SM8250 crash-to-bootloader failsafe")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
