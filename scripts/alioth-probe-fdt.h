/* SPDX-License-Identifier: GPL-2.0-only */
/*
 * Embedded DTB loader for Redmi K40 (alioth / SM8250-AC), adapted from
 * Xiaomi 12X (psyche) psyche-probe-fdt.h.
 *
 * Bypasses Qualcomm ABL vendor_boot/dtbo overlay corruption by replacing
 * the firmware-passed DTB in setup_machine_fdt() with our clean compile-time
 * alioth ACK 6.18 DTB while preserving ABL's /memory, /chosen, and mem_rsv.
 */

#include <linux/libfdt.h>
#include <linux/sizes.h>
#include <linux/string.h>

static const u8 alioth_probe_dtb[SZ_256K] __initconst __aligned(8) = {
#include "alioth-probe-dtb.inc"
};

/* Unflattened device-tree properties keep pointers into this buffer. */
static u8 alioth_probe_tree[SZ_256K] __aligned(PAGE_SIZE);

static int __init alioth_copy_fdt_properties(const void *source, int source_node,
					     void *target, int target_node)
{
	int offset;

	fdt_for_each_property_offset(offset, source, source_node) {
		const char *name;
		const void *value;
		int size, error;

		value = fdt_getprop_by_offset(source, offset, &name, &size);
		if (!value)
			return size;
		error = fdt_setprop(target, target_node, name, value, size);
		if (error)
			return error;
	}

	return offset == -FDT_ERR_NOTFOUND ? 0 : offset;
}

static void __init alioth_strip_arg(char *buf, const char *needle)
{
	size_t nlen = strlen(needle);
	char *p = buf;

	while ((p = strstr(p, needle)) != NULL) {
		char *start = p;
		char *end = p + nlen;

		/* Only match a complete, space-delimited token. */
		if ((start != buf && start[-1] != ' ') ||
		    (*end != '\0' && *end != ' ')) {
			p += nlen;
			continue;
		}
		while (*end == ' ')
			end++;
		if (*end == '\0' && start != buf) {
			/* Do not leave a trailing separator behind. */
			while (start > buf && start[-1] == ' ')
				start--;
		}
		memmove(start, end, strlen(end) + 1);
		p = start;
	}
}

static void __init alioth_append_arg(char *buf, size_t cap, const char *suffix)
{
	size_t blen = strlen(buf);
	size_t slen = strlen(suffix);

	if (blen + slen + 1 > cap)
		return;
	memcpy(buf + blen, suffix, slen + 1);
}

static void __init alioth_patch_bootargs(void *tree, int chosen_node)
{
	static char cmdline_buf[4096] __initdata;
	const char *orig;
	int len = 0;

	orig = fdt_getprop(tree, chosen_node, "bootargs", &len);
	if (orig && len > 0) {
		size_t copy_len = min_t(size_t, (size_t)len, sizeof(cmdline_buf) - 1);

		memcpy(cmdline_buf, orig, copy_len);
		cmdline_buf[copy_len] = '\0';
	} else {
		cmdline_buf[0] = '\0';
	}

	alioth_strip_arg(cmdline_buf, "console=ttynull");
	alioth_append_arg(cmdline_buf, sizeof(cmdline_buf),
			  " firmware_class.path=/vendor/firmware_mnt/image androidboot.boot_devices=soc/1d84000.ufshc printk.devkmsg=on");
#ifdef ALIOTH_EMBED_CONSOLE
	alioth_strip_arg(cmdline_buf, "console=ttyMSM0,115200n8");
	alioth_append_arg(cmdline_buf, sizeof(cmdline_buf),
			  " console=tty0 fbcon=font:TER16x32 loglevel=8 ignore_loglevel keep_bootcon pd_ignore_unused clk_ignore_unused");
#else
	alioth_append_arg(cmdline_buf, sizeof(cmdline_buf),
			  " pd_ignore_unused clk_ignore_unused");
#endif
	fdt_setprop_string(tree, chosen_node, "bootargs", cmdline_buf);
}

static phys_addr_t __init alioth_prepare_probe_fdt(const void *firmware)
{
	void *tree = alioth_probe_tree;
	int chosen, placeholder, index, memory_nodes = 0;
	const fdt32_t *msm_id;
	int len;

	if (!firmware ||
	    (fdt_node_check_compatible(firmware, 0, "qcom,kona") &&
	     fdt_node_check_compatible(firmware, 0, "qcom,sm8250")))
		return 0;
	msm_id = fdt_getprop(firmware, 0, "qcom,msm-id", &len);
	if (!msm_id || len < sizeof(*msm_id) || fdt32_to_cpu(*msm_id) != 0x164)
		return 0;
	if (fdt_address_cells(firmware, 0) != 2 || fdt_size_cells(firmware, 0) != 2)
		return 0;
	if (fdt_open_into(alioth_probe_dtb, tree, sizeof(alioth_probe_tree)))
		return 0;

	placeholder = fdt_path_offset(tree, "/memory@80000000");
	if (placeholder >= 0)
		fdt_del_node(tree, placeholder);
	placeholder = fdt_path_offset(tree, "/memory");
	if (placeholder >= 0)
		fdt_del_node(tree, placeholder);

	fdt_for_each_subnode(index, firmware, 0) {
		const char *type = fdt_getprop(firmware, index, "device_type", &len);
		const char *name;
		int node;

		if (!type || len != sizeof("memory") || memcmp(type, "memory", len))
			continue;
		if (!fdt_getprop(firmware, index, "reg", &len) || len < 16 || len % 16)
			return 0;
		name = fdt_get_name(firmware, index, &len);
		if (!name)
			return 0;
		node = fdt_add_subnode(tree, 0, name);
		if (node < 0 || alioth_copy_fdt_properties(firmware, index, tree, node))
			return 0;
		memory_nodes++;
	}
	if (!memory_nodes)
		return 0;

	chosen = fdt_path_offset(firmware, "/chosen");
	if (chosen < 0)
		return 0;
	index = fdt_path_offset(tree, "/chosen");
	if (index == -FDT_ERR_NOTFOUND)
		index = fdt_add_subnode(tree, 0, "chosen");
	if (index < 0 || alioth_copy_fdt_properties(firmware, chosen, tree, index))
		return 0;

	alioth_patch_bootargs(tree, index);

	for (index = 0; index < fdt_num_mem_rsv(firmware); index++) {
		u64 address, size;

		if (fdt_get_mem_rsv(firmware, index, &address, &size) ||
		    fdt_add_mem_rsv(tree, address, size))
			return 0;
	}
	if (fdt_pack(tree))
		return 0;

	return __pa_symbol(alioth_probe_tree);
}
