#!/usr/bin/env python3
"""Patch SM8250 display clock handoff for Redmi K40 (alioth).

Adapted from kafuzhi/kernel-6.18 (lmi/psyche SM8250 ACK 6.18 bring-up):
1. drivers/clk/qcom/dispcc-sm8250.c:
   Keep disp_cc_mdss_ahb_clk_src and disp_cc_mdss_mdp_clk_src on
   clk_rcg2_shared_no_init_park_ops for xiaomi,alioth so clock registration
   does not park active ABL cont_splash clocks to 19.2 MHz BI_TCXO.
2. drivers/clk/clk.c:
   When orphan disp_cc_mdss_pclk0_clk_src attaches to dsi0_phy_pll_out_dsiclk
   before DSI PHY configuration (!prepare_count && !parent), reparent topology
   only without triggering hardware parent switch.
"""
import sys
from pathlib import Path

src_root = Path(sys.argv[1])


def patch_dispcc(path: Path) -> None:
    s = path.read_text(encoding="utf-8")
    if 'of_machine_is_compatible("xiaomi,alioth")' in s:
        print("dispcc-sm8250.c already patched for alioth no-init-park")
        return
    if "clk_rcg2_shared_no_init_park_ops" not in s:
        print("WARNING: clk_rcg2_shared_no_init_park_ops not present in dispcc-sm8250.c; skipping")
        return
    anchor = "return qcom_cc_really_probe(&pdev->dev, &disp_cc_sm8250_desc, regmap);"
    if anchor not in s:
        anchor = "return qcom_cc_really_probe(pdev, &disp_cc_sm8250_desc, regmap);"
    if anchor not in s:
        print("WARNING: disp_cc_sm8250_probe anchor not found; skipping no-init-park patch")
        return
    inject = (
        'if (of_machine_is_compatible("xiaomi,alioth")) {\n'
        '\t\tdisp_cc_mdss_ahb_clk_src_init.ops = &clk_rcg2_shared_no_init_park_ops;\n'
        '\t\tdisp_cc_mdss_mdp_clk_src_init.ops = &clk_rcg2_shared_no_init_park_ops;\n'
        '\t}\n\n\t'
    )
    if "#include <linux/of.h>" not in s:
        s = s.replace("#include <linux/clk-provider.h>", "#include <linux/clk-provider.h>\n#include <linux/of.h>", 1)
    s = s.replace(anchor, inject + anchor, 1)
    path.write_text(s, encoding="utf-8")
    print("Patched dispcc-sm8250.c: alioth ahb/mdp no-init-park enabled")


def patch_clk_orphan(path: Path) -> None:
    s = path.read_text(encoding="utf-8")
    if "alioth: disp_cc_mdss_pclk0_clk_src orphan handoff" in s:
        print("drivers/clk/clk.c already patched for alioth orphan pclk0 handoff")
        return
    old = (
        "\t\tif (parent) {\n"
        "\t\t\t/* update the clk tree topology */\n"
        "\t\t\t__clk_set_parent_before(orphan, parent);\n"
        "\t\t\t__clk_set_parent_after(orphan, parent, NULL);"
    )
    new = (
        "\t\tif (parent) {\n"
        "\t\t\t/* alioth: disp_cc_mdss_pclk0_clk_src orphan handoff */\n"
        "\t\t\tif (!orphan->prepare_count && !orphan->parent &&\n"
        "\t\t\t    (orphan->flags & CLK_OPS_PARENT_ENABLE) &&\n"
        "\t\t\t    !strcmp(orphan->name, \"disp_cc_mdss_pclk0_clk_src\") &&\n"
        "\t\t\t    !strcmp(parent->name, \"dsi0_phy_pll_out_dsiclk\")) {\n"
        "\t\t\t\tunsigned long flags = clk_enable_lock();\n\n"
        "\t\t\t\tclk_reparent(orphan, parent);\n"
        "\t\t\t\tclk_enable_unlock(flags);\n"
        "\t\t\t\tpr_info_once(\"alioth-ack618: pclk0 orphan attached safely\\n\");\n"
        "\t\t\t} else {\n"
        "\t\t\t\t__clk_set_parent_before(orphan, parent);\n"
        "\t\t\t\t__clk_set_parent_after(orphan, parent, NULL);\n"
        "\t\t\t}"
    )
    if old not in s:
        print("WARNING: drivers/clk/clk.c orphan parent anchor not found; skipping")
        return
    s = s.replace(old, new, 1)
    path.write_text(s, encoding="utf-8")
    print("Patched drivers/clk/clk.c: alioth orphan pclk0 handoff protection enabled")


patch_dispcc(src_root / "drivers/clk/qcom/dispcc-sm8250.c")
patch_clk_orphan(src_root / "drivers/clk/clk.c")
