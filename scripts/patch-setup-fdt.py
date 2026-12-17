#!/usr/bin/env python3
"""Patch arch/arm64/kernel/setup.c to load embedded alioth DTB (psyche method)."""
import sys
from pathlib import Path

setup_c = Path(sys.argv[1])
src = setup_c.read_text(encoding="utf-8")

if "alioth-probe-fdt.h" in src:
    print("setup.c already patched for alioth embedded DTB")
    sys.exit(0)

inc_anchor = "#include <asm/mmu_context.h>"
assert inc_anchor in src, f"Could not find {inc_anchor} in {setup_c}"
src = src.replace(
    inc_anchor,
    '#include "alioth-probe-fdt.h"\n' + inc_anchor,
    1,
)

fn_anchor = """\tvoid *dt_virt = fixmap_remap_fdt(dt_phys, &size, PAGE_KERNEL);
\tconst char *name;

\tif (dt_virt)
\t\tmemblock_reserve(dt_phys, size);"""

fn_replacement = """\tvoid *dt_virt = fixmap_remap_fdt(dt_phys, &size, PAGE_KERNEL);
\tconst char *name;
\tphys_addr_t probe_phys;

\tif (dt_virt)
\t\tmemblock_reserve(dt_phys, size);

\tprobe_phys = alioth_prepare_probe_fdt(dt_virt);
\tif (probe_phys) {
\t\tdt_phys = probe_phys;
\t\tdt_virt = alioth_probe_tree;
\t\tsize = fdt_totalsize(dt_virt);
\t\tmemblock_reserve(dt_phys, size);
\t\tpr_info("alioth-ack618: using embedded alioth device tree\\n");
\t}"""

assert fn_anchor in src, f"Could not find setup_machine_fdt anchor in {setup_c}"
src = src.replace(fn_anchor, fn_replacement, 1)
setup_c.write_text(src, encoding="utf-8")
print(f"Patched {setup_c} with alioth embedded DTB hook successfully")
