#!/usr/bin/env python3
"""Power up 7nm DSI PHY digital top (DIGTOP_PWRDN_B) before starting PLL.

Upstream fix (Dmitry Baryshkov / Luca Weiss, Sept 2026):
When disp_cc_mdss_byte0_clk_src / disp_cc_mdss_pclk0_clk_src have
CLK_OPS_PARENT_ENABLE, clk_set_rate() in dsi_link_clk_set_rate_6g() prepares
the 7nm DSI PLL before dsi_7nm_phy_enable() sets DIGTOP_PWRDN_B. Without
DIGTOP_PWRDN_B asserted alongside PLL_SHUTDOWNB, the 7nm DSI PLL fails to lock
on SM8250-AC (alioth / pipa), leaving DSI link clocks dead and causing every
dsi_cmd_dma_tx() transfer (0x11 EXIT_SLEEP_MODE, 0x29 DISPLAY_ON) to time out.
"""
import sys
from pathlib import Path


def main() -> None:
    p = Path(sys.argv[1])
    src = p.read_text(encoding="utf-8")

    old_disable = "\tdata &= ~DSI_7nm_PHY_CMN_CTRL_0_PLL_SHUTDOWNB;"
    new_disable = (
        "\tdata &= ~(DSI_7nm_PHY_CMN_CTRL_0_DIGTOP_PWRDN_B |\n"
        "\t\t  DSI_7nm_PHY_CMN_CTRL_0_PLL_SHUTDOWNB);"
    )

    old_enable = "\tdata |= DSI_7nm_PHY_CMN_CTRL_0_PLL_SHUTDOWNB;"
    new_enable = (
        "\tdata |= DSI_7nm_PHY_CMN_CTRL_0_DIGTOP_PWRDN_B |\n"
        "\t\tDSI_7nm_PHY_CMN_CTRL_0_PLL_SHUTDOWNB;"
    )

    if new_disable in src and new_enable in src:
        print(f"Already patched: {p}")
        return

    c_dis = src.count(old_disable)
    c_en = src.count(old_enable)
    if c_dis != 1 or c_en != 1:
        sys.exit(
            f"ERROR: unexpected anchor counts in {p} "
            f"(disable={c_dis}, enable={c_en})"
        )

    src = src.replace(old_disable, new_disable, 1)
    src = src.replace(old_enable, new_enable, 1)
    p.write_text(src, encoding="utf-8")
    print(f"Patched {p}: power up DIGTOP_PWRDN_B with 7nm DSI PLL")


if __name__ == "__main__":
    main()
