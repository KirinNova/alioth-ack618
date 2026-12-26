# alioth-ack618 — Redmi K40 / POCO F3 (`alioth`) Android Common Kernel 6.18

基于 `KirinNova/android_kernel_xiaomi_psyche`（fork 自 `hanliu660-gif/android_kernel_xiaomi_psyche`，SM8250-AC ACK 6.18）与 `lmi`（`kernel-6.18-main`）实测架构，面向 **Redmi K40 / POCO F3（`alioth`，`M2012K11AC`，骁龙 870 / `SM8250-AC`）** 的 **HyperOS 4 / Android 17** 内核移植仓库。

## 核心架构与因果链路

- **内核版本**：固定为 `6.18.68-Ikun-KirinNova`（`SUBLEVEL = 68` + 实时 CST 构建时间戳）。
- **GPU 与显示链路（与 `lmi` 一致）**：
  - 外挂 `ext-kgsl`（`msm_kgsl.ko`）在 PID 1 早期由 `ramdisk/alioth-init-wrap`（v13）通过 `finit_module` 载入，提供 `/dev/kgsl-3d0`。
  - 启动参数携带 `msm.skip_gpu=1 msm.psyche_dsi_stock_rate=1`，跳过 psyche 6.18 内置的 `msm` GPU 驱动，完整保留 HyperOS 原厂 Adreno EGL/Vulkan 图形栈。
  - psyche 6.18 的 `msm_drm` 提供原厂 QCOM SDM Composer 所需的 SDE 兼容层（`capabilities`、`bl_scale`/`sv_bl_scale`、`SDE_DSPP_HIST_CTRL_V1`/`IRQ_V1`、`RETIRE_FENCE`、`output_fence`、`input_fence`、`panel0-backlight`）。
  - `drivers/clk/clk.c` 孤儿 `disp_cc_mdss_pclk0_clk_src` 重挂修复（避免 DSI PHY 配置前提前拉起 PLL 触发 `pclk0 RCG didn't update`）。
  - 面板驱动 `drivers/alioth/panel-samsung-ams667xx01.c` 对齐 K40 原厂 E4（`xiaomi 38 08 0a cmd mode dsc dsi panel`，1080x2400，60/90/120Hz @ 1.10 Gbps，DSC 540x8 2 slices，`alioth_refgen` 供电）。
- **Root 与安全策略**：100% 零 Magisk，内建 **BakaSU**（`CONFIG_KSU=y` + `CONFIG_KSU_TRACEPOINT_HOOK=y` + `CONFIG_KSU_MULTI_MANAGER_SUPPORT=y`），全程严格 **SELinux Enforcing**（零 permissive）。
- **零外挂模块独立 `boot.img`**：`scripts/pack-alioth-boot.py` 将 `msm_kgsl.ko` 与 `ramdisk/runtime/` 运行时脚本打入 `boot.img` ramdisk；开机由静态 ARM64 `ramdisk/alioth-init-wrap`（v13）加载 `msm_kgsl.ko`、通过 BakaSU 提权至 `u:r:ksu:s0` 并自动执行 `post-fs-data.sh` 与 `service.sh`（双脚本均有原子锁防重入）。
- **`bakasu-module/` 的定位**：保留为 kernel-only 启动镜像的运行时辅助（同一套脚本和 sepolicy 规则）。它**不加载 `msm_kgsl.ko`**；`ext-kgsl` 只能由带 init-wrap 的 zero-module boot image 加载。使用该 boot image 时无需再安装此模块。
- **Android 17 关键兼容链路**：内建 `CONFIG_ASHMEM=y` + `psyche.ashmem=2`（`/dev/ashmem<boot_id>`）、`/dev/memcg/mimd` 与 `/dev/memcg/camera` 目录预建、QSEECOM + `qtee_shmbridge` + `/dev/ion`、UFS ICE + `psyche-ufs-query.h`、FastRPC 4.19 兼容层（按域提供 `adsprpc-smd`/`sdsprpc-smd`/`cdsprpc-smd{,-secure}`，真实传递 fd/attr）、SDX55M 5G `MHI_BUS_SAT=y` + `SND_SOC_QDSP6_VOICE=y`、DWC3 USB/ADB（`dwc3@a600000` + `CONFIG_ANDROID_USB_CONFIGFS_UEVENT=y`）。

## 构建与临时启动验证

1. 构建前可先运行 `bash scripts/check-repo.sh`（语法、模块/Runtime 一致性、fragment 重复配置、init-wrap 交叉编译检查）。
2. GitHub Actions（`.github/workflows/build-ack618.yml`）在 push 到 `main` 时自动执行，也支持 `workflow_dispatch` 手动触发；执行 `scripts/build-ci.sh`，产出 `Image-full`、`Image-console`、`msm_kgsl.ko` 与加固后的双 DTB。
3. 本地使用 `scripts/pack-alioth-boot.py` 基于原厂 K40 `boot.img` 封装独立启动镜像：
   ```bash
   python3 scripts/pack-alioth-boot.py \
     --base-boot boot_stock.img \
     --kernel dist/Image-full \
     --kgsl-ko dist/msm_kgsl.ko \
     --mhi-ko dist/mhi_pci_generic.ko \
     --standalone-payload ramdisk/runtime \
     -o boot-alioth-ack618.img
   ```
4. **仅建议内存临时启动测试**（切勿直接刷写 `boot` 分区）：
   ```bash
   fastboot boot boot-alioth-ack618.img
   ```
