# alioth-ack618 — Redmi K40 (alioth / SM8250-AC) ACK 6.18 移植项目（澎湃OS 4）

本项目基于 [JopangJovan/umi-ack618](https://github.com/JopangJovan/umi-ack618)（小米 10 ACK 6.18）与 [ShouChenICU/SteamOSforAlioth](https://github.com/ShouChenICU/SteamOSforAlioth) 的实测 K40 主线设备树/驱动改造而来，目标硬件为 **Redmi K40 标准版 / POCO F3（`alioth`，骁龙 870 / `SM8250-AC`）**，目标系统为 **小米澎湃OS 4（HyperOS 4）移植包**。

## 已完成的 K40（`alioth`）适配内容

1. **设备树（`dts/sm8250-xiaomi-alioth-ack618.dts`）**：
   - 采用 K40 实测 `sm8250-xiaomi-alioth.dts` 基线，并对照 `AstideLabs/android_kernel_xiaomi_sm8250` 真机 DTS 逐项核对供电与引脚，包含 `qcom,msm-id`、`qcom,board-id = <44 0>`、骁龙 870 3.2GHz `cpu7_opp_table`、`ramoops@b0000000` 日志区和保留内存映射。
   - 移除了 SteamOS 的 `rotation = <90>` 横屏配置，确保澎湃OS 4 正常竖屏显示。
   - 合并了 Android ACK 6.18 必需节点：`ice: crypto@1d90000`（`/data` `f2fs` 硬件内联加密）、`qseecom@82400000`、`pcie2`（SDX55M 5G 基带）、`i2c11@5a`（AW8697 线性马达）、`i2c1@28`（`qcom,nq-nci` NFC）、`uart6`（Android 蓝牙 HAL）、`adsp` Q6Voice APR 服务。
2. **显示与触控驱动（`drivers/alioth/`）**：
   - **屏幕**：集成 K40 三星 E4 120Hz AMOLED 面板驱动 `panel-samsung-ams667xx01.c`（DSC 命令模式，修复 `probe()` 阶段误拉高 reset 脚导致 ABL 画面中断的问题）。
   - **触控**：集成 K40 FocalTech SPI 触控驱动 `ft8756.c`（含 SPI TX 缓冲、K40 ROM Boot ID `0x56b2` 退出与上电复位补丁）。
3. **音频与马达**：
   - 保留 `alioth` 实测双 **CS35L41**（`0x40` / `0x41`）与 **Tertiary TDM** 音频路由及 `patches/alioth/0026 + scripts/patch-sm8250-tdm.py` 补丁。
   - 保留 **AW8697** 线性马达驱动与 `alioth-vibrator-hal` 振动服务。
4. **零模块单 `boot.img` 架构（V24，SELinux Enforcing + 100% 无 Magisk）**：
   - **固件直编内核**：通过 `CONFIG_EXTRA_FIRMWARE` 将 Adreno 650 固件（`a650_gmu.bin`、`a650_sqe.fw`、`a650_zap.*`）与 `regulatory.db*` 直接编译进 `Image`，内核启动即自带固件，无需等 `/vendor` 或模块加载。
   - **静态 `/init` 引导封装（`ramdisk/alioth-init-wrap`）**：将 `vulkan.freedreno.so`、`hwc3-drm`、`hwc3-lib64/`、`hwc3-drm.xml`、`sepolicy.rule`、`post-fs-data.sh` 直接打入 `boot.img`（v3，128 MiB 上限）的 ramdisk `/alioth_payload/`；开机时由静态 ARM64 `/init` 在 ~10–30 ms 内缓存到内存后立即 `execv("/init.stock")`，待 `/data` 挂载后自动释放并启用 SELinux Enforcing 规则与图形栈，**无需在手机上手动安装任何模块**。
   - **保留 BakaSU 兼容**：内核内置 BakaSU（`CONFIG_KSU=y` + `CONFIG_KSU_TRACEPOINT_HOOK=y`），`bakasu-module/` 目录仍保留给需要独立模块模式的用户。

## 编译与安全测试步骤（重要）

### 第一步：推送到 GitHub 仓库并触发云端编译
1. 在 GitHub 仓库的 **Actions** 页面运行两个工作流：
   - **Build ACK 6.18 for Redmi K40 (alioth / HyperOS 4)**：产出 `Image-full`（已内嵌 DTB 与 `a650` / `regulatory.db` 固件）与 `sm8250-xiaomi-alioth-ack618.dtb`。
   - **Build Turnip + HWC3-DRM + Standalone Payload**：产出 `alioth_standalone_payload.tar.gz`（含 `vulkan.freedreno.so`、`hwc3-drm`、`hwc3-lib64/`、`alioth-vibrator-hal` 及 SELinux Enforcing 策略/脚本）与静态 ARM64 `ramdisk/alioth-init-wrap`。

### 第二步：打包单 `boot.img` 零模块镜像（严禁直接刷写）
解压 `alioth_standalone_payload.tar.gz` 到 `standalone_payload/`，使用原厂澎湃OS 4 的 `stock_hyperos4_boot.img` 打包：

```bash
python3 scripts/pack-alioth-boot.py \
  --base-boot stock_hyperos4_boot.img \
  --kernel dist/Image-full \
  --standalone-payload standalone_payload \
  --init-wrap ramdisk/alioth-init-wrap \
  --out-boot boot-alioth-ack618-standalone.img
```

如需同时测试无 ramdisk 注入的纯内核版（配合 BakaSU 模块目录），省略 `--standalone-payload` 即可：

```bash
python3 scripts/pack-alioth-boot.py \
  --base-boot stock_hyperos4_boot.img \
  --kernel dist/Image-full \
  --out-boot boot-alioth-ack618-test.img
```

### 第三步：仅从内存临时引导测试（不破坏原系统）
手机进入 Fastboot 后执行：

```bash
fastboot boot boot-alioth-ack618-standalone.img
```

- `fastboot boot` 只临时加载到内存运行，**不会修改任何分区**；若黑屏、卡 Logo 或重启，直接重启手机即可 100% 回到原澎湃OS 4。
- 回到原系统（需 Root）后，可立即提取崩溃/启动日志用于排查：
  ```bash
  adb shell su -c "cat /sys/fs/pstore/console-ramoops-0" > ramoops.log
  adb shell su -c "cat /data/local/tmp/alioth_bakasu_module.log" > module.log
  ```

## 当前已知待二期适配项
- **侧边指纹（Goodix / FPC）**：Phase 1 优先保启动、亮屏、触控、存储加密、Wi-Fi 与音频；侧边指纹驱动待首次开机拿到 `dmesg` 后补充。
- **相机（CamX）**：Phase 1 构建默认未启用小米 10 专属的 `cmi-r-oss` 相机节点，待基础系统启动稳定后再对接 K40 相机 DTSI。
