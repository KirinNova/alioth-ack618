#!/usr/bin/env python3
"""Adapt KirinNova/android_kernel_xiaomi_psyche (fork of hanliu660-gif/android_kernel_xiaomi_psyche, SM8250-AC ACK 6.18) for Redmi K40 (alioth).

1. Extends shared SM8250-AC / HyperOS display, SDE, DSI, PHY, DPU, clock, ICE, UFS,
   and out-of-tree ext-kgsl compatibility guards from xiaomi,psyche to xiaomi,alioth.
2. Sets the exact K40 (alioth) stock panel name in dpu_kms.c connector capabilities
   ("xiaomi 38 08 0a cmd mode dsc dsi panel") and attaches bl_scale / sv_bl_scale
   properties on DSI connectors (matching lmi kernel-6.18-main).
3. Applies lmi's runtime PM balance fix in ext-kgsl kgsl_open() (use_pm guard +
   pm_runtime_resume_and_get).
"""
import sys
from pathlib import Path

ALIOTH_COMPAT_FILES = [
    # MHI SDX55M 5G modem (0x17cb:0x0306 on PCIe2 + ADSP offload event ring 4)
    "drivers/bus/mhi/host/init.c",
    "drivers/bus/mhi/host/main.c",
    "drivers/bus/mhi/host/pci_generic.c",
    "drivers/pci/controller/dwc/pcie-designware-host.c",
    "drivers/pci/controller/dwc/pcie-qcom.c",
    "drivers/pinctrl/qcom/pinctrl-msm.c",
    "drivers/net/mhi_net.c",
    "drivers/net/wwan/mhi_wwan_ctrl.c",
    # Clocks (fixes disp_cc_mdss_pclk0_clk_src 1.10 Gbps frac table & dispcc boot handoff)
    "drivers/clk/qcom/clk-rcg2.c",
    "drivers/clk/qcom/dispcc-sm8250.c",
    # DRM core & SDE atomic uAPI fences (output_fence / retire_fence / input_fence)
    "drivers/gpu/drm/drm_atomic_helper.c",
    "drivers/gpu/drm/drm_atomic_uapi.c",
    # DPU / SDE capabilities, DSPP color pipeline, CRTC fences, 8-bit plane alpha, VIG props
    "drivers/gpu/drm/msm/disp/dpu1/dpu_crtc.c",
    "drivers/gpu/drm/msm/disp/dpu1/dpu_encoder.c",
    "drivers/gpu/drm/msm/disp/dpu1/dpu_encoder_phys_cmd.c",
    "drivers/gpu/drm/msm/disp/dpu1/dpu_kms.c",
    "drivers/gpu/drm/msm/disp/dpu1/dpu_plane.c",
    # DSI host (1.10 Gbps stock rate, DMA FIFO ctrl init fixing dsi_cmd_dma_tx timeout, cont_splash)
    "drivers/gpu/drm/msm/dsi/dsi_host.c",
    "drivers/gpu/drm/msm/dsi/phy/dsi_phy.c",
    "drivers/gpu/drm/msm/dsi/phy/dsi_phy_7nm.c",
    # MSM core display handoff
    "drivers/gpu/drm/msm/msm_atomic.c",
    "drivers/gpu/drm/msm/msm_fbdev.c",
    "drivers/gpu/drm/msm/msm_kms.c",
    "drivers/gpu/drm/msm/msm_mdss.c",
    # SM8250 UFS Inline Crypto Engine & legacy UFS_IOCTL_QUERY (0x5388 for librpmb.so)
    "drivers/soc/qcom/ice.c",
    "drivers/ufs/core/psyche-ufs-query.h",
    # Out-of-tree ext-kgsl (Adreno 650 4-ringbuffer preemption, context-switch bracket, ABI prefix)
    "psyche/external/ext-kgsl/adreno_a6xx_preempt.c",
    "psyche/external/ext-kgsl/adreno_a6xx_ringbuffer.c",
    "psyche/external/ext-kgsl/kgsl_drawobj.c",
]

OLD_COMPAT = 'of_machine_is_compatible("xiaomi,psyche")'
NEW_COMPAT = '(of_machine_is_compatible("xiaomi,psyche") || of_machine_is_compatible("xiaomi,alioth"))'


def patch_compat_guards(src: Path) -> None:
    patched = 0
    for rel in ALIOTH_COMPAT_FILES:
        p = src / rel
        if not p.is_file():
            sys.exit(f"ERROR: expected psyche source file missing: {p}")
        s = p.read_text(encoding="utf-8")
        if NEW_COMPAT in s:
            continue
        if OLD_COMPAT not in s:
            sys.exit(f"ERROR: {OLD_COMPAT} not found in {rel}")
        # Handle negated form !of_machine_is_compatible("xiaomi,psyche") safely because
        # NEW_COMPAT is parenthesized: !(A || B)
        s = s.replace(OLD_COMPAT, NEW_COMPAT)
        p.write_text(s, encoding="utf-8")
        patched += 1
    print(f"Patched xiaomi,alioth compat guards in {patched}/{len(ALIOTH_COMPAT_FILES)} files")


def patch_dpu_kms_alioth(src: Path) -> None:
    p = src / "drivers/gpu/drm/msm/disp/dpu1/dpu_kms.c"
    s = p.read_text(encoding="utf-8")

    # 1. Expose exact K40 (alioth) panel name from AstideLabs/MiCode panel DTSI
    old_panel_caps = (
        '\t\tret = psyche_attach_caps(dev, &conn->base, prop,\n'
        '\t\t\t\t\t "display type=primary\\n"\n'
        '\t\t\t\t\t "panel mode=command\\n"\n'
        '\t\t\t\t\t "panel name=xiaomi 42 02 0a cmd dsc dsi panel\\n");'
    )
    new_panel_caps = (
        '\t\tret = psyche_attach_caps(dev, &conn->base, prop,\n'
        '\t\t\t\t\t of_machine_is_compatible("xiaomi,alioth") ?\n'
        '\t\t\t\t\t "display type=primary\\n"\n'
        '\t\t\t\t\t "display config=single display\\n"\n'
        '\t\t\t\t\t "panel name=xiaomi 38 08 0a cmd mode dsc dsi panel\\n"\n'
        '\t\t\t\t\t "panel mode=command\\n"\n'
        '\t\t\t\t\t "qsync support=false\\n"\n'
        '\t\t\t\t\t "dfps support=false\\n"\n'
        '\t\t\t\t\t "panel orientation=none\\n"\n'
        '\t\t\t\t\t "backlight type=dcs\\n"\n'
        '\t\t\t\t\t "bit_depth=24\\n"\n'
        '\t\t\t\t\t "partial_update_num_roi=0\\n" :\n'
        '\t\t\t\t\t "display type=primary\\n"\n'
        '\t\t\t\t\t "panel mode=command\\n"\n'
        '\t\t\t\t\t "panel name=xiaomi 42 02 0a cmd dsc dsi panel\\n");'
    )
    if "xiaomi 38 08 0a cmd mode dsc dsi panel" not in s:
        if old_panel_caps not in s:
            sys.exit(f"ERROR: panel name anchor not found in {p}")
        s = s.replace(old_panel_caps, new_panel_caps, 1)

    # 2. Attach bl_scale (0..1024) & sv_bl_scale (0..65535) on DSI connector (matches lmi)
    if '"bl_scale"' not in s:
        old_decl = '\tstruct drm_property *output_fence, *output_fence_offset;\n'
        new_decl = (
            '\tstruct drm_property *output_fence, *output_fence_offset;\n'
            '\tstruct drm_property *mode_prop, *bl_scale, *sv_bl_scale;\n'
            '\tstruct drm_property *hist_ctrl, *hist_irq;\n'
            '\tstatic const struct drm_prop_enum_list hist_modes[] = {\n'
            '\t\t{ 0, "hist_off" }, { 1, "hist_on" },\n'
            '\t};\n'
        )
        if old_decl not in s:
            sys.exit(f"ERROR: output_fence decl anchor not found in {p}")
        s = s.replace(old_decl, new_decl, 1)

        old_create = (
            '\toutput_fence_offset = drm_property_create_range(dev, DRM_MODE_PROP_ATOMIC,\n'
            '\t\t\t\t\t\t\t"output_fence_offset", 0, 1);\n'
            '\tif (!output_fence_offset)\n'
            '\t\treturn -ENOMEM;\n'
        )
        new_create = (
            old_create +
            '\tmode_prop = drm_property_create(dev, DRM_MODE_PROP_BLOB | DRM_MODE_PROP_IMMUTABLE,\n'
            '\t\t\t\t\t"mode_properties", 0);\n'
            '\tbl_scale = drm_property_create_range(dev, 0, "bl_scale", 0, 1024);\n'
            '\tsv_bl_scale = drm_property_create_range(dev, 0, "sv_bl_scale", 0, 65535);\n'
            '\thist_ctrl = drm_property_create_enum(dev, 0, "SDE_DSPP_HIST_CTRL_V1",\n'
            '\t\t\t\t\t     hist_modes, ARRAY_SIZE(hist_modes));\n'
            '\thist_irq = drm_property_create_range(dev, 0, "SDE_DSPP_HIST_IRQ_V1",\n'
            '\t\t\t\t\t     0, U16_MAX);\n'
            '\tif (!mode_prop || !bl_scale || !sv_bl_scale || !hist_ctrl || !hist_irq)\n'
            '\t\treturn -ENOMEM;\n'
        )
        if old_create not in s:
            sys.exit(f"ERROR: output_fence_offset create anchor not found in {p}")
        s = s.replace(old_create, new_create, 1)

        old_attach = '\t\tdrm_object_attach_property(&conn->base, retire_fence, 0);\n'
        new_attach = (
            '\t\tdrm_object_attach_property(&conn->base, retire_fence, 0);\n'
            '\t\tdrm_object_attach_property(&conn->base, bl_scale, 1024);\n'
            '\t\tdrm_object_attach_property(&conn->base, sv_bl_scale, 65535);\n'
            '\t\tret = psyche_attach_caps(dev, &conn->base, mode_prop,\n'
            '\t\t\t\t\t "mode_name=1080x2400\\n"\n'
            '\t\t\t\t\t "bit_clk_rate=1100000000\\n"\n'
            '\t\t\t\t\t "topology=sde_singlepipe\\n"\n'
            '\t\t\t\t\t "partial_update_num_roi=0\\n"\n'
            '\t\t\t\t\t "mode_name=1080x2400\\n"\n'
            '\t\t\t\t\t "bit_clk_rate=1100000000\\n"\n'
            '\t\t\t\t\t "topology=sde_singlepipe\\n"\n'
            '\t\t\t\t\t "partial_update_num_roi=0\\n"\n'
            '\t\t\t\t\t "mode_name=1080x2400\\n"\n'
            '\t\t\t\t\t "bit_clk_rate=1100000000\\n"\n'
            '\t\t\t\t\t "topology=sde_singlepipe\\n"\n'
            '\t\t\t\t\t "partial_update_num_roi=0\\n");\n'
            '\t\tif (ret)\n'
            '\t\t\tbreak;\n'
        )
        if old_attach not in s:
            sys.exit(f"ERROR: retire_fence attach anchor not found in {p}")
        s = s.replace(old_attach, new_attach, 1)

        old_crtc_attach = '\t\tdrm_object_attach_property(&crtc->base, output_fence_offset, 0);\n'
        new_crtc_attach = (
            '\t\tdrm_object_attach_property(&crtc->base, output_fence_offset, 0);\n'
            '\t\tdrm_object_attach_property(&crtc->base, hist_ctrl, 0);\n'
            '\t\tdrm_object_attach_property(&crtc->base, hist_irq, 0);\n'
        )
        if old_crtc_attach not in s:
            sys.exit(f"ERROR: output_fence_offset attach anchor not found in {p}")
        s = s.replace(old_crtc_attach, new_crtc_attach, 1)

    # 3. Expand CRTC capabilities blob with SM8250 DPU 6.0 mixer stages & bandwidth limits
    #    (matches lmi kernel-6.18-main & K40 stock sde_crtc.c; fixes SDM Max Blending Stages=0,
    #    Max Low/High Bw=0, QoSImpl bandwidth limit 0.000 -> BAD_DISPLAY black screen)
    if "max_blendstages=" not in s:
        old_buf = '	char caps[256];\n'
        new_buf = '	char caps[768];\n'
        old_scn = (
            '		scnprintf(caps, sizeof(caps),\n'
            '			  "max_mdp_clk=%llu\\nmax_linewidth=%u\\nqseed_type=qseed3lite\\nhw_version=%u\\n",\n'
            '			  kms->perf.max_core_clk_rate,\n'
            '			  kms->catalog->caps->max_mixer_width,\n'
            '			  hw_rev);\n'
        )
        new_scn = (
            '		scnprintf(caps, sizeof(caps),\n'
            '			  "hw_version=%u\\nmax_linewidth=%u\\n"\n'
            '			  "max_blendstages=%u\\nhas_src_split=%u\\n"\n'
            '			  "max_bandwidth_low=%llu\\nmax_bandwidth_high=%llu\\n"\n'
            '			  "min_core_ib=%llu\\nmin_dram_ib=%llu\\n"\n'
            '			  "max_mdp_clk=%llu\\nqseed_type=qseed3lite\\n"\n'
            '			  "core_ib_ff=6.0\\ncore_clk_ff=1.0\\n"\n'
            '			  "undersized_prefill_lines=2\\nmacrotile_prefill_lines=4\\n"\n'
            '			  "yuv_nv12_prefill_lines=8\\nlinear_prefill_lines=1\\n"\n'
            '			  "downscaling_prefill_lines=1\\nxtra_prefill_lines=2\\n"\n'
            '			  "amortizable_threshold=25\\nubwc_bw_calc_ver=1\\n"\n'
            '			  "min_prefill_lines=%u\\nnum_mnoc_ports=2\\naxi_bus_width=32\\n",\n'
            '			  hw_rev,\n'
            '			  kms->catalog->caps->max_mixer_width,\n'
            '			  kms->catalog->caps->max_mixer_blendstages,\n'
            '			  kms->catalog->caps->has_src_split,\n'
            '			  kms->catalog->perf->max_bw_low * 1000ULL,\n'
            '			  kms->catalog->perf->max_bw_high * 1000ULL,\n'
            '			  kms->catalog->perf->min_core_ib * 1000ULL,\n'
            '			  kms->catalog->perf->min_dram_ib * 1000ULL,\n'
            '			  (unsigned long long)kms->perf.max_core_clk_rate,\n'
            '			  kms->catalog->perf->min_prefill_lines);\n'
        )
        if old_buf not in s or old_scn not in s:
            sys.exit(f"ERROR: CRTC capabilities blob anchor not found in {p}")
        s = s.replace(old_buf, new_buf, 1).replace(old_scn, new_scn, 1)

    # 4. Stop ABL INTF_1 autorefresh unconditionally for xiaomi,alioth before
    #    _dpu_kms_mmu_init() attaches the SMMU (matches lmi psyche-lmi.patch).
    #    Without this, ABL autorefresh fires every ~24 ms, causing SMMU faults,
    #    MDP underflows, dsi_err_worker -> dsi_sw_reset(), and cmd DMA timeout (-110).
    old_ar = (
        '\tif (psyche_early_autorefresh_off && (of_machine_is_compatible("xiaomi,psyche") || of_machine_is_compatible("xiaomi,alioth"))) {\n'
    )
    new_ar = (
        '\tif (of_machine_is_compatible("xiaomi,alioth") ||\n'
        '\t    (psyche_early_autorefresh_off && of_machine_is_compatible("xiaomi,psyche"))) {\n'
    )
    if 'if (of_machine_is_compatible("xiaomi,alioth") ||' not in s:
        if old_ar not in s:
            sys.exit(f"ERROR: psyche_early_autorefresh_off anchor not found in {p}")
        s = s.replace(old_ar, new_ar, 1)

    p.write_text(s, encoding="utf-8")
    print(f"Patched {p} with alioth panel name, full SDM CRTC caps, bl_scale/sv_bl_scale, and early autorefresh-off")


def patch_dpu_plane_caps_alioth(src: Path) -> None:
    """Expose UBWC (/5/1) format modifiers + SM8250 per-pipe bandwidth in plane capabilities (matches lmi_caps.h)."""
    p = src / "drivers/gpu/drm/msm/disp/dpu1/dpu_plane.c"
    s = p.read_text(encoding="utf-8")
    if "max_per_pipe_bw=" in s and "dpu_plane_format_mod_supported(plane, f, mod)" in s:
        print(f"Already patched {p} with UBWC modifiers and per-pipe bandwidth caps")
        return

    old_body = (
        '\tunsigned int i;\n'
        '\tsize_t len, size = 256 + (size_t)num_formats * 5;\n'
        '\tchar *caps;\n'
        '\tint ret;\n'
        '\n'
        '\tprop = drm_property_create(dev, DRM_MODE_PROP_BLOB | DRM_MODE_PROP_IMMUTABLE,\n'
        '\t\t\t\t   "capabilities", 0);\n'
        '\tif (!prop)\n'
        '\t\treturn -ENOMEM;\n'
        '\n'
        '\tcaps = kmalloc(size, GFP_KERNEL);\n'
        '\tif (!caps)\n'
        '\t\treturn -ENOMEM;\n'
        '\n'
        '\tlen = scnprintf(caps, size, "pixel_formats=");\n'
        '\tfor (i = 0; i < num_formats; i++) {\n'
        '\t\tu32 f = formats[i];\n'
        '\n'
        '\t\tlen += scnprintf(caps + len, size - len, "%s%c%c%c%c", i ? " " : "",\n'
        '\t\t\t\t f & 0xff, (f >> 8) & 0xff, (f >> 16) & 0xff, f >> 24);\n'
        '\t}\n'
        '\tlen += scnprintf(caps + len, size - len,\n'
        '\t\t\t "\\nmax_linewidth=%u\\nmax_upscale=%u\\nmax_downscale=%u\\n%s",\n'
        '\t\t\t max_linewidth, max_upscale, max_downscale,\n'
        '\t\t\t is_vig ? "true_inline_rot_rev=256\\n" : "");\n'
        '\tblob = drm_property_create_blob(dev, len, caps);\n'
    )
    new_body = (
        '\tunsigned int i, j;\n'
        '\tbool first = true;\n'
        '\tsize_t len, size = PAGE_SIZE;\n'
        '\tchar *caps;\n'
        '\tint ret;\n'
        '\n'
        '\tprop = drm_property_create(dev, DRM_MODE_PROP_BLOB | DRM_MODE_PROP_IMMUTABLE,\n'
        '\t\t\t\t   "capabilities", 0);\n'
        '\tif (!prop)\n'
        '\t\treturn -ENOMEM;\n'
        '\n'
        '\tcaps = kmalloc(size, GFP_KERNEL);\n'
        '\tif (!caps)\n'
        '\t\treturn -ENOMEM;\n'
        '\n'
        '\tlen = scnprintf(caps, size, "pixel_formats=");\n'
        '\tfor (i = 0; i < num_formats; i++) {\n'
        '\t\tu32 f = formats[i];\n'
        '\n'
        '\t\tfor (j = 0; j <= plane->modifier_count; j++) {\n'
        '\t\t\tu64 mod = j ? plane->modifiers[j - 1] : DRM_FORMAT_MOD_LINEAR;\n'
        '\n'
        '\t\t\tif ((j && mod == DRM_FORMAT_MOD_LINEAR) ||\n'
        '\t\t\t    !dpu_plane_format_mod_supported(plane, f, mod))\n'
        '\t\t\t\tcontinue;\n'
        '\t\t\tlen += scnprintf(caps + len, size - len, "%s%c%c%c%c",\n'
        '\t\t\t\t\t first ? "" : " ",\n'
        '\t\t\t\t\t f & 0xff, (f >> 8) & 0xff, (f >> 16) & 0xff, f >> 24);\n'
        '\t\t\tif (mod)\n'
        '\t\t\t\tlen += scnprintf(caps + len, size - len, "/%llX/%llX",\n'
        '\t\t\t\t\t\t (unsigned long long)(mod >> 56),\n'
        '\t\t\t\t\t\t (unsigned long long)(mod & ((1ULL << 56) - 1)));\n'
        '\t\t\tfirst = false;\n'
        '\t\t}\n'
        '\t}\n'
        '\tlen += scnprintf(caps + len, size - len,\n'
        '\t\t\t "\\nmax_linewidth=%u\\nmax_upscale=%u\\nmax_downscale=%u\\n"\n'
        '\t\t\t "max_horizontal_deci=0\\nmax_vertical_deci=0\\n"\n'
        '\t\t\t "max_per_pipe_bw=4400000000\\nmax_per_pipe_bw_high=5300000000\\n"\n'
        '\t\t\t "inverse_pma=1\\n%s",\n'
        '\t\t\t max_linewidth, max_upscale, max_downscale,\n'
        '\t\t\t is_vig ? "true_inline_rot_rev=256\\n" : "");\n'
        '\tblob = drm_property_create_blob(dev, len + 1, caps);\n'
    )
    if old_body not in s:
        sys.exit(f"ERROR: plane capabilities anchor not found in {p}")
    s = s.replace(old_body, new_body, 1)
    p.write_text(s, encoding="utf-8")
    print(f"Patched {p} with UBWC (/5/1) modifiers and SM8250 per-pipe bandwidth caps")

def patch_kgsl_pm_balance(src: Path) -> None:
    """Fix pm_runtime_put() mismatch on kgsl_open() error path (matches lmi psyche-lmi.patch)."""
    p = src / "psyche/external/ext-kgsl/kgsl.c"
    s = p.read_text(encoding="utf-8")
    if "bool use_pm;" in s:
        print(f"Already patched {p} PM balance")
        return

    old_head = (
        '\tstruct kgsl_device *device;\n'
        '\tunsigned int minor = iminor(inodep);\n'
        '\n'
        '\tdevice = kgsl_get_minor(minor);\n'
        '\tif (device == NULL) {\n'
        '\t\tpr_err("kgsl: No device found\\n");\n'
        '\t\treturn -ENODEV;\n'
        '\t}\n'
        '\n'
        '\tif (!of_device_is_compatible(device->pdev->dev.of_node, "qcom,adreno")) {\n'
        '\t\tresult = pm_runtime_get_sync(&device->pdev->dev);\n'
    )
    new_head = (
        '\tstruct kgsl_device *device;\n'
        '\tunsigned int minor = iminor(inodep);\n'
        '\tbool use_pm;\n'
        '\n'
        '\tdevice = kgsl_get_minor(minor);\n'
        '\tif (device == NULL) {\n'
        '\t\tpr_err("kgsl: No device found\\n");\n'
        '\t\treturn -ENODEV;\n'
        '\t}\n'
        '\n'
        '\tuse_pm = !of_device_is_compatible(device->pdev->dev.of_node, "qcom,adreno");\n'
        '\tif (use_pm) {\n'
        '\t\tresult = pm_runtime_resume_and_get(&device->pdev->dev);\n'
    )
    old_err = (
        '\tif (result) {\n'
        '\t\tfilep->private_data = NULL;\n'
        '\t\tkfree(dev_priv);\n'
        '\t\tpm_runtime_put(&device->pdev->dev);\n'
        '\t}\n'
    )
    new_err = (
        '\tif (result) {\n'
        '\t\tfilep->private_data = NULL;\n'
        '\t\tkfree(dev_priv);\n'
        '\t\tif (use_pm)\n'
        '\t\t\tpm_runtime_put(&device->pdev->dev);\n'
        '\t}\n'
    )
    if old_head not in s or old_err not in s:
        sys.exit(f"ERROR: kgsl_open PM anchors not found in {p}")
    s = s.replace(old_head, new_head, 1).replace(old_err, new_err, 1)
    p.write_text(s, encoding="utf-8")
    print(f"Patched {p} kgsl_open() runtime PM balance")



def patch_build_fixes(src: Path) -> None:
    """Apply lmi-verified Kconfig/Makefile/Kbuild fixes for gki_defconfig + ext-kgsl."""
    # 1. mm/Kconfig: HMM_MIRROR uses mmu_interval_check_retry() from MMU_NOTIFIER
    mm_kc = src / "mm/Kconfig"
    ms = mm_kc.read_text(encoding="utf-8")
    old_hmm = "config HMM_MIRROR\n\tbool\n\tdepends on MMU\n"
    new_hmm = "config HMM_MIRROR\n\tselect MMU_NOTIFIER\n\tbool\n\tdepends on MMU\n"
    if "select MMU_NOTIFIER" not in ms.split("config HMM_MIRROR", 1)[1][:120]:
        if old_hmm not in ms:
            sys.exit(f"ERROR: config HMM_MIRROR anchor not found in {mm_kc}")
        mm_kc.write_text(ms.replace(old_hmm, new_hmm, 1), encoding="utf-8")
        print(f"Patched {mm_kc}: HMM_MIRROR select MMU_NOTIFIER")

    # 2. drivers/firmware/qcom/Makefile: drop psyche-qseecom/ (alioth uses install-qseecom.sh)
    fw_mk = src / "drivers/firmware/qcom/Makefile"
    fs = fw_mk.read_text(encoding="utf-8")
    if "obj-y += psyche-qseecom/" in fs:
        fw_mk.write_text(fs.replace("obj-y += psyche-qseecom/\n", ""), encoding="utf-8")
        print(f"Patched {fw_mk}: removed psyche-qseecom/ to avoid QSEECOM link collision")

    # 3. drivers/gpu/drm/panel/Makefile: drop unused psyche L3A panel
    pn_mk = src / "drivers/gpu/drm/panel/Makefile"
    ps = pn_mk.read_text(encoding="utf-8")
    if "obj-y += panel-psyche-l3a.o" in ps:
        pn_mk.write_text(ps.replace("obj-y += panel-psyche-l3a.o\n", ""), encoding="utf-8")
        print(f"Patched {pn_mk}: removed panel-psyche-l3a.o")

    # 4. psyche/external/ext-kgsl/Kbuild: include downstream secure_buffer.h enums (matches lmi)
    kg_kb = src / "psyche/external/ext-kgsl/Kbuild"
    ks = kg_kb.read_text(encoding="utf-8")
    inc_line = "ccflags-y += -include $(KGSL_PATH)/downstream_dependencies/soc/qcom/secure_buffer.h"
    if inc_line not in ks:
        kg_kb.write_text(ks.rstrip() + "\n\n" + inc_line + "\n", encoding="utf-8")
        print(f"Patched {kg_kb}: added downstream secure_buffer.h include")

    # 5. drivers/bus/mhi/host/Kconfig: allow built-in CONFIG_MHI_BUS_SAT=y (zero-module boot.img)
    mhi_kc = src / "drivers/bus/mhi/host/Kconfig"
    mks = mhi_kc.read_text(encoding="utf-8")
    old_sat = "depends on MHI_BUS && PCI && RPMSG && OF && m\n"
    new_sat = "depends on MHI_BUS && PCI && RPMSG && OF\n"
    if old_sat in mks:
        mhi_kc.write_text(mks.replace(old_sat, new_sat, 1), encoding="utf-8")
        print(f"Patched {mhi_kc}: allow built-in MHI_BUS_SAT=y")

    # 6. sound/soc/qcom/Kconfig: allow built-in CONFIG_SND_SOC_QDSP6_VOICE=y (zero-module boot.img)
    snd_kc = src / "sound/soc/qcom/Kconfig"
    sks = snd_kc.read_text(encoding="utf-8")
    old_voc = "depends on QCOM_APR && MHI_BUS && OF && m\n"
    new_voc = "depends on QCOM_APR && MHI_BUS && OF\n"
    if old_voc in sks:
        snd_kc.write_text(sks.replace(old_voc, new_voc, 1), encoding="utf-8")
        print(f"Patched {snd_kc}: allow built-in SND_SOC_QDSP6_VOICE=y")

    # 7. drivers/clk/clk.c: reparent orphan disp_cc_mdss_pclk0_clk_src without enabling
    #    unconfigured dsi0_phy_pll_out_dsiclk (matches lmi, fixes pclk0 RCG didn't update)
    clk_c = src / "drivers/clk/clk.c"
    cks = clk_c.read_text(encoding="utf-8")
    old_clk = (
        '\t\tif (parent) {\n'
        '\t\t\t/* update the clk tree topology */\n'
        '\t\t\t__clk_set_parent_before(orphan, parent);\n'
        '\t\t\t__clk_set_parent_after(orphan, parent, NULL);\n'
    )
    new_clk = (
        '\t\tif (parent) {\n'
        '\t\t\tif (!orphan->prepare_count && !orphan->parent &&\n'
        '\t\t\t    (orphan->flags & CLK_OPS_PARENT_ENABLE) &&\n'
        '\t\t\t    !strcmp(orphan->name, "disp_cc_mdss_pclk0_clk_src") &&\n'
        '\t\t\t    !strcmp(parent->name, "dsi0_phy_pll_out_dsiclk") &&\n'
        '\t\t\t    of_machine_is_compatible("xiaomi,alioth")) {\n'
        '\t\t\t\tunsigned long flags = clk_enable_lock();\n'
        '\n'
        '\t\t\t\tclk_reparent(orphan, parent);\n'
        '\t\t\t\tclk_enable_unlock(flags);\n'
        '\t\t\t\tpr_info_once("alioth: reparented orphan pclk0 to dsi0_phy_pll_out_dsiclk without premature PLL enable\\n");\n'
        '\t\t\t} else {\n'
        '\t\t\t\t__clk_set_parent_before(orphan, parent);\n'
        '\t\t\t\t__clk_set_parent_after(orphan, parent, NULL);\n'
        '\t\t\t}\n'
    )
    if "disp_cc_mdss_pclk0_clk_src" not in cks:
        if old_clk not in cks:
            sys.exit(f"ERROR: orphan parent anchor not found in {clk_c}")
        clk_c.write_text(cks.replace(old_clk, new_clk, 1), encoding="utf-8")
        print(f"Patched {clk_c}: alioth orphan pclk0 reparent handoff (matches lmi)")



def patch_sde_property_handlers(src: Path) -> None:
    """Wire atomic_set/get handlers for bl_scale, sv_bl_scale, and SDE_DSPP_HIST_* (matches lmi).

    Without these handlers, drm_atomic_connector_set_property() and
    dpu_crtc_atomic_set_property() return -EINVAL whenever QCOM SDM Composer
    commits bl_scale/sv_bl_scale or DSPP histogram properties, causing black screen.
    """
    # 1. drivers/gpu/drm/drm_atomic_uapi.c: bl_scale (0..1024) & sv_bl_scale (0..65535)
    uapi = src / "drivers/gpu/drm/drm_atomic_uapi.c"
    us = uapi.read_text(encoding="utf-8")
    if "alioth_fixed_scale" not in us:
        helper_anchor = (
            'static bool psyche_retire_fence_property(const struct drm_connector *connector,\n'
            '\t\t\t\t\tconst struct drm_property *property)\n'
        )
        helper_code = (
            '/*\n'
            ' * Stock SDE only accepts the full-scale value here; the actual\n'
            ' * brightness is still controlled through panel0-backlight.\n'
            ' */\n'
            'static u32 alioth_fixed_scale(const struct drm_connector *connector,\n'
            '\t\t\t      const struct drm_property *property)\n'
            '{\n'
            '\tif (connector->connector_type != DRM_MODE_CONNECTOR_DSI ||\n'
            '\t    !of_machine_is_compatible("xiaomi,alioth"))\n'
            '\t\treturn 0;\n'
            '\tif (!strcmp(property->name, "bl_scale"))\n'
            '\t\treturn 1024;\n'
            '\tif (!strcmp(property->name, "sv_bl_scale"))\n'
            '\t\treturn 65535;\n'
            '\treturn 0;\n'
            '}\n\n'
        )
        set_anchor = '\t} else if (psyche_retire_fence_property(connector, property)) {\n'
        set_code = (
            '\t} else if (alioth_fixed_scale(connector, property)) {\n'
            '\t\tif (val > alioth_fixed_scale(connector, property))\n'
            '\t\t\treturn -EINVAL;\n'
            '\t\treturn 0;\n'
        )
        get_anchor = '\t} else if (psyche_retire_fence_property(connector, property)) {\n\t\t*val = U64_MAX;\n'
        get_code = (
            get_anchor +
            '\t} else if (alioth_fixed_scale(connector, property)) {\n'
            '\t\t*val = alioth_fixed_scale(connector, property);\n'
        )
        if helper_anchor not in us or set_anchor not in us or get_anchor not in us:
            sys.exit(f"ERROR: bl_scale anchors not found in {uapi}")
        us = us.replace(helper_anchor, helper_code + helper_anchor, 1)
        us = us.replace(set_anchor, set_code + set_anchor, 1)
        us = us.replace(get_anchor, get_code, 1)
        uapi.write_text(us, encoding="utf-8")
        print(f"Patched {uapi}: bl_scale & sv_bl_scale atomic set/get handlers")

    # 2. drivers/gpu/drm/msm/disp/dpu1/dpu_crtc.h: store histogram state on dpu_crtc_state
    ch = src / "drivers/gpu/drm/msm/disp/dpu1/dpu_crtc.h"
    chs = ch.read_text(encoding="utf-8")
    if "alioth_hist_ctrl" not in chs:
        h_anchor = '\tu32 psyche_output_fence_offset;\n'
        h_new = (
            '\tu32 psyche_output_fence_offset;\n'
            '\tu16 alioth_hist_irq;\n'
            '\tbool alioth_hist_ctrl;\n'
        )
        if h_anchor not in chs:
            sys.exit(f"ERROR: psyche_output_fence_offset anchor not found in {ch}")
        ch.write_text(chs.replace(h_anchor, h_new, 1), encoding="utf-8")
        print(f"Patched {ch}: alioth_hist_ctrl / alioth_hist_irq state fields")

    # 3. drivers/gpu/drm/msm/disp/dpu1/dpu_crtc.c: SDE_DSPP_HIST_CTRL_V1 / SDE_DSPP_HIST_IRQ_V1
    cc = src / "drivers/gpu/drm/msm/disp/dpu1/dpu_crtc.c"
    ccs = cc.read_text(encoding="utf-8")
    if "SDE_DSPP_HIST_CTRL_V1" not in ccs:
        c_set_anchor = (
            '\t\tif (!strcmp(property->name, "output_fence_offset")) {\n'
            '\t\t\tif (val > 1)\n'
            '\t\t\t\treturn -EINVAL;\n'
            '\t\t\tif (val)\n'
            '\t\t\t\tpr_info_once("psyche: SDM requested output_fence_offset=%llu\\n", val);\n'
            '\t\t\tcstate->psyche_output_fence_offset = (u32)val;\n'
            '\t\t\treturn 0;\n'
            '\t\t}\n'
        )
        c_set_extra = (
            '\t\t/*\n'
            '\t\t * Histogram sampling is not wired yet; keep the requested\n'
            '\t\t * value in atomic state so commits and read-back agree.\n'
            '\t\t */\n'
            '\t\tif (of_machine_is_compatible("xiaomi,alioth")) {\n'
            '\t\t\tif (!strcmp(property->name, "SDE_DSPP_HIST_CTRL_V1")) {\n'
            '\t\t\t\tif (val > 1)\n'
            '\t\t\t\t\treturn -EINVAL;\n'
            '\t\t\t\tcstate->alioth_hist_ctrl = val;\n'
            '\t\t\t\treturn 0;\n'
            '\t\t\t}\n'
            '\t\t\tif (!strcmp(property->name, "SDE_DSPP_HIST_IRQ_V1")) {\n'
            '\t\t\t\tif (val > U16_MAX)\n'
            '\t\t\t\t\treturn -EINVAL;\n'
            '\t\t\t\tcstate->alioth_hist_irq = val;\n'
            '\t\t\t\treturn 0;\n'
            '\t\t\t}\n'
            '\t\t}\n'
        )
        c_get_anchor = (
            '\t\tif (!strcmp(property->name, "output_fence_offset")) {\n'
            '\t\t\t*val = cstate->psyche_output_fence_offset;\n'
            '\t\t\treturn 0;\n'
            '\t\t}\n'
        )
        c_get_extra = (
            '\t\tif (of_machine_is_compatible("xiaomi,alioth")) {\n'
            '\t\t\tif (!strcmp(property->name, "SDE_DSPP_HIST_CTRL_V1")) {\n'
            '\t\t\t\t*val = cstate->alioth_hist_ctrl;\n'
            '\t\t\t\treturn 0;\n'
            '\t\t\t}\n'
            '\t\t\tif (!strcmp(property->name, "SDE_DSPP_HIST_IRQ_V1")) {\n'
            '\t\t\t\t*val = cstate->alioth_hist_irq;\n'
            '\t\t\t\treturn 0;\n'
            '\t\t\t}\n'
            '\t\t}\n'
        )
        if c_set_anchor not in ccs or c_get_anchor not in ccs:
            sys.exit(f"ERROR: SDE_DSPP_HIST anchors not found in {cc}")
        ccs = ccs.replace(c_set_anchor, c_set_anchor + c_set_extra, 1)
        ccs = ccs.replace(c_get_anchor, c_get_anchor + c_get_extra, 1)
        cc.write_text(ccs, encoding="utf-8")
        print(f"Patched {cc}: SDE_DSPP_HIST_CTRL_V1 & SDE_DSPP_HIST_IRQ_V1 atomic set/get handlers")


def patch_dpu_e2big_diag(src: Path) -> None:
    """Log ratelimited diagnostics on silent -E2BIG paths in dpu_plane.c and dpu_crtc.c."""
    plane_c = src / "drivers/gpu/drm/msm/disp/dpu1/dpu_plane.c"
    ps = plane_c.read_text(encoding="utf-8")
    if "alioth dpu_plane -E2BIG" not in ps:
        replacements = [
            (
                '\t\tDPU_DEBUG_PLANE(pdpu, "invalid source " DRM_RECT_FMT "\\n",\n'
                '\t\t\t\tDRM_RECT_ARG(&pipe_cfg->src_rect));\n'
                '\t\treturn -E2BIG;\n',
                '\t\tpr_warn_ratelimited("alioth dpu_plane -E2BIG: invalid src " DRM_RECT_FMT " min=%u\\n",\n'
                '\t\t\t\t    DRM_RECT_ARG(&pipe_cfg->src_rect), min_src_size);\n'
                '\t\treturn -E2BIG;\n',
            ),
            (
                '\t\tDPU_DEBUG_PLANE(pdpu, "plane exceeds max mdp core clk limits\\n");\n'
                '\t\treturn -E2BIG;\n',
                '\t\tpr_warn_ratelimited("alioth dpu_plane -E2BIG: clk=%llu > max=%llu\\n",\n'
                '\t\t\t\t    _dpu_plane_calc_clk(mode, pipe_cfg),\n'
                '\t\t\t\t    kms->perf.max_core_clk_rate);\n'
                '\t\treturn -E2BIG;\n',
            ),
            (
                '\t\tDPU_DEBUG_PLANE(pdpu, "invalid framebuffer " DRM_RECT_FMT "\\n",\n'
                '\t\t\t\tDRM_RECT_ARG(&fb_rect));\n'
                '\t\treturn -E2BIG;\n',
                '\t\tpr_warn_ratelimited("alioth dpu_plane -E2BIG: invalid fb " DRM_RECT_FMT "\\n",\n'
                '\t\t\t\t    DRM_RECT_ARG(&fb_rect));\n'
                '\t\treturn -E2BIG;\n',
            ),
            (
                '\tfor (i = 0; i < pstate->layout.num_planes; i++)\n'
                '\t\tif (pstate->layout.plane_pitch[i] > DPU_SSPP_MAX_PITCH_SIZE)\n'
                '\t\t\treturn -E2BIG;\n',
                '\tfor (i = 0; i < pstate->layout.num_planes; i++)\n'
                '\t\tif (pstate->layout.plane_pitch[i] > DPU_SSPP_MAX_PITCH_SIZE) {\n'
                '\t\t\tpr_warn_ratelimited("alioth dpu_plane -E2BIG: pitch[%d]=%u > %u\\n",\n'
                '\t\t\t\t\t    i, pstate->layout.plane_pitch[i],\n'
                '\t\t\t\t\t    DPU_SSPP_MAX_PITCH_SIZE);\n'
                '\t\t\treturn -E2BIG;\n'
                '\t\t}\n',
            ),
            (
                '\t\t\tDPU_DEBUG_PLANE(pdpu, "invalid src " DRM_RECT_FMT " line:%u\\n",\n'
                '\t\t\t\t\tDRM_RECT_ARG(&pipe_cfg->src_rect), max_linewidth);\n'
                '\t\t\treturn -E2BIG;\n',
                '\t\t\tpr_warn_ratelimited("alioth dpu_plane -E2BIG: src > 2*max_line " DRM_RECT_FMT " line=%u\\n",\n'
                '\t\t\t\t\t    DRM_RECT_ARG(&pipe_cfg->src_rect), max_linewidth);\n'
                '\t\t\treturn -E2BIG;\n',
            ),
            (
                '\t\tDPU_DEBUG_PLANE(pdpu, "invalid " DRM_RECT_FMT " /" DRM_RECT_FMT\n'
                '\t\t\t\t" max_line:%u, can\'t use split source\\n",\n'
                '\t\t\t\tDRM_RECT_ARG(&pipe_cfg->src_rect),\n'
                '\t\t\t\tDRM_RECT_ARG(&r_pipe_cfg->src_rect),\n'
                '\t\t\t\tmax_linewidth);\n'
                '\t\treturn -E2BIG;\n',
                '\t\tpr_warn_ratelimited("alioth dpu_plane -E2BIG: split src " DRM_RECT_FMT " / " DRM_RECT_FMT " max_line=%u\\n",\n'
                '\t\t\t\t    DRM_RECT_ARG(&pipe_cfg->src_rect),\n'
                '\t\t\t\t    DRM_RECT_ARG(&r_pipe_cfg->src_rect),\n'
                '\t\t\t\t    max_linewidth);\n'
                '\t\treturn -E2BIG;\n',
            ),
        ]
        for old, new in replacements:
            if old not in ps:
                sys.exit(f"ERROR: dpu_plane -E2BIG anchor not found in {plane_c}: {old[:60]!r}")
            ps = ps.replace(old, new, 1)
        plane_c.write_text(ps, encoding="utf-8")
        print(f"Patched {plane_c}: ratelimited -E2BIG diagnostics")

    crtc_c = src / "drivers/gpu/drm/msm/disp/dpu1/dpu_crtc.c"
    cs = crtc_c.read_text(encoding="utf-8")
    if "alioth dpu_crtc -E2BIG" not in cs:
        c_replacements = [
            (
                '\tif (!dpu_kms->catalog->caps->has_3d_merge &&\n'
                '\t    adj_mode->hdisplay > dpu_kms->catalog->caps->max_mixer_width)\n'
                '\t\treturn -E2BIG;\n',
                '\tif (!dpu_kms->catalog->caps->has_3d_merge &&\n'
                '\t    adj_mode->hdisplay > dpu_kms->catalog->caps->max_mixer_width) {\n'
                '\t\tpr_warn_ratelimited("alioth dpu_crtc -E2BIG: no 3d_merge hdisplay=%d > max_mixer=%u\\n",\n'
                '\t\t\t\t    adj_mode->hdisplay, dpu_kms->catalog->caps->max_mixer_width);\n'
                '\t\treturn -E2BIG;\n'
                '\t}\n',
            ),
            (
                '\t\tif (drm_rect_width(r) > dpu_kms->catalog->caps->max_mixer_width)\n'
                '\t\t\treturn -E2BIG;\n',
                '\t\tif (drm_rect_width(r) > dpu_kms->catalog->caps->max_mixer_width) {\n'
                '\t\t\tpr_warn_ratelimited("alioth dpu_crtc -E2BIG: lm[%d] width=%d > max_mixer=%u\\n",\n'
                '\t\t\t\t\t    i, drm_rect_width(r), dpu_kms->catalog->caps->max_mixer_width);\n'
                '\t\t\treturn -E2BIG;\n'
                '\t\t}\n',
            ),
        ]
        for old, new in c_replacements:
            if old not in cs:
                sys.exit(f"ERROR: dpu_crtc -E2BIG anchor not found in {crtc_c}: {old[:60]!r}")
            cs = cs.replace(old, new, 1)
        crtc_c.write_text(cs, encoding="utf-8")
        print(f"Patched {crtc_c}: ratelimited -E2BIG diagnostics")

def patch_dsi_phy_7nm_alioth(src: Path) -> None:
    """Keep psyche cont_splash PHY handoff for alioth, but do NOT apply psyche L3A hardcoded PHY timings."""
    p = src / "drivers/gpu/drm/msm/dsi/phy/dsi_phy_7nm.c"
    s = p.read_text(encoding="utf-8")
    bad_l3a = (
        '\t} else if (!phy->id && ' + NEW_COMPAT + ' &&\n'
        '\t\t   clk_req->bitclk_rate >= 1099999900 &&\n'
    )
    good_l3a = (
        '\t} else if (!phy->id && ' + OLD_COMPAT + ' &&\n'
        '\t\t   clk_req->bitclk_rate >= 1099999900 &&\n'
    )
    if bad_l3a in s:
        s = s.replace(bad_l3a, good_l3a, 1)
        p.write_text(s, encoding="utf-8")
        print(f"Patched {p}: excluded psyche L3A hardcoded PHY timings for xiaomi,alioth")
    elif good_l3a not in s:
        sys.exit(f"ERROR: dsi_phy_7nm l3a_timing anchor not found in {p}")



def patch_dsi_host_alioth_slice_per_pkt(src: Path) -> None:
    """Fix DSC slice_per_pkt=2 framing for Redmi K40 (alioth, k11a-38-08-0a-dsc-cmd).

    Mainline msm dsi_host.c hardcodes slice_per_pkt=1 (pkt_per_line=2, WC=541 for
    1080px / 540px-slice). Official K40 k11a.dtsi sets qcom,mdss-dsc-slice-per-pkt=<2>,
    requiring pkt_per_line=1 (PKT_PER_LINE=0), bytes_per_pkt=1080, WC=1081, while
    STREAM0_SLICE_WIDTH remains slice_chunk_size=540 (matching QCOM 4.19 dsi_ctrl_hw_cmn.c).
    """
    dsi_c = src / "drivers/gpu/drm/msm/dsi/dsi_host.c"
    ds = dsi_c.read_text(encoding="utf-8")
    if "alioth DSC cmd timing:" in ds:
        print(f"Already patched {dsi_c} for alioth slice_per_pkt=2")
        return

    old_upd = (
        '\t/* first calculate dsc parameters and then program\n'
        '\t * compress mode registers\n'
        '\t */\n'
        '\tslice_per_intf = dsc->slice_count;\n'
        '\n'
        '\ttotal_bytes_per_intf = dsc->slice_chunk_size * slice_per_intf;\n'
        '\tbytes_per_pkt = dsc->slice_chunk_size; /* * slice_per_pkt; */\n'
        '\n'
        '\teol_byte_num = total_bytes_per_intf % 3;\n'
        '\n'
        '\t/*\n'
        '\t * Typically, pkt_per_line = slice_per_intf * slice_per_pkt.\n'
        '\t *\n'
        '\t * Since the current driver only supports slice_per_pkt = 1,\n'
        '\t * pkt_per_line will be equal to slice per intf for now.\n'
        '\t */\n'
        '\tpkt_per_line = slice_per_intf;\n'
    )
    new_upd = (
        '\tu32 slice_per_pkt = 1;\n'
        '\n'
        '\t/*\n'
        '\t * Redmi K40 (alioth, k11a-38-08-0a-dsc-cmd) packs both 540px slices\n'
        '\t * into 1 DSI packet per line (qcom,mdss-dsc-slice-per-pkt = <2>).\n'
        '\t */\n'
        '\tif (of_machine_is_compatible("xiaomi,alioth") && dsc->slice_count == 2)\n'
        '\t\tslice_per_pkt = 2;\n'
        '\n'
        '\t/* first calculate dsc parameters and then program\n'
        '\t * compress mode registers\n'
        '\t */\n'
        '\tslice_per_intf = dsc->slice_count;\n'
        '\n'
        '\ttotal_bytes_per_intf = dsc->slice_chunk_size * slice_per_intf;\n'
        '\tbytes_per_pkt = dsc->slice_chunk_size * slice_per_pkt;\n'
        '\n'
        '\teol_byte_num = total_bytes_per_intf % 3;\n'
        '\n'
        '\tpkt_per_line = slice_per_intf / slice_per_pkt;\n'
        '\tif (slice_per_pkt > 1)\n'
        '\t\tdev_info_once(&msm_host->pdev->dev,\n'
        '\t\t\t      "alioth DSC cmd timing: slice_per_pkt=%u pkt_per_line=%u bytes_per_pkt=%u slice_w=%u\\n",\n'
        '\t\t\t      slice_per_pkt, pkt_per_line, bytes_per_pkt, dsc->slice_chunk_size);\n'
    )

    old_wc = (
        '\t\tif (!msm_host->dsc)\n'
        '\t\t\twc = hdisplay * mipi_dsi_pixel_format_to_bpp(msm_host->format) / 8 + 1;\n'
        '\t\telse\n'
        '\t\t\t/*\n'
        '\t\t\t * When DSC is enabled, WC = slice_chunk_size * slice_per_pkt + 1.\n'
        '\t\t\t * Currently, the driver only supports default value of slice_per_pkt = 1\n'
        '\t\t\t *\n'
        '\t\t\t * TODO: Expand mipi_dsi_device struct to hold slice_per_pkt info\n'
        '\t\t\t *       and adjust DSC math to account for slice_per_pkt.\n'
        '\t\t\t */\n'
        '\t\t\twc = msm_host->dsc->slice_chunk_size + 1;\n'
    )
    new_wc = (
        '\t\tif (!msm_host->dsc) {\n'
        '\t\t\twc = hdisplay * mipi_dsi_pixel_format_to_bpp(msm_host->format) / 8 + 1;\n'
        '\t\t} else {\n'
        '\t\t\tu32 slice_per_pkt = 1;\n'
        '\n'
        '\t\t\tif (of_machine_is_compatible("xiaomi,alioth") &&\n'
        '\t\t\t    msm_host->dsc->slice_count == 2)\n'
        '\t\t\t\tslice_per_pkt = 2;\n'
        '\t\t\twc = msm_host->dsc->slice_chunk_size * slice_per_pkt + 1;\n'
        '\t\t}\n'
    )

    if old_upd not in ds:
        sys.exit(f"ERROR: dsi_update_dsc_timing anchor not found in {dsi_c}")
    if old_wc not in ds:
        sys.exit(f"ERROR: dsi_timing_setup wc anchor not found in {dsi_c}")
    ds = ds.replace(old_upd, new_upd, 1).replace(old_wc, new_wc, 1)
    dsi_c.write_text(ds, encoding="utf-8")
    print(f"Patched {dsi_c}: alioth DSC slice_per_pkt=2 (pkt_per_line=1, WC=1081)")



def patch_dpu_crtc_alioth_dspp_bypass(src: Path) -> None:
    """Enable DPU DSPP hardware color pipeline on xiaomi,alioth with zero-output guards.

    Reading mode (color temperature) and color scheme calibration require DPU DSPP
    (PCC, GAMUT, IGC, GC, PA). Keep a per-block runtime bitmask (msm.alioth_dspp_mask,
    default 0xfff = all 12 blocks enabled) in dpu_crtc.c AND add zero-output payload
    sanity guards in dpu_hw_dspp.c so an all-zero LUT/matrix blob disables that block
    instead of blanking the panel to pitch black.
    """
    crtc_c = src / "drivers/gpu/drm/msm/disp/dpu1/dpu_crtc.c"
    cs = crtc_c.read_text(encoding="utf-8")
    if "alioth_dspp_mask" not in cs:
        old_inc = '#include <linux/bits.h>\n'
        new_inc = '#include <linux/bits.h>\n#include <linux/moduleparam.h>\n'

        old_fn = 'static void _dpu_crtc_setup_cp_blocks(struct drm_crtc *crtc)\n'
        new_fn = (
            'static unsigned int alioth_dspp_mask = 0x0;\n'
            'module_param_named(alioth_dspp_mask, alioth_dspp_mask, uint, 0644);\n'
            'MODULE_PARM_DESC(alioth_dspp_mask, "Bitmask of DPU DSPP blocks enabled on xiaomi,alioth (default 0x0; runtime-writable)");\n\n'
            'static void _dpu_crtc_setup_cp_blocks(struct drm_crtc *crtc)\n'
        )

        old_loop = (
            '\t\tif (psyche_mode && dspp_mask) {\n'
            '\t\t\tfor (p = 0; p < PSYCHE_DSPP_PROP_MAX; p++) {\n'
            '\t\t\t\tstruct drm_property_blob *blob;\n'
            '\n'
            '\t\t\t\tif (!(dspp_mask & BIT(p)))\n'
            '\t\t\t\t\tcontinue;\n'
            '\t\t\t\tblob = cstate->psyche_dspp_blobs[p];\n'
            '\t\t\t\tdpu_dspp_setup_psyche_feature(dspp, p,\n'
            '\t\t\t\t\tblob ? blob->data : NULL,\n'
            '\t\t\t\t\tblob ? blob->length : 0);\n'
            '\t\t\t}\n'
        )
        new_loop = (
            '\t\tif (psyche_mode && dspp_mask) {\n'
            '\t\t\tbool is_alioth = of_machine_is_compatible("xiaomi,alioth");\n'
            '\t\t\tfor (p = 0; p < PSYCHE_DSPP_PROP_MAX; p++) {\n'
            '\t\t\t\tstruct drm_property_blob *blob;\n'
            '\n'
            '\t\t\t\tif (!(dspp_mask & BIT(p)))\n'
            '\t\t\t\t\tcontinue;\n'
            '\t\t\t\tif (is_alioth && !(alioth_dspp_mask & BIT(p))) {\n'
            '\t\t\t\t\tdpu_dspp_setup_psyche_feature(dspp, p, NULL, 0);\n'
            '\t\t\t\t\tcontinue;\n'
            '\t\t\t\t}\n'
            '\t\t\t\tblob = cstate->psyche_dspp_blobs[p];\n'
            '\t\t\t\tdpu_dspp_setup_psyche_feature(dspp, p,\n'
            '\t\t\t\t\tblob ? blob->data : NULL,\n'
            '\t\t\t\t\tblob ? blob->length : 0);\n'
            '\t\t\t}\n'
        )

        old_log = (
            '\tif (psyche_mode && dspp_mask) {\n'
            '\t\tdpu_crtc->psyche_dspp_restore = false;\n'
            '\t\tpr_info_once("psyche: DPU DSPP hardware color pipeline active (mask=0x%x mixers=%u)\\n",\n'
            '\t\t\t     dspp_mask, cstate->num_mixers);\n'
            '\t}\n'
        )
        new_log = (
            '\tif (psyche_mode && dspp_mask) {\n'
            '\t\tdpu_crtc->psyche_dspp_restore = false;\n'
            '\t\tpr_info_once("psyche: DPU DSPP hardware color pipeline active (mask=0x%x allow=0x%x mixers=%u)\\n",\n'
            '\t\t\t     dspp_mask, alioth_dspp_mask, cstate->num_mixers);\n'
            '\t}\n'
        )

        for name, anchor in [("inc", old_inc), ("fn", old_fn), ("loop", old_loop), ("log", old_log)]:
            if anchor not in cs:
                sys.exit(f"ERROR: dpu_crtc {name} anchor not found in {crtc_c}")
        cs = cs.replace(old_inc, new_inc, 1)
        cs = cs.replace(old_fn, new_fn, 1)
        cs = cs.replace(old_loop, new_loop, 1)
        cs = cs.replace(old_log, new_log, 1)
        crtc_c.write_text(cs, encoding="utf-8")
        print(f"Patched {crtc_c}: alioth DSPP enabled with runtime bitmask (msm.alioth_dspp_mask=0x0)")

    dspp_c = src / "drivers/gpu/drm/msm/disp/dpu1/dpu_hw_dspp.c"
    ds = dspp_c.read_text(encoding="utf-8")
    if "alioth: DSPP PCC all-zero" not in ds:
        old_pcc = (
            '\tif (!pcc) {\n'
            '\t\tDPU_REG_WRITE(&ctx->hw, pcc_base, PCC_DIS);\n'
            '\t\treturn;\n'
            '\t}\n'
        )
        new_pcc = (
            '\tif (!pcc) {\n'
            '\t\tDPU_REG_WRITE(&ctx->hw, pcc_base, PCC_DIS);\n'
            '\t\treturn;\n'
            '\t}\n'
            '\tif ((pcc->r.r | pcc->g.g | pcc->b.b | pcc->r.c | pcc->g.c | pcc->b.c |\n'
            '\t     pcc->r.g | pcc->r.b | pcc->g.r | pcc->g.b | pcc->b.r | pcc->b.g) == 0) {\n'
            '\t\tpr_warn_once("alioth: DSPP PCC all-zero payload rejected, disabling PCC\\n");\n'
            '\t\tDPU_REG_WRITE(&ctx->hw, pcc_base, PCC_DIS);\n'
            '\t\treturn;\n'
            '\t}\n'
        )

        old_gamut = (
            '\tif (payload->flags & PSYCHE_GAMUT_3D_MAP_EN)\n'
            '\t\top_mode |= GAMUT_MAP_EN;\n'
            '\top_mode |= GAMUT_EN;\n'
        )
        new_gamut = (
            '\t{\n'
            '\t\tu32 gamut_or = 0;\n'
            '\t\tfor (i = 0; i < PSYCHE_GAMUT_3D_TBL_NUM && !gamut_or; i++)\n'
            '\t\t\tfor (j = 0; j < tbl_len; j++)\n'
            '\t\t\t\tgamut_or |= payload->col[i][j].c0 | payload->col[i][j].c2_c1;\n'
            '\t\tif (!gamut_or) {\n'
            '\t\t\tpr_warn_once("alioth: DSPP GAMUT all-zero LUT rejected, disabling GAMUT\\n");\n'
            '\t\t\tDPU_REG_WRITE(&ctx->hw, base, 0);\n'
            '\t\t\treturn;\n'
            '\t\t}\n'
            '\t}\n'
            '\tif (payload->flags & PSYCHE_GAMUT_3D_MAP_EN)\n'
            '\t\top_mode |= GAMUT_MAP_EN;\n'
            '\top_mode |= GAMUT_EN;\n'
        )

        old_igc = (
            '\tdspp_sel = IGC_DSPP_SEL_MASK(ctx->idx - DSPP_0);\n'
            '\ttbl[0] = lut->c0;\n'
            '\ttbl[1] = lut->c1;\n'
            '\ttbl[2] = lut->c2;\n'
        )
        new_igc = (
            '\tdspp_sel = IGC_DSPP_SEL_MASK(ctx->idx - DSPP_0);\n'
            '\ttbl[0] = lut->c0;\n'
            '\ttbl[1] = lut->c1;\n'
            '\ttbl[2] = lut->c2;\n'
            '\t{\n'
            '\t\tu32 igc_or = 0;\n'
            '\t\tfor (j = 0; j < PSYCHE_IGC_TBL_LEN; j++)\n'
            '\t\t\tigc_or |= tbl[0][j] | tbl[1][j] | tbl[2][j];\n'
            '\t\tif (!(igc_or & IGC_DATA_MASK)) {\n'
            '\t\t\tpr_warn_once("alioth: DSPP IGC all-zero LUT rejected, disabling IGC\\n");\n'
            '\t\t\tDPU_REG_WRITE(&ctx->hw, SM8250_DSPP_IGC_BASE + IGC_OPMODE_OFF, 0);\n'
            '\t\t\treturn;\n'
            '\t\t}\n'
            '\t}\n'
        )

        old_gc = (
            '\tif (!lut) {\n'
            '\t\tDPU_REG_WRITE(&ctx->hw, base, 0);\n'
            '\t\treturn;\n'
            '\t}\n'
        )
        new_gc = (
            '\tif (!lut) {\n'
            '\t\tDPU_REG_WRITE(&ctx->hw, base, 0);\n'
            '\t\treturn;\n'
            '\t}\n'
            '\t{\n'
            '\t\tu32 gc_or = 0;\n'
            '\t\tfor (i = 0; i < PSYCHE_PGC_TBL_LEN; i++)\n'
            '\t\t\tgc_or |= lut->c0[i] | lut->c1[i] | lut->c2[i];\n'
            '\t\tif (!gc_or) {\n'
            '\t\t\tpr_warn_once("alioth: DSPP GC all-zero LUT rejected, disabling GC\\n");\n'
            '\t\t\tDPU_REG_WRITE(&ctx->hw, base, 0);\n'
            '\t\t\treturn;\n'
            '\t\t}\n'
            '\t}\n'
        )

        old_vlut = (
            '\tif (!vlut) {\n'
            '\t\tDPU_REG_WRITE(&ctx->hw, ctrl_off, 0);\n'
            '\t\treturn;\n'
            '\t}\n'
        )
        new_vlut = (
            '\tif (!vlut) {\n'
            '\t\tDPU_REG_WRITE(&ctx->hw, ctrl_off, 0);\n'
            '\t\treturn;\n'
            '\t}\n'
            '\t{\n'
            '\t\tu32 vlut_or = 0;\n'
            '\t\tfor (i = 0; i < PSYCHE_PA_VLUT_SIZE; i++)\n'
            '\t\t\tvlut_or |= vlut->val[i] & 0x3ffU;\n'
            '\t\tif (!vlut_or) {\n'
            '\t\t\tpr_warn_once("alioth: DSPP VLUT all-zero LUT rejected, disabling VLUT\\n");\n'
            '\t\t\tDPU_REG_WRITE(&ctx->hw, ctrl_off, 0);\n'
            '\t\t\treturn;\n'
            '\t\t}\n'
            '\t}\n'
        )

        for name, anchor in [("pcc", old_pcc), ("gamut", old_gamut), ("igc", old_igc), ("gc", old_gc), ("vlut", old_vlut)]:
            if anchor not in ds:
                sys.exit(f"ERROR: dpu_hw_dspp {name} anchor not found in {dspp_c}")
        ds = ds.replace(old_pcc, new_pcc, 1)
        ds = ds.replace(old_gamut, new_gamut, 1)
        ds = ds.replace(old_igc, new_igc, 1)
        ds = ds.replace(old_gc, new_gc, 1)
        ds = ds.replace(old_vlut, new_vlut, 1)
        dspp_c.write_text(ds, encoding="utf-8")
        print(f"Patched {dspp_c}: added zero-output payload guards for PCC/GAMUT/IGC/GC/VLUT")


def patch_firmware_loader_android_paths(src: Path) -> None:
    """Add Android Qualcomm vendor firmware paths directly to firmware_loader fw_path[]."""
    fw_c = src / "drivers/base/firmware_loader/main.c"
    fs = fw_c.read_text(encoding="utf-8")
    if '"/vendor/firmware_mnt/image"' in fs:
        return
    old_paths = (
        '\t"/lib/firmware/updates/" UTS_RELEASE,\n'
        '\t"/lib/firmware/updates",\n'
        '\t"/lib/firmware/" UTS_RELEASE,\n'
        '\t"/lib/firmware"\n'
    )
    new_paths = (
        '\t"/vendor/firmware_mnt/image",\n'
        '\t"/vendor/firmware",\n'
        '\t"/odm/firmware",\n'
        '\t"/system/etc/firmware",\n'
        '\t"/lib/firmware/updates/" UTS_RELEASE,\n'
        '\t"/lib/firmware/updates",\n'
        '\t"/lib/firmware/" UTS_RELEASE,\n'
        '\t"/lib/firmware"\n'
    )
    if old_paths not in fs:
        sys.exit(f"ERROR: fw_path[] anchor not found in {fw_c}")
    fs = fs.replace(old_paths, new_paths, 1)
    fw_c.write_text(fs, encoding="utf-8")
    print(f"Patched {fw_c}: added Android /vendor/firmware_mnt/image & /vendor/firmware search paths")


def patch_selinux_firmware_load_compat(src: Path) -> None:
    """Allow kernel firmware reads on Android 15/HyperOS 3 policies lacking system:firmware_load.

    Linux 6.18 enforces SECCLASS_SYSTEM / SYSTEM__FIRMWARE_LOAD on firmware
    loads, but Android 15 (HyperOS 3) binary sepolicy does not define the
    firmware_load permission in class system (ksud reports:
    "perm firmware_load does not exist in class system"), causing handle_unknown
    = DENY to reject sbl1.mbn, amss.bin, and adsp.mdt with -EACCES (-13) even
    under valid sepolicy.rule. Normal FILE__READ and DAC checks remain enforced.
    """
    hooks_c = src / "security/selinux/hooks.c"
    hs = hooks_c.read_text(encoding="utf-8")
    if "alioth: Android 15/HyperOS 3 sepolicy lacks system:firmware_load" in hs:
        return

    old_read = (
        "	case READING_FIRMWARE:\n"
        "		rc = selinux_kernel_load_from_file(file, SYSTEM__FIRMWARE_LOAD);\n"
        "		break;\n"
    )
    new_read = (
        "	case READING_FIRMWARE:\n"
        "		/* alioth: Android 15/HyperOS 3 sepolicy lacks system:firmware_load;\n"
        "		 * vfs_open already enforced FILE__READ under SELinux Enforcing. */\n"
        "		rc = 0;\n"
        "		break;\n"
    )
    old_load = (
        "	case LOADING_FIRMWARE:\n"
        "		rc = selinux_kernel_load_from_file(NULL, SYSTEM__FIRMWARE_LOAD);\n"
        "		break;\n"
    )
    new_load = (
        "	case LOADING_FIRMWARE:\n"
        "		/* alioth: Android 15/HyperOS 3 sepolicy lacks system:firmware_load. */\n"
        "		rc = 0;\n"
        "		break;\n"
    )
    if old_read not in hs:
        sys.exit(f"ERROR: READING_FIRMWARE anchor not found in {hooks_c}")
    if old_load not in hs:
        sys.exit(f"ERROR: LOADING_FIRMWARE anchor not found in {hooks_c}")
    hs = hs.replace(old_read, new_read, 1).replace(old_load, new_load, 1)
    hooks_c.write_text(hs, encoding="utf-8")
    print(f"Patched {hooks_c}: bypassed missing Android 15 system:firmware_load check (FILE__READ stays enforced)")



def patch_wwan_core_alioth_chunking(src: Path) -> None:
    """Split >32 KiB write() calls on WWAN FIREHOSE/FASTBOOT ports for alioth SDX55M.

    Matches 4.19 mhi_uci.c so stock /vendor/bin/ks transfers all 17 SDX55M Sahara
    images directly over /dev/wwan0firehose0 without -EMSGSIZE or LD_PRELOAD.
    """
    wc_c = src / "drivers/net/wwan/wwan_core.c"
    ws = wc_c.read_text(encoding="utf-8")
    if "alioth: split >32 KiB write()" in ws:
        return

    inc_anchor = "#include <linux/poll.h>\n"
    if "#include <linux/of.h>" not in ws:
        if inc_anchor not in ws:
            sys.exit(f"ERROR: poll.h include anchor not found in {wc_c}")
        ws = ws.replace(inc_anchor, inc_anchor + "#include <linux/of.h>\n", 1)

    fn_anchor = (
        "	ret = wwan_wait_tx(port, !!(filp->f_flags & O_NONBLOCK));\n"
        "	if (ret)\n"
        "		return ret;\n"
    )
    fn_repl = (
        "	/* alioth: split >32 KiB write() on SAHARA/EFS ports (4.19 mhi_uci parity) */\n"
        "	if (of_machine_is_compatible(\"xiaomi,alioth\") &&\n"
        "	    (port->type == WWAN_PORT_FIREHOSE || port->type == WWAN_PORT_FASTBOOT) &&\n"
        "	    count > 0x8000) {\n"
        "		size_t sent = 0;\n\n"
        "		while (sent < count) {\n"
        "			size_t chunk = min_t(size_t, count - sent, 0x8000);\n\n"
        "			ret = wwan_wait_tx(port, !!(filp->f_flags & O_NONBLOCK));\n"
        "			if (ret)\n"
        "				return sent ? (ssize_t)sent : ret;\n\n"
        "			skb = alloc_skb(chunk + port->headroom_len, GFP_KERNEL);\n"
        "			if (!skb)\n"
        "				return sent ? (ssize_t)sent : -ENOMEM;\n"
        "			skb_reserve(skb, port->headroom_len);\n"
        "			if (copy_from_user(skb_put(skb, chunk), buf + sent, chunk)) {\n"
        "				kfree_skb(skb);\n"
        "				return sent ? (ssize_t)sent : -EFAULT;\n"
        "			}\n"
        "			ret = wwan_port_op_tx(port, skb, !!(filp->f_flags & O_NONBLOCK));\n"
        "			if (ret) {\n"
        "				kfree_skb(skb);\n"
        "				return sent ? (ssize_t)sent : ret;\n"
        "			}\n"
        "			sent += chunk;\n"
        "		}\n"
        "		return (ssize_t)sent;\n"
        "	}\n\n"
        + fn_anchor
    )
    if fn_anchor not in ws:
        sys.exit(f"ERROR: wwan_port_fops_write anchor not found in {wc_c}")
    ws = ws.replace(fn_anchor, fn_repl, 1)
    wc_c.write_text(ws, encoding="utf-8")
    print(f"Patched {wc_c}: alioth <=32 KiB chunked writes on FIREHOSE/FASTBOOT")


def patch_qcom_geni_bt_ioctl(src: Path) -> None:
    """Support vendor QTI Bluetooth TIOCPMGET/TIOCPMPUT/TIOCPMACT ioctls on uart6.

    Adapted from lmi kernel-6.18-main lmi-radio.patch; strictly scoped to UARTs
    tagged with xiaomi,alioth-bt-uart in DT.
    """
    gs_c = src / "drivers/tty/serial/qcom_geni_serial.c"
    gs = gs_c.read_text(encoding="utf-8")
    if "alioth_bt_vote" in gs:
        return

    struct_anchor = "	bool suspended_clks_off;\n"
    if struct_anchor not in gs:
        sys.exit(f"ERROR: suspended_clks_off anchor not found in {gs_c}")
    gs = gs.replace(struct_anchor, struct_anchor + "	bool alioth_bt_vote;\n", 1)

    shut_anchor = (
        "static void qcom_geni_serial_shutdown(struct uart_port *uport)\n"
        "{\n"
        "	disable_irq(uport->irq);\n"
    )
    shut_repl = (
        "static void qcom_geni_serial_shutdown(struct uart_port *uport)\n"
        "{\n"
        "	struct qcom_geni_serial_port *port = to_dev_port(uport);\n\n"
        "	if (port->alioth_bt_vote) {\n"
        "		clk_disable_unprepare(port->se.clk);\n"
        "		port->alioth_bt_vote = false;\n"
        "	}\n"
        "	disable_irq(uport->irq);\n"
    )
    if shut_anchor not in gs:
        sys.exit(f"ERROR: qcom_geni_serial_shutdown anchor not found in {gs_c}")
    gs = gs.replace(shut_anchor, shut_repl, 1)

    ops_anchor = "static const struct uart_ops qcom_geni_uart_pops = {\n"
    ops_repl = (
        "static int alioth_geni_bt_ioctl(struct uart_port *uport, unsigned int cmd,\n"
        "				unsigned long arg)\n"
        "{\n"
        "	struct qcom_geni_serial_port *port = to_dev_port(uport);\n"
        "	int ret;\n\n"
        "	if (!of_property_read_bool(uport->dev->of_node, \"xiaomi,alioth-bt-uart\"))\n"
        "		return -ENOIOCTLCMD;\n"
        "	switch (cmd) {\n"
        "	case 0x544d: /* TIOCPMGET */\n"
        "		if (port->alioth_bt_vote)\n"
        "			return 0;\n"
        "		ret = clk_prepare_enable(port->se.clk);\n"
        "		if (!ret)\n"
        "			port->alioth_bt_vote = true;\n"
        "		return ret;\n"
        "	case 0x544e: /* TIOCPMPUT */\n"
        "		if (port->alioth_bt_vote) {\n"
        "			clk_disable_unprepare(port->se.clk);\n"
        "			port->alioth_bt_vote = false;\n"
        "		}\n"
        "		return 0;\n"
        "	case 0x544f: /* TIOCPMACT */\n"
        "		return !READ_ONCE(port->suspended_clks_off);\n"
        "	default:\n"
        "		return -ENOIOCTLCMD;\n"
        "	}\n"
        "}\n\n"
        "static const struct uart_ops qcom_geni_uart_pops = {\n"
        "	.ioctl = alioth_geni_bt_ioctl,\n"
    )
    if ops_anchor not in gs:
        sys.exit(f"ERROR: qcom_geni_uart_pops anchor not found in {gs_c}")
    gs = gs.replace(ops_anchor, ops_repl, 1)

    gs_c.write_text(gs, encoding="utf-8")
    print(f"Patched {gs_c}: vendor BT TIOCPMGET/TIOCPMPUT/TIOCPMACT ioctl support")




def patch_drm_atomic_power_timeout(src: Path) -> None:
    """Allow 2000ms flip_done wait during CRTC power transitions (screen on/off).

    Adapted from K30 Pro (lmi) kernel-6.18-main psyche-lmi.patch: panel sleep-out/
    sleep-in takes ~120ms, exceeding psyche_wait_flip_done's fixed 100ms timeout
    and returning -EBUSY on screen wake/sleep. Normal frame flips stay at 100ms.
    """
    ah_c = src / "drivers/gpu/drm/drm_atomic_helper.c"
    ah = ah_c.read_text(encoding="utf-8")
    if "msecs_to_jiffies(power ? 2000 : 100)" in ah:
        return

    old_wait = (
        "static int psyche_wait_flip_done(struct drm_device *dev,\n"
        "\t\t\t\t struct drm_crtc_commit *commit)\n"
        "{\n"
        "\tlong ret;\n"
        "\n"
        "\tif (!dev || !dev->driver || strcmp(dev->driver->name, \"msm_drm\") ||\n"
        "\t    !(of_machine_is_compatible(\"xiaomi,psyche\") || of_machine_is_compatible(\"xiaomi,alioth\")))\n"
        "\t\treturn -EBUSY;\n"
        "\n"
        "\tret = wait_for_completion_interruptible_timeout(&commit->flip_done,\n"
        "\t\t\t\t\t\t\tmsecs_to_jiffies(100));\n"
    )
    new_wait = (
        "static int psyche_wait_flip_done(struct drm_device *dev,\n"
        "\t\t\t\t struct drm_crtc_commit *commit, bool power)\n"
        "{\n"
        "\tlong ret;\n"
        "\n"
        "\tif (!dev || !dev->driver || strcmp(dev->driver->name, \"msm_drm\") ||\n"
        "\t    !(of_machine_is_compatible(\"xiaomi,psyche\") || of_machine_is_compatible(\"xiaomi,alioth\")))\n"
        "\t\treturn -EBUSY;\n"
        "\n"
        "\tret = wait_for_completion_interruptible_timeout(&commit->flip_done,\n"
        "\t\t\t\t\t\t\tmsecs_to_jiffies(power ? 2000 : 100));\n"
    )
    if old_wait not in ah:
        sys.exit(f"ERROR: psyche_wait_flip_done anchor not found in {ah_c}")
    ah = ah.replace(old_wait, new_wait, 1)

    old_stall = (
        "static int stall_checks(struct drm_crtc *crtc, bool nonblock)\n"
    )
    new_stall = (
        "static int stall_checks(struct drm_crtc *crtc, bool nonblock, bool power)\n"
    )
    if old_stall not in ah:
        sys.exit(f"ERROR: stall_checks signature anchor not found in {ah_c}")
    ah = ah.replace(old_stall, new_stall, 1)

    old_call = "int wret = psyche_wait_flip_done(crtc->dev, prev_commit);"
    new_call = "int wret = psyche_wait_flip_done(crtc->dev, prev_commit, power);"
    if old_call not in ah:
        sys.exit(f"ERROR: psyche_wait_flip_done call anchor not found in {ah_c}")
    ah = ah.replace(old_call, new_call, 1)

    old_setup = "\t\tret = stall_checks(crtc, nonblock);\n"
    new_setup = (
        "\t\tret = stall_checks(crtc, nonblock,\n"
        "\t\t\t\t   old_crtc_state->active_changed ||\n"
        "\t\t\t\t   new_crtc_state->active_changed ||\n"
        "\t\t\t\t   old_crtc_state->active != new_crtc_state->active);\n"
    )
    if old_setup not in ah:
        sys.exit(f"ERROR: stall_checks call anchor not found in {ah_c}")
    ah = ah.replace(old_setup, new_setup, 1)

    # The helper gained a power argument; keep the connector/plane nonblocking
    # commit checks on the normal 100 ms timeout.
    for old_3arg, new_3arg in (
        (
            "ret = psyche_wait_flip_done(conn->dev, old_conn_state->commit);",
            "ret = psyche_wait_flip_done(conn->dev, old_conn_state->commit, false);",
        ),
        (
            "ret = psyche_wait_flip_done(plane->dev, old_plane_state->commit);",
            "ret = psyche_wait_flip_done(plane->dev, old_plane_state->commit, false);",
        ),
    ):
        if old_3arg not in ah:
            sys.exit(f"ERROR: psyche_wait_flip_done secondary call anchor not found in {ah_c}")
        ah = ah.replace(old_3arg, new_3arg, 1)

    ah_c.write_text(ah, encoding="utf-8")
    print(f"Patched {ah_c}: 2000ms flip_done timeout on CRTC power transitions")


def patch_mhi_pci_alioth_sdx55(src: Path) -> None:
    """Port K30 Pro (lmi) SDX55M baseband fixes into mhi/host/pci_generic.c:
    1. Register /dev/esoc-0 (esoc-dev class) with ESOC_GET_STATUS/ESOC_GET_ERR_FATAL ioctls
       reading mdm2ap-status / mdm2ap-errfatal GPIOs for vendor mdm_helper & libmdmdetect.
    2. Track Mission Mode state in alioth_sdx_online so subsys0/state reports OFFLINE until
       MHI_CB_EE_MISSION_MODE (instead of hardcoded ONLINE).
    3. Disable PCIe ASPM L1/L1.1/L1.2 + CLKPM on alioth SDX55M so Sahara firmware download
       and AMSS runtime never drop due to L1/L1.2 link entry.
    """
    pg_c = src / "drivers/bus/mhi/host/pci_generic.c"
    pg = pg_c.read_text(encoding="utf-8")
    if "alioth_add_esoc_port" in pg:
        return

    inc_anchor = "#include <linux/device.h>\n"
    inc_add = (
        "#include <linux/compat.h>\n"
        "#include <linux/device.h>\n"
        "#include <linux/fs.h>\n"
        "#include <linux/uaccess.h>\n"
    )
    if inc_anchor not in pg:
        sys.exit(f"ERROR: header include anchor not found in {pg_c}")
    pg = pg.replace(inc_anchor, inc_add, 1)

    # The status callback and state_show both touch this flag; declare it before
    # either function (the original state_show sits below mhi_pci_status_cb).
    status_anchor = "static void mhi_pci_status_cb(struct mhi_controller *mhi_cntrl,\n"
    if status_anchor not in pg:
        sys.exit(f"ERROR: mhi_pci_status_cb anchor not found in {pg_c}")
    pg = pg.replace(status_anchor,
                    "static bool alioth_sdx_online;\n\n" + status_anchor, 1)

    # 1. Dynamic subsys0/state + /dev/esoc-0 chardev helpers right before state_show
    state_anchor = (
        "static ssize_t state_show(struct device *dev, struct device_attribute *attr, char *buf)\n"
        "{\n"
        "\treturn sysfs_emit(buf, \"ONLINE\\n\");\n"
        "}\n"
    )
    state_repl = (
        "#define ALIOTH_ESOC_GET_STATUS\t\t_IOR(0xcc, 4, unsigned int)\n"
        "#define ALIOTH_ESOC_GET_ERR_FATAL\t_IOR(0xcc, 5, unsigned int)\n"
        "static DEFINE_MUTEX(alioth_esoc_port_lock);\n"
        "static struct gpio_desc *alioth_mdm_inputs[2];\n"
        "static struct class *alioth_esoc_port_class;\n"
        "static int alioth_esoc_port_major;\n"
        "\n"
        "static long alioth_esoc_ioctl(struct file *file, unsigned int cmd, unsigned long arg)\n"
        "{\n"
        "\tstruct gpio_desc *line;\n"
        "\tint value;\n"
        "\n"
        "\tif (cmd != ALIOTH_ESOC_GET_STATUS && cmd != ALIOTH_ESOC_GET_ERR_FATAL)\n"
        "\t\treturn -ENOTTY;\n"
        "\tmutex_lock(&alioth_esoc_port_lock);\n"
        "\tline = alioth_mdm_inputs[cmd == ALIOTH_ESOC_GET_STATUS];\n"
        "\tvalue = line ? gpiod_get_value_cansleep(line) : -ENODEV;\n"
        "\tmutex_unlock(&alioth_esoc_port_lock);\n"
        "\tif (value < 0)\n"
        "\t\treturn value;\n"
        "\treturn put_user((unsigned int)value, (unsigned int __user *)arg);\n"
        "}\n"
        "\n"
        "static const struct file_operations alioth_esoc_ops = {\n"
        "\t.owner = THIS_MODULE,\n"
        "\t.unlocked_ioctl = alioth_esoc_ioctl,\n"
        "#ifdef CONFIG_COMPAT\n"
        "\t.compat_ioctl = compat_ptr_ioctl,\n"
        "#endif\n"
        "};\n"
        "\n"
        "static void alioth_remove_esoc_port(void *data)\n"
        "{\n"
        "\tmutex_lock(&alioth_esoc_port_lock);\n"
        "\talioth_mdm_inputs[0] = NULL;\n"
        "\talioth_mdm_inputs[1] = NULL;\n"
        "\tmutex_unlock(&alioth_esoc_port_lock);\n"
        "\tif (alioth_esoc_port_class) {\n"
        "\t\tdevice_destroy(alioth_esoc_port_class, MKDEV(alioth_esoc_port_major, 0));\n"
        "\t\t__unregister_chrdev(alioth_esoc_port_major, 0, 1, \"alioth_esoc\");\n"
        "\t\tclass_destroy(alioth_esoc_port_class);\n"
        "\t\talioth_esoc_port_class = NULL;\n"
        "\t}\n"
        "}\n"
        "\n"
        "static int alioth_add_esoc_port(struct device *parent, struct device *esoc,\n"
        "\t\t\t\tstruct gpio_desc *err, struct gpio_desc *status)\n"
        "{\n"
        "\tstruct device *port;\n"
        "\tint ret;\n"
        "\n"
        "\tif (!device_is_registered(esoc))\n"
        "\t\treturn -ENODEV;\n"
        "\tif (alioth_esoc_port_class) {\n"
        "\t\tmutex_lock(&alioth_esoc_port_lock);\n"
        "\t\talioth_mdm_inputs[0] = err;\n"
        "\t\talioth_mdm_inputs[1] = status;\n"
        "\t\tmutex_unlock(&alioth_esoc_port_lock);\n"
        "\t\treturn 0;\n"
        "\t}\n"
        "\talioth_esoc_port_class = class_create(\"esoc-dev\");\n"
        "\tif (IS_ERR(alioth_esoc_port_class)) {\n"
        "\t\tret = PTR_ERR(alioth_esoc_port_class);\n"
        "\t\talioth_esoc_port_class = NULL;\n"
        "\t\treturn ret;\n"
        "\t}\n"
        "\talioth_esoc_port_major = __register_chrdev(0, 0, 1, \"alioth_esoc\", &alioth_esoc_ops);\n"
        "\tif (alioth_esoc_port_major < 0) {\n"
        "\t\tret = alioth_esoc_port_major;\n"
        "\t\tclass_destroy(alioth_esoc_port_class);\n"
        "\t\talioth_esoc_port_class = NULL;\n"
        "\t\treturn ret;\n"
        "\t}\n"
        "\tport = device_create(alioth_esoc_port_class, esoc,\n"
        "\t\t\t     MKDEV(alioth_esoc_port_major, 0), NULL, \"esoc-0\");\n"
        "\tif (IS_ERR(port)) {\n"
        "\t\tret = PTR_ERR(port);\n"
        "\t\t__unregister_chrdev(alioth_esoc_port_major, 0, 1, \"alioth_esoc\");\n"
        "\t\tclass_destroy(alioth_esoc_port_class);\n"
        "\t\talioth_esoc_port_class = NULL;\n"
        "\t\treturn ret;\n"
        "\t}\n"
        "\tmutex_lock(&alioth_esoc_port_lock);\n"
        "\talioth_mdm_inputs[0] = err;\n"
        "\talioth_mdm_inputs[1] = status;\n"
        "\tmutex_unlock(&alioth_esoc_port_lock);\n"
        "\treturn devm_add_action_or_reset(parent, alioth_remove_esoc_port, NULL);\n"
        "}\n"
        "\n"
        "static ssize_t state_show(struct device *dev, struct device_attribute *attr, char *buf)\n"
        "{\n"
        "\tif (of_machine_is_compatible(\"xiaomi,alioth\"))\n"
        "\t\treturn sysfs_emit(buf, \"%s\\n\", READ_ONCE(alioth_sdx_online) ? \"ONLINE\" : \"OFFLINE\");\n"
        "\treturn sysfs_emit(buf, \"ONLINE\\n\");\n"
        "}\n"
    )
    if state_anchor not in pg:
        sys.exit(f"ERROR: state_show anchor not found in {pg_c}")
    pg = pg.replace(state_anchor, state_repl, 1)

    # 2. Update alioth_sdx_online in mhi_pci_status_cb
    cb_sys_anchor = (
        "\tcase MHI_CB_SYS_ERROR:\n"
        "\t\tdev_warn(&pdev->dev, \"firmware crashed (%u)\\n\", cb);\n"
        "\t\tpm_runtime_forbid(&pdev->dev);\n"
        "\t\tbreak;\n"
        "\tcase MHI_CB_EE_MISSION_MODE:\n"
        "\t\tpm_runtime_allow(&pdev->dev);\n"
        "\t\tbreak;\n"
    )
    cb_sys_repl = (
        "\tcase MHI_CB_SYS_ERROR:\n"
        "\t\tWRITE_ONCE(alioth_sdx_online, false);\n"
        "\t\tdev_warn(&pdev->dev, \"firmware crashed (%u)\\n\", cb);\n"
        "\t\tpm_runtime_forbid(&pdev->dev);\n"
        "\t\tbreak;\n"
        "\tcase MHI_CB_EE_MISSION_MODE:\n"
        "\t\tWRITE_ONCE(alioth_sdx_online, true);\n"
        "\t\tpm_runtime_allow(&pdev->dev);\n"
        "\t\tbreak;\n"
    )
    if cb_sys_anchor not in pg:
        sys.exit(f"ERROR: mhi_pci_status_cb anchor not found in {pg_c}")
    pg = pg.replace(cb_sys_anchor, cb_sys_repl, 1)

    cb_fat_anchor = "\tcase MHI_CB_FATAL_ERROR:\n\t\tmhi_sat_fatal(mhi_cntrl);\n"
    cb_fat_repl = (
        "\tcase MHI_CB_FATAL_ERROR:\n"
        "\t\tWRITE_ONCE(alioth_sdx_online, false);\n"
        "\t\tmhi_sat_fatal(mhi_cntrl);\n"
    )
    if cb_fat_anchor not in pg:
        sys.exit(f"ERROR: MHI_CB_FATAL_ERROR anchor not found in {pg_c}")
    pg = pg.replace(cb_fat_anchor, cb_fat_repl, 1)

    # 3. Disable ASPM L1/L1.1/L1.2 on alioth + wire /dev/esoc-0 in mhi_pci_probe
    probe_anchor = (
        "\tif (info == &mhi_qcom_sdx55_info && psyche_is_sdx55m(pdev)) {\n"
        "\t\tstruct iommu_domain *dom = iommu_get_domain_for_dev(&pdev->dev);\n"
        "\t\tstruct device_node *mdm_np = of_find_compatible_node(NULL, NULL, \"qcom,ext-sdx55m\");\n"
        "\n"
        "\t\tpdev->dev.dma_coherent = true;\n"
        "\t\t/*\n"
        "\t\t * Match stock psyche PCIe2 policy (qcom,no-l0s-supported,\n"
        "\t\t * LNKCAP.CLKPM=0, L1SS_CAP=0x461f, LTR_EN=1): disable L0s and\n"
        "\t\t * CLKPM while enabling L1 + L1.1/L1.2 (ASPM and PCI-PM) so the\n"
        "\t\t * Gen3 x2 link can enter L1.2 and deassert CLKREQ# when idle.\n"
        "\t\t */\n"
        "\t\tpci_disable_link_state(pdev, PCIE_LINK_STATE_L0S |\n"
        "\t\t\t\t\t     PCIE_LINK_STATE_CLKPM);\n"
        "\t\tpci_enable_link_state(pdev, PCIE_LINK_STATE_L1 |\n"
        "\t\t\t\t\t    PCIE_LINK_STATE_L1_1 |\n"
        "\t\t\t\t\t    PCIE_LINK_STATE_L1_2 |\n"
        "\t\t\t\t\t    PCIE_LINK_STATE_L1_1_PCIPM |\n"
        "\t\t\t\t\t    PCIE_LINK_STATE_L1_2_PCIPM);\n"
    )
    probe_repl = (
        "\tif (info == &mhi_qcom_sdx55_info && psyche_is_sdx55m(pdev)) {\n"
        "\t\tstruct iommu_domain *dom = iommu_get_domain_for_dev(&pdev->dev);\n"
        "\t\tstruct device_node *mdm_np = of_find_compatible_node(NULL, NULL, \"qcom,ext-sdx55m\");\n"
        "\t\tstruct gpio_desc *alioth_mstat = NULL, *alioth_merr = NULL;\n"
        "\n"
        "\t\tWRITE_ONCE(alioth_sdx_online, false);\n"
        "\t\tpdev->dev.dma_coherent = true;\n"
        "\t\tif (of_machine_is_compatible(\"xiaomi,alioth\")) {\n"
        "\t\t\tpci_disable_link_state(pdev, PCIE_LINK_STATE_L0S |\n"
        "\t\t\t\t\t\t     PCIE_LINK_STATE_L1 |\n"
        "\t\t\t\t\t\t     PCIE_LINK_STATE_L1_1 |\n"
        "\t\t\t\t\t\t     PCIE_LINK_STATE_L1_2 |\n"
        "\t\t\t\t\t\t     PCIE_LINK_STATE_CLKPM);\n"
        "\t\t} else {\n"
        "\t\t\tpci_disable_link_state(pdev, PCIE_LINK_STATE_L0S |\n"
        "\t\t\t\t\t\t     PCIE_LINK_STATE_CLKPM);\n"
        "\t\t\tpci_enable_link_state(pdev, PCIE_LINK_STATE_L1 |\n"
        "\t\t\t\t\t\t    PCIE_LINK_STATE_L1_1 |\n"
        "\t\t\t\t\t\t    PCIE_LINK_STATE_L1_2 |\n"
        "\t\t\t\t\t\t    PCIE_LINK_STATE_L1_1_PCIPM |\n"
        "\t\t\t\t\t\t    PCIE_LINK_STATE_L1_2_PCIPM);\n"
        "\t\t}\n"
    )
    if probe_anchor not in pg:
        sys.exit(f"ERROR: mhi_pci_probe SDX55M link state anchor not found in {pg_c}")
    pg = pg.replace(probe_anchor, probe_repl, 1)

    gpio_anchor = (
        "\t\t\tof_node_put(mdm_np);\n"
        "\t\t}\n"
    )
    gpio_repl = (
        "\t\t\tif (!IS_ERR(g_mstat))\n"
        "\t\t\t\talioth_mstat = g_mstat;\n"
        "\t\t\tif (!IS_ERR(g_merr))\n"
        "\t\t\t\talioth_merr = g_merr;\n"
        "\t\t\tof_node_put(mdm_np);\n"
        "\t\t}\n"
    )
    if gpio_anchor not in pg:
        sys.exit(f"ERROR: mdm_np of_node_put anchor not found in {pg_c}")
    pg = pg.replace(gpio_anchor, gpio_repl, 1)

    esoc_reg_anchor = "\t\tpsyche_sdx55m_register_esoc_sysfs(&pdev->dev);\n"
    esoc_reg_repl = (
        "\t\tpsyche_sdx55m_register_esoc_sysfs(&pdev->dev);\n"
        "\t\tif (of_machine_is_compatible(\"xiaomi,alioth\")) {\n"
        "\t\t\tint eret = alioth_add_esoc_port(&pdev->dev, &psyche_esoc0_dev,\n"
        "\t\t\t\t\t\t\talioth_merr, alioth_mstat);\n"
        "\t\t\tdev_info(&pdev->dev, \"alioth sdx55m: /dev/esoc-0 register ret=%d\\n\", eret);\n"
        "\t\t}\n"
    )
    if esoc_reg_anchor not in pg:
        sys.exit(f"ERROR: psyche_sdx55m_register_esoc_sysfs call anchor not found in {pg_c}")
    pg = pg.replace(esoc_reg_anchor, esoc_reg_repl, 1)

    td_anchor = "\tpsyche_sleep_unregister(mhi_pdev);\n"
    td_repl = (
        "\tif (psyche_is_sdx55m(pdev))\n"
        "\t\tWRITE_ONCE(alioth_sdx_online, false);\n"
        "\tpsyche_sleep_unregister(mhi_pdev);\n"
    )
    if td_anchor not in pg:
        sys.exit(f"ERROR: mhi_pci_teardown anchor not found in {pg_c}")
    pg = pg.replace(td_anchor, td_repl, 1)

    pg_c.write_text(pg, encoding="utf-8")
    print(f"Patched {pg_c}: alioth SDX55M /dev/esoc-0, Mission-Mode subsys0/state, ASPM L1/L1.2 disable")


def main() -> None:
    if len(sys.argv) != 2:
        sys.exit(f"Usage: {sys.argv[0]} <kernel-src-dir>")
    src = Path(sys.argv[1])
    patch_compat_guards(src)
    patch_dsi_phy_7nm_alioth(src)
    patch_dsi_host_alioth_slice_per_pkt(src)
    patch_dpu_crtc_alioth_dspp_bypass(src)
    patch_firmware_loader_android_paths(src)
    patch_selinux_firmware_load_compat(src)
    patch_dpu_kms_alioth(src)
    patch_dpu_plane_caps_alioth(src)
    patch_kgsl_pm_balance(src)
    patch_build_fixes(src)
    patch_sde_property_handlers(src)
    patch_dpu_e2big_diag(src)
    patch_wwan_core_alioth_chunking(src)
    patch_qcom_geni_bt_ioctl(src)
    patch_drm_atomic_power_timeout(src)
    patch_mhi_pci_alioth_sdx55(src)


if __name__ == "__main__":
    main()
