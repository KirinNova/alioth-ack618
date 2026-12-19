#!/usr/bin/env python3
"""Ensure 7nm DSI PHY digital top (DIGTOP_PWRDN_B) is powered up when starting PLL.

When disp_cc_mdss_byte0_clk_src / disp_cc_mdss_pclk0_clk_src have
CLK_OPS_PARENT_ENABLE, clk_set_rate() can temporarily enable and then disable
the 7nm DSI PLL inside dsi_link_clk_set_rate_6g() AFTER dsi_7nm_phy_enable()
has already configured the PHY digital top (CMN_CTRL_0 = 0x7f, lane swap,
resync FIFO).

Therefore:
- dsi_pll_enable_pll_bias() sets DIGTOP_PWRDN_B | PLL_SHUTDOWNB so PLL can
  always lock even if prepared before dsi_7nm_phy_enable().
- dsi_pll_disable_pll_bias() MUST NOT clear DIGTOP_PWRDN_B (only
  PLL_SHUTDOWNB), otherwise the transient CLK_OPS_PARENT_ENABLE disable wipes
  the active PHY digital top state, leaving DSI_AON_DSICLK_ACTIVE=0 and
  causing every dsi_cmd_dma_tx() transfer to time out with st0=0x0.
  DIGTOP_PWRDN_B is cleanly powered down by dsi_7nm_phy_disable() (CMN_CTRL_0=0).
"""
import sys
from pathlib import Path


def main() -> None:
    p = Path(sys.argv[1])
    src = p.read_text(encoding="utf-8")

    old_enable = "\tdata |= DSI_7nm_PHY_CMN_CTRL_0_PLL_SHUTDOWNB;"
    new_enable = (
        "\tdata |= DSI_7nm_PHY_CMN_CTRL_0_DIGTOP_PWRDN_B |\n"
        "\t\tDSI_7nm_PHY_CMN_CTRL_0_PLL_SHUTDOWNB;"
    )

    if new_enable in src:
        print(f"Already patched: {p}")
        return

    c_en = src.count(old_enable)
    if c_en != 1:
        sys.exit(f"ERROR: unexpected enable anchor count in {p} (enable={c_en})")

    src = src.replace(old_enable, new_enable, 1)
    p.write_text(src, encoding="utf-8")
    print(f"Patched {p}: assert DIGTOP_PWRDN_B on 7nm DSI PLL enable (preserve on disable)")


if __name__ == "__main__":
    main()
