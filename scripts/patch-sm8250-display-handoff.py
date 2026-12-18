#!/usr/bin/env python3
"""Patch SM8250 display clock handoff for Redmi K40 (alioth).

1. drivers/clk/qcom/dispcc-sm8250.c:
   Switch disp_cc_mdss_ahb_clk_src and disp_cc_mdss_mdp_clk_src from
   clk_rcg2_shared_ops to clk_rcg2_shared_no_init_park_ops directly in their
   clk_init_data structs so clock registration does not park active ABL
   cont_splash clocks to 19.2 MHz BI_TCXO (prevents CMD_MDP_FIFO_UNDERFLOW
   and frozen splash screen on clean AOSP ACK 6.18 trees).
2. drivers/clk/clk.c:
   When orphan disp_cc_mdss_pclk0_clk_src attaches to dsi0_phy_pll_out_dsiclk
   before DSI PHY configuration (!prepare_count && !parent), reparent topology
   only without triggering hardware parent switch.
"""
import re
import sys
from pathlib import Path

src_root = Path(sys.argv[1])


def patch_dispcc(path: Path) -> None:
    s = path.read_text(encoding="utf-8")
    target_clks = (
        "disp_cc_mdss_ahb_clk_src",
        "disp_cc_mdss_mdp_clk_src",
    )
    changed = False
    for clk in target_clks:
        already_re = re.compile(
            rf'\.name\s*=\s*"{clk}",\s*(?:[^\n]*\n){{1,6}}?\s*\.ops\s*=\s*&clk_rcg2_shared_no_init_park_ops,'
        )
        if already_re.search(s):
            print(f"dispcc-sm8250.c: {clk} already uses clk_rcg2_shared_no_init_park_ops")
            continue
        pat = re.compile(
            rf'(\.name\s*=\s*"{clk}",\s*(?:[^\n]*\n){{1,6}}?\s*\.ops\s*=\s*)&clk_rcg2_shared_ops,'
        )
        new_s, count = pat.subn(r"\1&clk_rcg2_shared_no_init_park_ops,", s, count=1)
        if count != 1:
            sys.exit(
                f"ERROR: Could not locate .ops = &clk_rcg2_shared_ops for {clk} in {path}"
            )
        s = new_s
        changed = True
        print(f"Patched dispcc-sm8250.c: {clk} -> clk_rcg2_shared_no_init_park_ops")
    if changed:
        path.write_text(s, encoding="utf-8")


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
        sys.exit(f"ERROR: drivers/clk/clk.c orphan parent anchor not found in {path}")
    s = s.replace(old, new, 1)
    path.write_text(s, encoding="utf-8")
    print("Patched drivers/clk/clk.c: alioth orphan pclk0 handoff protection enabled")


patch_dispcc(src_root / "drivers/clk/qcom/dispcc-sm8250.c")
patch_clk_orphan(src_root / "drivers/clk/clk.c")
