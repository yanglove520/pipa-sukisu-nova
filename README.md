# Xiaomi Pad 6 (`pipa`) — SukiSU Nova 云编译与刷入方案

专为 **Xiaomi Pad 6 (`pipa` / 骁龙 870 / Linux 4.19 非 GKI)** 运行 **HyperOS 2 (`2.0.20.0.UMZCNXM` / Android 14)** 定制的 **SukiSU Nova v3** 内核构建与刷入工具包。

---

## 为什么需要自行云编译？

1. 小米平板 6 使用 **Linux 4.19 非 GKI 内核**，不支持通过 SukiSU Nova 管理器直接修补官方 `boot.img`（LKM 模式仅支持 5.10+ GKI 2.0 内核）。
2. 目前社区主流 `sm8250` 预编译内核（如 `liyafe1997/kernel_xiaomi_sm8250_mod` 的 `20260715` 发布版）仍停留在旧版 **SukiSU Ultra 3.2.0**，不兼容 2026-11 发布的 **SukiSU Nova v3.0.0**。
3. 本工程自动完成以下关键适配：
   - 以 `liyafe1997/kernel_xiaomi_sm8250_mod`（`android15-lineage22-mod` 分支）为基底，保留 `pipa` 的 HyperOS 显示配置与 **1% 电量 Bug 修复**。
   - 集成 [SukiSU-Nova/SukiSU-Nova](https://github.com/SukiSU-Nova/SukiSU-Nova) 官方 **`builtin`** 分支（包含 4.19 非 GKI 兼容层与 `com.sukisu.nova` 签名校验）。
   - 通过 `scripts/apply_nova_hooks.py` 自动注入 Nova v3 必需的 **`kernel/reboot.c` (`ksu_handle_sys_reboot`)** 钩子，并验证全部 7 处内核钩子。
   - 自动关闭与 Nova v3 不兼容的旧版 `SUSFS v1.5.7` 配置项，开启 **`CONFIG_KPM=y`** 并自动打上 `patch_linux` KPM 补丁。
   - 打包为 **AnyKernel3 `.zip`**（**不覆盖 `dtbo`**，保留原厂亮灭屏正常表现），同时自动附带最新版 `SukiSU_Nova_*-arm64-v8a-release.apk`。

---

## 目录结构

```text
pipa-sukisu-nova/
├── .github/workflows/build-pipa-sukisu-nova.yml  # GitHub Actions 一键云编译配置
├── scripts/
│   ├── apply_nova_hooks.py                       # 自动注入 reboot 钩子并校验 7 处内核钩子
│   └── flash_pipa.ps1                            # Windows 刷机与一键救砖交互助手
├── files/                                        # 存放内核包、APK、recovery.img、原厂 boot.img
└── README.md
```

---

## 第一阶段：3 分钟触发 GitHub Actions 云编译

1. 在 GitHub 上新建一个仓库（公开或私有均可，例如 `pipa-sukisu-nova`）。
2. 在本目录打开 PowerShell，将工程推送到你的 GitHub 仓库：
   ```powershell
   git init -b main
   git add .
   git commit -m "init pipa SukiSU Nova cloud build"
   git remote add origin https://github.com/你的用户名/pipa-sukisu-nova.git
   git push -u origin main
   ```
3. 打开 GitHub 仓库页面 -> 点击顶部 **Actions** -> 左侧选择 **`Build Xiaomi Pad 6 (pipa) HyperOS SukiSU Nova Kernel`** -> 点击右侧 **`Run workflow`**（默认参数即可：`nova_ref=builtin`、`enable_kpm=true`）。
4. 等待约 8~12 分钟编译完成，在页面底部的 **Artifacts** 下载产物压缩包，解压后即可获得：
   - `Kernel_HyperOS_pipa_SukiSU-Nova_KPM_..._anykernel3_....zip`（内核刷机包）
   - `SukiSU_Nova_v3.0.0_...-arm64-v8a-release.apk`（配套管理器 APK）

---

## 第二阶段：准备本地刷机与救砖文件

将以下 3 个文件放入本工程的 `files/` 目录中：

1. **原厂救砖底包 `boot.img`**（强烈建议必备）
   - 前往 `miuirom.org` 或 `xmfirmwareupdater.com` 下载小米平板 6 (`pipa`) 国行 **`2.0.20.0.UMZCNXM`** 线刷包（Fastboot 版），解压提取 `images/boot.img` 放入 `files/boot.img`。
2. **第三方 Recovery `recovery.img`**
   - 下载适配 `pipa` Android 14 / HyperOS 2 的 **OrangeFox**（如 GitHub `Cold1203/OFRP-device_xiaomi_pipa` / `PipaDB` 相关发布）或 **TWRP**，重命名为 `files/recovery.img`。
3. **云编译产出的内核包**
   - 将下载的 `Kernel_HyperOS_pipa_SukiSU-Nova_*.zip` 放入 `files/` 目录。

---

## 第三阶段：开始刷入（等连上平板后操作）

在 PowerShell 中运行本地刷机助手：

```powershell
powershell -ExecutionPolicy Bypass -File .\scripts\flash_pipa.ps1
```

按菜单顺序执行即可：
- **`[1]`**：自动检测或从 Google 官方下载 `platform-tools`（`adb` / `fastboot`）
- **`[3]`**：将平板重启进入 Fastboot 模式（或关机长按 `电源键 + 音量下键`）
- **`[4]`**：临时引导第三方 Recovery（不覆盖原厂 Recovery）
- **`[5]`**：在平板 Recovery 中开启 `ADB Sideload`，自动推送刷入 `AnyKernel3.zip`（**刷完切勿双清，直接 Reboot System**）
- **开机后**：安装 `files/` 中的 **SukiSU Nova 管理器 APK**，打开确认状态显示 **「工作中」**，并按需开启内置的 **NyaZygisk**、挂载隐藏与 KPM。

---

## 救砖说明

如遇黑屏、卡澎湃 Logo 或触控/电量异常：
1. 长按 **`电源键 + 音量下键`** 强制重启进 Fastboot 模式并连接电脑。
2. 运行 `flash_pipa.ps1` 选择 **`[6] 【救砖】刷回原厂 boot.img 并重启`**，即可无损恢复系统，数据不丢失。
