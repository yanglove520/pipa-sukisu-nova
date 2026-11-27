<#
.SYNOPSIS
    Xiaomi Pad 6 (pipa) SukiSU Nova 本地刷入与救砖辅助脚本。
.DESCRIPTION
    提供交互式中文菜单，支持：
    1. 自动检测/下载 Google 官方 platform-tools (adb/fastboot)
    2. 检测设备连接与当前 A/B 活跃槽位
    3. 临时引导第三方 Recovery（不覆盖原厂 Recovery）
    4. 通过 ADB Sideload 刷入 AnyKernel3 内核包
    5. 一键刷回原厂 boot.img 无损救砖
#>

[CmdletBinding()]
param()

$ErrorActionPreference = "Stop"
$ProjectRoot = Split-Path -Parent $PSScriptRoot
$ToolsDir = Join-Path $ProjectRoot "tools\platform-tools"
$FilesDir = Join-Path $ProjectRoot "files"

New-Item -ItemType Directory -Force -Path $FilesDir | Out-Null

function Get-ToolPath {
    param([string]$Name)
    $localExe = Join-Path $ToolsDir "$Name.exe"
    if (Test-Path $localExe) { return $localExe }
    $globalCmd = Get-Command $Name -ErrorAction SilentlyContinue
    if ($globalCmd) { return $globalCmd.Source }
    return $null
}

function Install-PlatformTools {
    $adb = Get-ToolPath "adb"
    $fastboot = Get-ToolPath "fastboot"
    if ($adb -and $fastboot) {
        Write-Host "[OK] 已检测到 ADB/Fastboot：$adb" -ForegroundColor Green
        return
    }
    Write-Host "[INFO] 未检测到本地 platform-tools，正在从 Google 官方下载..." -ForegroundColor Cyan
    $zipPath = Join-Path $ProjectRoot "tools\platform-tools-latest-windows.zip"
    New-Item -ItemType Directory -Force -Path (Split-Path $zipPath) | Out-Null
    $url = "https://dl.google.com/android/repository/platform-tools-latest-windows.zip"
    Invoke-WebRequest -Uri $url -OutFile $zipPath
    Expand-Archive -Path $zipPath -DestinationPath (Join-Path $ProjectRoot "tools") -Force
    Remove-Item $zipPath -Force
    Write-Host "[OK] platform-tools 已就绪：$ToolsDir" -ForegroundColor Green
}

function Ensure-Tools {
    $adb = Get-ToolPath "adb"
    $fastboot = Get-ToolPath "fastboot"
    if (-not $adb -or -not $fastboot) {
        Install-PlatformTools
    }
}

function Show-Menu {
    Clear-Host
    Write-Host "==========================================================" -ForegroundColor Cyan
    Write-Host "  Xiaomi Pad 6 (pipa) - SukiSU Nova 刷入与救砖助手" -ForegroundColor Yellow
    Write-Host "  适用系统：HyperOS 2 (2.0.20.0.UMZCNXM / Android 14)" -ForegroundColor Gray
    Write-Host "==========================================================" -ForegroundColor Cyan
    Write-Host "文件目录：$FilesDir"
    Write-Host "请提前将以下文件放入 files 目录：" -ForegroundColor DarkYellow
    Write-Host "  - 原厂救砖底包：boot.img（对应 2.0.20.0.UMZCNXM）"
    Write-Host "  - 第三方 Recovery：recovery.img（OrangeFox / TWRP for pipa）"
    Write-Host "  - 内核刷机包：Kernel_HyperOS_pipa_SukiSU-Nova_*.zip"
    Write-Host ""
    Write-Host "  [1] 检查/自动下载 ADB & Fastboot 工具"
    Write-Host "  [2] 检查设备连接（ADB / Fastboot）并查看当前槽位"
    Write-Host "  [3] 从开机状态重启进入 Fastboot 模式"
    Write-Host "  [4] 临时引导进入第三方 Recovery（fastboot boot recovery.img）"
    Write-Host "  [5] 通过 ADB Sideload 刷入 AnyKernel3 内核包"
    Write-Host "  [6] 【救砖】刷回原厂 boot.img 并重启"
    Write-Host "  [0] 退出"
    Write-Host ""
}

while ($true) {
    Show-Menu
    $choice = Read-Host "请输入功能编号"
    try {
        switch ($choice) {
            "1" {
                Install-PlatformTools
            }
            "2" {
                Ensure-Tools
                $adb = Get-ToolPath "adb"
                $fastboot = Get-ToolPath "fastboot"
                Write-Host "`n--- ADB 设备 ---" -ForegroundColor Cyan
                & $adb devices
                Write-Host "`n--- Fastboot 设备 ---" -ForegroundColor Cyan
                & $fastboot devices
                $fbOut = (& $fastboot devices) | Out-String
                if ($fbOut -match "fastboot") {
                    Write-Host "`n--- 当前槽位与解锁状态 ---" -ForegroundColor Cyan
                    & $fastboot getvar current-slot
                    & $fastboot getvar unlocked
                }
            }
            "3" {
                Ensure-Tools
                $adb = Get-ToolPath "adb"
                Write-Host "[INFO] 正在将平板重启到 Fastboot 模式..." -ForegroundColor Cyan
                & $adb reboot bootloader
            }
            "4" {
                Ensure-Tools
                $fastboot = Get-ToolPath "fastboot"
                $recImg = Join-Path $FilesDir "recovery.img"
                if (-not (Test-Path $recImg)) {
                    throw "未找到 $recImg，请将 pipa 的 OrangeFox/TWRP 镜像重命名为 recovery.img 后放入 files 目录。"
                }
                Write-Host "[INFO] 正在临时引导 $recImg（不覆盖原厂 Recovery）..." -ForegroundColor Cyan
                & $fastboot boot $recImg
                Write-Host "[OK] 命令已发送，请等待平板进入 Recovery 界面。" -ForegroundColor Green
            }
            "5" {
                Ensure-Tools
                $adb = Get-ToolPath "adb"
                $zips = Get-ChildItem -Path $FilesDir -Filter "*pipa*.zip" -ErrorAction SilentlyContinue
                if (-not $zips) {
                    $zips = Get-ChildItem -Path $FilesDir -Filter "*.zip" -ErrorAction SilentlyContinue
                }
                if (-not $zips) {
                    throw "在 $FilesDir 中未找到任何 .zip 内核包。"
                }
                Write-Host "`n检测到以下刷机包：" -ForegroundColor Cyan
                for ($i = 0; $i -lt $zips.Count; $i++) {
                    Write-Host ("  [{0}] {1}" -f ($i + 1), $zips[$i].Name)
                }
                $idx = [int](Read-Host "请选择要刷入的包编号") - 1
                if ($idx -lt 0 -or $idx -ge $zips.Count) { throw "无效编号。" }
                $targetZip = $zips[$idx].FullName
                if ($targetZip -match "AOSP") {
                    Write-Host "[WARNING] 检测到文件名包含 AOSP！澎湃 OS / MIUI 刷入 AOSP 内核必黑屏！" -ForegroundColor Red
                    $confirm = Read-Host "确认仍要继续请输入 YES，否则回车取消"
                    if ($confirm -ne "YES") { throw "已取消刷入。" }
                }
                Write-Host "[INFO] 请先在平板 Recovery 界面开启 ADB Sideload，然后按回车开始推送刷入..." -ForegroundColor Yellow
                Read-Host | Out-Null
                & $adb sideload $targetZip
                Write-Host "[OK] 刷入推送完成！请在平板确认显示 Done 后直接 Reboot System（切勿双清）。" -ForegroundColor Green
            }
            "6" {
                Ensure-Tools
                $fastboot = Get-ToolPath "fastboot"
                $bootImg = Join-Path $FilesDir "boot.img"
                if (-not (Test-Path $bootImg)) {
                    throw "未找到原厂救砖底包 $bootImg！请从 2.0.20.0.UMZCNXM 官方包提取 boot.img 放入 files 目录。"
                }
                Write-Host "[WARN] 即将刷回原厂 boot.img 并重启设备..." -ForegroundColor Yellow
                & $fastboot flash boot $bootImg
                & $fastboot reboot
                Write-Host "[OK] 原厂 boot.img 已刷回，设备正在重启。" -ForegroundColor Green
            }
            "0" {
                break
            }
            default {
                Write-Host "无效选项，请重新输入。" -ForegroundColor Red
            }
        }
    } catch {
        Write-Host "[ERROR] $($_.Exception.Message)" -ForegroundColor Red
    }
    if ($choice -eq "0") { break }
    Write-Host ""
    Read-Host "按回车键返回菜单" | Out-Null
}
