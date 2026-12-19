#!/usr/bin/env python3
"""Patch arch/arm64/kernel/setup.c to load embedded alioth DTB (psyche method).

Supports both psyche-based ACK 6.18 trees (replaces psyche-probe-fdt.h hook) and
vanilla AOSP ACK 6.18 trees, while keeping orig_dt_phys for the trailing
fixmap_remap_fdt(..., PAGE_KERNEL_RO) call so FIX_FDT never changes PFN.
"""
import sys
from pathlib import Path

setup_c = Path(sys.argv[1])
src = setup_c.read_text(encoding="utf-8")

if "orig_dt_phys" in src and "alioth-probe-fdt.h" in src:
    print("setup.c already patched with safe orig_dt_phys embedded DTB hook")
    sys.exit(0)

if '#include "psyche-probe-fdt.h"' in src:
    src = src.replace('#include "psyche-probe-fdt.h"', '#include "alioth-probe-fdt.h"', 1)
    src = src.replace("psyche_prepare_probe_fdt", "alioth_prepare_probe_fdt")
    src = src.replace("psyche_probe_tree", "alioth_probe_tree")
    src = src.replace(
        'pr_info("Color17: using embedded psyche probe device tree\\n");',
        'pr_info("alioth-ack618: using embedded alioth device tree\\n");',
    )
    old_decl = "\tvoid *dt_virt = fixmap_remap_fdt(dt_phys, &size, PAGE_KERNEL);"
    assert old_decl in src, f"Could not find dt_virt anchor in {setup_c}"
    src = src.replace(old_decl, "\tphys_addr_t orig_dt_phys = dt_phys;\n" + old_decl, 1)
else:
    inc_anchor = "#include <asm/mmu_context.h>"
    assert inc_anchor in src, f"Could not find {inc_anchor} in {setup_c}"
    if '#include "alioth-probe-fdt.h"' not in src:
        src = src.replace(
            inc_anchor,
            '#include "alioth-probe-fdt.h"\n' + inc_anchor,
            1,
        )

    fn_anchor = """\tvoid *dt_virt = fixmap_remap_fdt(dt_phys, &size, PAGE_KERNEL);
\tconst char *name;

\tif (dt_virt)
\t\tmemblock_reserve(dt_phys, size);"""

    fn_replacement = """\tphys_addr_t orig_dt_phys = dt_phys;
\tvoid *dt_virt = fixmap_remap_fdt(dt_phys, &size, PAGE_KERNEL);
\tconst char *name;
\tphys_addr_t probe_phys;

\tif (dt_virt)
\t\tmemblock_reserve(dt_phys, size);

\tprobe_phys = alioth_prepare_probe_fdt(dt_virt);
\tif (probe_phys) {
\t\tdt_phys = probe_phys;
\t\tdt_virt = alioth_probe_tree;
\t\tsize = fdt_totalsize(dt_virt);
\t\tmemblock_reserve(dt_phys, PAGE_ALIGN(size));
\t\tpr_info("alioth-ack618: using embedded alioth device tree\\n");
\t}"""

    assert fn_anchor in src, f"Could not find setup_machine_fdt anchor in {setup_c}"
    src = src.replace(fn_anchor, fn_replacement, 1)

ro_anchor = "\tfixmap_remap_fdt(dt_phys, &size, PAGE_KERNEL_RO);"
ro_replacement = "\tfixmap_remap_fdt(orig_dt_phys, &size, PAGE_KERNEL_RO);"
if ro_anchor in src:
    src = src.replace(ro_anchor, ro_replacement, 1)

setup_c.write_text(src, encoding="utf-8")
print(f"Patched {setup_c} with safe orig_dt_phys alioth embedded DTB hook successfully")
