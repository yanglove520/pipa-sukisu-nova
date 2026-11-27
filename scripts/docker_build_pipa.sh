#!/usr/bin/env bash
# Xiaomi Pad 6 (pipa) HyperOS SukiSU Nova (builtin + KPM) 本地 Docker 容器编译脚本
set -euo pipefail

export DEBIAN_FRONTEND=noninteractive

OUT_DIR="/out"
SCRIPTS_DIR="/host_scripts"
WORK_DIR="/build"
TOOLCHAIN_DIR="/toolchain"

ENABLE_KPM="${ENABLE_KPM:-true}"
NOVA_REF="${NOVA_REF:-builtin}"
KPM_PATCH_VERSION="${KPM_PATCH_VERSION:-0.12.0}"
KERNEL_BRANCH="${KERNEL_BRANCH:-android15-lineage22-mod}"
PROXY_CANDIDATE="${PROXY_CANDIDATE:-http://host.docker.internal:7890}"

mkdir -p "$WORK_DIR" "$TOOLCHAIN_DIR" "$OUT_DIR"

echo "============================================================"
echo "  Xiaomi Pad 6 (pipa) HyperOS SukiSU Nova 本地容器编译"
echo "  CPU 线程数: $(nproc) | KPM=${ENABLE_KPM} | NOVA_REF=${NOVA_REF}"
echo "============================================================"

# 1. 自动探测宿主机代理是否可达（仅当端口可连通且能访问 GitHub 时启用）
if [ -n "$PROXY_CANDIDATE" ]; then
    echo "[INFO] 检测宿主机代理 $PROXY_CANDIDATE ..."
    if curl -sI --connect-timeout 3 --max-time 6 -x "$PROXY_CANDIDATE" https://github.com >/dev/null 2>&1; then
        export http_proxy="$PROXY_CANDIDATE"
        export https_proxy="$PROXY_CANDIDATE"
        export HTTP_PROXY="$PROXY_CANDIDATE"
        export HTTPS_PROXY="$PROXY_CANDIDATE"
        export all_proxy="$PROXY_CANDIDATE"
        echo "[OK] 已启用宿主机代理: $PROXY_CANDIDATE"
    else
        echo "[INFO] 宿主机代理不可直连（可能未开启 Allow LAN），切换为容器直连。"
    fi
fi

# 2. 安装编译所需依赖
echo "[STEP 1/7] 安装编译依赖工具..."
apt-get update -qq
apt-get install -y -qq --no-install-recommends \
    bc bison build-essential ca-certificates ccache curl flex git \
    libelf-dev libssl-dev python3 unzip wget zip zstd

# 3. 准备 Proton Clang (20210522)，挂卷复用避免重复下载
echo "[STEP 2/7] 准备 Proton Clang (20210522)..."
CLANG_BIN="$TOOLCHAIN_DIR/proton-clang-20210522/bin"
if [ ! -x "$CLANG_BIN/clang" ]; then
    rm -rf "$TOOLCHAIN_DIR/proton-clang-20210522" "$TOOLCHAIN_DIR/20210522.zip"
    cd "$TOOLCHAIN_DIR"
    wget -q --show-progress https://github.com/kdrag0n/proton-clang/archive/refs/tags/20210522.zip
    unzip -q 20210522.zip
    rm -f 20210522.zip
fi
export PATH="$CLANG_BIN:$PATH"
clang --version | head -n 2

# 4. 拉取 pipa 内核源码与 AnyKernel3
echo "[STEP 3/7] 拉取 pipa 内核源码与 AnyKernel3..."
cd "$WORK_DIR"
rm -rf kernel_src anykernel
git clone --depth=1 -b "$KERNEL_BRANCH" \
    https://github.com/liyafe1997/kernel_xiaomi_sm8250_mod.git kernel_src
git clone --depth=1 -b kona --single-branch \
    https://github.com/liyafe1997/AnyKernel3.git anykernel

# 5. 集成 SukiSU Nova (builtin) 并注入 4.19 所需钩子
echo "[STEP 4/7] 集成 SukiSU Nova (${NOVA_REF}) 并注入 4.19 钩子..."
cd "$WORK_DIR/kernel_src"
curl -LSs "https://raw.githubusercontent.com/SukiSU-Nova/SukiSU-Nova/builtin/kernel/setup.sh" \
    | bash -s "$NOVA_REF"
python3 "$SCRIPTS_DIR/apply_nova_hooks.py" "$WORK_DIR/kernel_src"

# 6. 配置 MIUI / HyperOS 编译参数
echo "[STEP 5/7] 应用 HyperOS/MIUI 屏幕 DTS 修正与编译配置..."
GIT_COMMIT_ID=$(git rev-parse --short=8 HEAD)
BUILD_DATE=$(date +'%Y%m%d_%H%M%S')

sed -i "s/-perf/-Nova-$(date +%Y%m%d)-${GIT_COMMIT_ID}/g" arch/arm64/configs/pipa_defconfig

dts_source=arch/arm64/boot/dts/vendor/qcom
sed -i 's/\/\/ mi,mdss-dsi-pan-enable-smart-fps/mi,mdss-dsi-pan-enable-smart-fps/g' ${dts_source}/dsi-panel*
sed -i 's/\/\/ mi,mdss-dsi-smart-fps-max_framerate/mi,mdss-dsi-smart-fps-max_framerate/g' ${dts_source}/dsi-panel*
sed -i 's/\/\/ qcom,mdss-dsi-pan-enable-smart-fps/qcom,mdss-dsi-pan-enable-smart-fps/g' ${dts_source}/dsi-panel*
sed -i 's/qcom,mdss-dsi-qsync-min-refresh-rate/\/\/qcom,mdss-dsi-qsync-min-refresh-rate/g' ${dts_source}/dsi-panel*

MAKE_ARGS="ARCH=arm64 SUBARCH=arm64 O=out CC=clang CROSS_COMPILE=aarch64-linux-gnu- CROSS_COMPILE_ARM32=arm-linux-gnueabi- CROSS_COMPILE_COMPAT=arm-linux-gnueabi- CLANG_TRIPLE=aarch64-linux-gnu-"
make $MAKE_ARGS pipa_defconfig

# 启用 SukiSU Nova 核心；屏蔽与 Nova v3 不兼容的旧版 SUSFS v1.5.7
scripts/config --file out/.config \
    -e KSU \
    -e KSU_FEATURE_ADBROOT \
    -d KSU_DEBUG \
    -d KSU_SUSFS \
    -d KSU_SUSFS_SUS_PATH \
    -d KSU_SUSFS_SUS_MOUNT \
    -d KSU_SUSFS_SUS_KSTAT \
    -d KSU_SUSFS_SPOOF_UNAME \
    -d KSU_SUSFS_ENABLE_LOG \
    -d KSU_SUSFS_HIDE_KSU_SUSFS_SYMBOLS \
    -d KSU_SUSFS_SPOOF_CMDLINE_OR_BOOTCONFIG \
    -d KSU_SUSFS_OPEN_REDIRECT \
    -d KSU_SUSFS_SUS_MAP \
    -d KSU_SUSFS_PRIORITY_UID_FILTER \
    -e KALLSYMS \
    -e KALLSYMS_ALL

if [ "$ENABLE_KPM" = "true" ]; then
    scripts/config --file out/.config -e KPM
else
    scripts/config --file out/.config -d KPM
fi

# 启用 HyperOS / MIUI 专用内核特性
scripts/config --file out/.config \
    --set-str STATIC_USERMODEHELPER_PATH /system/bin/micd \
    -e PERF_CRITICAL_RT_TASK \
    -e SF_BINDER \
    -e OVERLAY_FS \
    -d DEBUG_FS \
    -e MIGT \
    -e MIGT_ENERGY_MODEL \
    -e MIHW \
    -e PACKAGE_RUNTIME_INFO \
    -e BINDER_OPT \
    -e KPERFEVENTS \
    -e MILLET \
    -e PERF_HUMANTASK \
    -d LTO_CLANG \
    -d LOCALVERSION_AUTO \
    -e XIAOMI_MIUI \
    -d MI_MEMORY_SYSFS \
    -e TASK_DELAY_ACCT \
    -e MIUI_ZRAM_MEMORY_TRACKING \
    -d MODULE_SIG_SHA512 \
    -d MODULE_SIG_HASH \
    -e MI_FRAGMENTION \
    -e PERF_HELPER \
    -e BOOTUP_RECLAIM \
    -e MI_RECLAIM \
    -e RTMM

make $MAKE_ARGS olddefconfig
echo "--- 关键内核开关确认 ---"
grep -E "^CONFIG_(KSU|KPM|KALLSYMS|XIAOMI_MIUI)" out/.config || true

# 7. 多核编译内核 Image 与 DTB
echo "[STEP 6/7] 开始 $(nproc) 线程编译内核 Image 与 DTB..."
make $MAKE_ARGS -j"$(nproc)"

test -f out/arch/arm64/boot/Image
find out/arch/arm64/boot/dts -name '*.dtb' -exec cat {} + > out/arch/arm64/boot/dtb

# 8. 打入 KPM 补丁并打包 AnyKernel3
echo "[STEP 7/7] 打入 KPM 补丁并打包 AnyKernel3..."
KPM_TAG="NoKPM"
if [ "$ENABLE_KPM" = "true" ]; then
    KPM_TAG="KPM"
    cd "$WORK_DIR/kernel_src/out/arch/arm64/boot"
    wget -q "https://github.com/SukiSU-Ultra/SukiSU_KernelPatch_patch/releases/download/${KPM_PATCH_VERSION}/patch_linux"
    chmod +x patch_linux
    ./patch_linux
    test -f oImage
    rm -f Image patch_linux
    mv oImage Image
fi

mkdir -p "$WORK_DIR/anykernel/kernels"
cp "$WORK_DIR/kernel_src/out/arch/arm64/boot/Image" "$WORK_DIR/anykernel/kernels/"
cp "$WORK_DIR/kernel_src/out/arch/arm64/boot/dtb" "$WORK_DIR/anykernel/kernels/"

ZIP_NAME="Kernel_HyperOS_pipa_SukiSU-Nova_${KPM_TAG}_${BUILD_DATE}_anykernel3_${GIT_COMMIT_ID}.zip"
cd "$WORK_DIR/anykernel"
zip -r9 "$OUT_DIR/$ZIP_NAME" ./* -x .git .gitignore out/ ./*.zip
cd "$OUT_DIR"
sha256sum "$ZIP_NAME" > "${ZIP_NAME}.sha256"

echo "============================================================"
echo "[SUCCESS] 编译完成！产物已输出到 files 目录："
ls -lh "$OUT_DIR/$ZIP_NAME" "$OUT_DIR/${ZIP_NAME}.sha256"
echo "============================================================"
