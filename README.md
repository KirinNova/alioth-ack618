# alioth-ack618 — Redmi K40 (alioth / SM8250-AC) ACK 6.18 移植项目（澎湃OS 4）

本项目基于 [JopangJovan/umi-ack618](https://github.com/JopangJovan/umi-ack618)（小米 10 ACK 6.18）与 [ShouChenICU/SteamOSforAlioth](https://github.com/ShouChenICU/SteamOSforAlioth) 的实测 K40 主线设备树/驱动改造而来，目标硬件为 **Redmi K40 标准版 / POCO F3（`alioth`，骁龙 870 / `SM8250-AC`）**，目标系统为 **小米澎湃OS 4（HyperOS 4）移植包**。

## 已完成的 K40（`alioth`）适配内容

1. **设备树（`dts/sm8250-xiaomi-alioth-ack618.dts`）**：
   - 采用 K40 实测 `sm8250-xiaomi-alioth.dts` 基线，包含正确的 `qcom,msm-id`、`qcom,board-id = <44 0>`、骁龙 870 3.2GHz `cpu7_opp_table`、供电（PM8150/PM8150B/PM8150L/PM8008）、`ramoops@b0000000` 日志区和保留内存映射。
   - 移除了 SteamOS 的 `rotation = <90>` 横屏配置，确保澎湃OS 4 正常竖屏显示。
   - 合并了 Android ACK 6.18 必需节点：`ice: crypto@1d90000`（`/data` `f2fs` 硬件内联加密）、`qseecom@82400000`、`pcie2`（SDX55M 5G 基带）、`i2c11@5a`（AW8697 线性马达）、`i2c1@28`（`qcom,nq-nci` NFC）、`uart6`（Android 蓝牙 HAL）、`adsp` Q6Voice APR 服务。
2. **显示与触控驱动（`drivers/alioth/`）**：
   - **屏幕**：集成 K40 三星 E4 120Hz AMOLED 面板驱动 `panel-samsung-ams667xx01.c`（DSC 命令模式）。
   - **触控**：集成 K40 FocalTech SPI 触控驱动 `ft8756.c`（含 SPI TX 缓冲、Chip ID 兼容、Bootloader 退出与上电复位补丁）。
3. **音频与马达**：
   - 保留 `alioth` 实测双 **CS35L41**（`0x40` / `0x41`）与 **Tertiary TDM** 音频路由及 `patches/alioth/0026~0027` 补丁。
   - 保留 **AW8697** 线性马达驱动与 `init.ack618.rc` 中的 `IVibrator/vibratorfeature` 服务（适配澎湃OS 振动服务）。
4. **澎湃OS 4 精简与适配（`bakasu-module/`，SELinux Enforcing + BakaSU）**：
   - 移除小米 10 专属光学屏下指纹（FOD）高亮服务及 ColorOS/One UI 专属配置。
   - 保留 `CONFIG_ARM64_VA_BITS_39=y`、`EROFS`（LZMA/ZSTD）、`F2FS` inlinecrypt、`ashmem_compat`、`QSEECOM` 和 Mesa Turnip / ANGLE / SkiaVK 图形栈配置。

## 编译与安全测试步骤（重要）

### 第一步：推送到你自己的 GitHub 仓库并触发云端编译
1. 在 GitHub 上新建一个空仓库（例如 `alioth-ack618`），将本目录代码推送上去。
2. 打开仓库的 **Actions** 页面 → 选择 **Build ACK 6.18 for Redmi K40 (alioth / HyperOS 4)** → 点击 **Run workflow**。
   - 建议先勾选 `dtb_only = true` 跑一次快速验证（约 2 分钟），确认 `sm8250-xiaomi-alioth-ack618.dtb` 编译通过；
   - 再取消勾选 `dtb_only` 跑完整构建，下载产物 `Image.gz` 和 `sm8250-xiaomi-alioth-ack618.dtb`。

### 第二步：用原系统 `boot.img` 打包测试镜像（严禁直接刷写）
澎湃OS 4 的 alioth 使用 Android boot **v3**（没有 boot DTB 区）。从当前系统提取
`boot.img` 和 `vendor_boot.img`，然后按下面方式打包：

```bash
python3 scripts/pack-alioth-boot.py \
  --base-boot stock_hyperos4_boot.img \
  --kernel dist/Image-full \
  --out-boot boot-alioth-ack618-test.img

# 需要同步更新 vendor_boot 里的 DTB 时（否则只靠内核内嵌 DTB）：
python3 scripts/pack-alioth-boot.py \
  --base-boot stock_hyperos4_boot.img \
  --base-vendor-boot stock_hyperos4_vendor_boot.img \
  --kernel dist/Image-full \
  --dtb dist/sm8250-xiaomi-alioth-ack618.dtb \
  --out-boot boot-alioth-ack618-test.img \
  --out-vendor-boot vendor_boot-alioth-ack618-test.img
```

脚本默认保留原厂 boot v3 ramdisk（不再注入 Magisk `overlay.d/`），所有固件、HWC3-DRM/Turnip、
SELinux Enforcing 策略（`sepolicy.rule`）与服务停用逻辑均由 `bakasu-module/` 下的
`post-fs-data.sh` 与 `service.sh` 统一接管。`Image-console` 是串口/fbcon 调试版，可用来替换
`--kernel` 定位早期启动问题。

### 第三步：仅从内存临时引导测试（不破坏原系统）
手机进入 Fastboot 后执行：

```bash
fastboot boot boot-alioth-ack618-test.img
```

`fastboot boot` 只临时加载 boot；内核内嵌的 alioth DTB 会替换 bootloader
传入的 DTB，因此第一步只打包 boot 即可先测试。要同时更新 vendor_boot 的
DTB 才需要刷写第二个镜像。

### 图形栈前提
当前内核使用 mainline DRM/MSM + Turnip。要进 HyperOS 桌面，必须额外提供
`android.hardware.composer.hwc3-service.drm`（经 `patchelf` 注入 `RUNPATH` 直接挂载，无需 shell wrapper）、
`hwc3-lib64/`（28 个 APEX 依赖库）和 `vulkan.freedreno.so`（均打包在 BakaSU 模块的 `files/` 目录，脚本会自动发现
并部署到 `/data/vendor/display/hwc3`）。没有这些文件时，脚本会退回原厂
composer；而原厂 composer 依赖 Qualcomm KGSL，当前内核未编入 KGSL，
SurfaceFlinger 可能黑屏。脚本会把查找/部署结果写入
`/data/local/tmp/ack618_setup.log`。

- 如果黑屏、卡 Logo 或重启回原系统，**千万不要慌**——`fastboot boot` 不会改写分区，重启即可回到原来的澎湃OS 4。
- 回到原系统（需 Root）后，立即提取崩溃/启动日志发给我排查：
  ```bash
  adb shell su -c "cat /sys/fs/pstore/console-ramoops-0" > ramoops.log
  ```

## 当前已知待二期适配项
- **侧边指纹（FPC1020）**：目前 Phase 1 优先保启动、亮屏、触控、存储加密、Wi-Fi 与音频；侧边指纹驱动待首次开机拿到 `dmesg` 后补充。
- **相机（CamX）**：Phase 1 构建默认未启用小米 10 专属的 `cmi-r-oss` 相机节点，待基础系统启动稳定后再对接 K40 相机 DTSI。
