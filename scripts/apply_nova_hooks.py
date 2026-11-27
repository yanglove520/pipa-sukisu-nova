#!/usr/bin/env python3
"""
Xiaomi Pad 6 (pipa) 4.19 内核适配 SukiSU Nova (builtin 分支) 补丁脚本。

功能说明：
1. 向 kernel/reboot.c 注入 SukiSU Nova v3 必需的 sys_reboot 钩子（ksu_handle_sys_reboot）。
2. 校验 sm8250_mod 源码中既有的 6 处 CONFIG_KSU 手动钩子是否存在，避免遗漏导致无法提权。
3. 支持幂等执行：重复运行不会重复插入代码。
"""

from pathlib import Path
import re
import sys


def patch_reboot_c(kernel_dir: Path) -> None:
    """向 kernel/reboot.c 注入 ksu_handle_sys_reboot 钩子。"""
    reboot_c = kernel_dir / "kernel" / "reboot.c"
    if not reboot_c.is_file():
        raise FileNotFoundError(f"未找到文件：{reboot_c}")

    content = reboot_c.read_text(encoding="utf-8")

    # 幂等检查：如果已经注入则跳过
    if "ksu_handle_sys_reboot" in content:
        print("[OK] kernel/reboot.c 已包含 ksu_handle_sys_reboot 钩子，跳过注入。")
        return

    # 1. 在 SYSCALL_DEFINE4(reboot, ...) 前添加外部函数声明
    syscall_pattern = re.compile(
        r"(SYSCALL_DEFINE4\s*\(\s*reboot\s*,\s*int\s*,\s*magic1\s*,\s*int\s*,\s*magic2\s*,"
        r"\s*unsigned int\s*,\s*cmd\s*,\s*void __user \*\s*,\s*arg\s*\)\s*\{)",
        re.MULTILINE,
    )
    match = syscall_pattern.search(content)
    if not match:
        raise RuntimeError("未能在 kernel/reboot.c 中匹配到 SYSCALL_DEFINE4(reboot, ...) 定义。")

    extern_decl = (
        "#ifdef CONFIG_KSU\n"
        "extern int ksu_handle_sys_reboot(int magic1, int magic2, unsigned int cmd, void __user **arg);\n"
        "#endif\n\n"
    )

    # 2. 找到函数体开头的局部变量声明区结尾（匹配 int ret = 0; 之后插入调用，符合 C90 声明规范）
    body_start = match.end()
    ret_decl_pattern = re.compile(r"(\n[ \t]*int\s+ret\s*=\s*0\s*;)")
    ret_match = ret_decl_pattern.search(content, body_start, body_start + 500)
    if not ret_match:
        raise RuntimeError("未能在 SYSCALL_DEFINE4(reboot) 函数开头找到 `int ret = 0;` 锚点。")

    hook_call = (
        "\n\n#ifdef CONFIG_KSU\n"
        "\tksu_handle_sys_reboot(magic1, magic2, cmd, &arg);\n"
        "#endif"
    )

    # 先插后面（函数体内），再插前面（函数体外），保证偏移量不变
    new_content = (
        content[: ret_match.end()]
        + hook_call
        + content[ret_match.end() :]
    )
    new_content = (
        new_content[: match.start()]
        + extern_decl
        + new_content[match.start() :]
    )

    reboot_c.write_text(new_content, encoding="utf-8")
    print("[OK] 已成功向 kernel/reboot.c 注入 ksu_handle_sys_reboot 钩子。")


def verify_existing_hooks(kernel_dir: Path) -> None:
    """校验 sm8250_mod 源码中既有的手动钩子是否完整且与 SukiSU Nova builtin 分支兼容。"""
    expected_hooks = {
        "fs/exec.c": ["ksu_handle_execveat", "ksu_handle_execveat_sucompat"],
        "fs/open.c": ["ksu_handle_faccessat"],
        "fs/stat.c": ["ksu_handle_stat"],
        "fs/read_write.c": ["ksu_handle_sys_read"],
        "drivers/input/input.c": ["ksu_handle_input_handle_event"],
        "drivers/tty/pty.c": ["ksu_handle_devpts"],
        "kernel/reboot.c": ["ksu_handle_sys_reboot"],
    }

    missing = []
    for rel_path, symbols in expected_hooks.items():
        file_path = kernel_dir / rel_path
        if not file_path.is_file():
            missing.append(f"{rel_path} (文件缺失)")
            continue
        text = file_path.read_text(encoding="utf-8", errors="ignore")
        for sym in symbols:
            if sym not in text:
                missing.append(f"{rel_path} 缺少 {sym}")

    if missing:
        raise RuntimeError("以下核心钩子校验未通过：\n  - " + "\n  - ".join(missing))

    print("[OK] 全部 7 处 SukiSU Nova (builtin) 内核钩子校验通过。")


def patch_nova_419_compat(kernel_dir: Path) -> None:
    """修复 SukiSU Nova builtin 分支在 Linux 4.19 + CONFIG_CC_WERROR 下的全部兼容问题。"""
    ksu_dir = kernel_dir / "drivers" / "kernelsu"
    if not ksu_dir.is_dir():
        raise FileNotFoundError(f"未找到目录：{ksu_dir}（请确认已先运行 SukiSU Nova setup.sh）")

    # 1. kernel_includes.h: 为 Linux 5.10+ 才有的 <linux/static_call.h> 增加版本条件保护
    includes_h = ksu_dir / "kernel_includes.h"
    content = includes_h.read_text(encoding="utf-8")
    guarded_block = (
        "#if LINUX_VERSION_CODE >= KERNEL_VERSION(5, 10, 0)\n"
        "#include <linux/static_call.h>\n"
        "#endif"
    )
    if guarded_block not in content and "#include <linux/static_call.h>" in content:
        content = content.replace("#include <linux/static_call.h>", guarded_block, 1)
        includes_h.write_text(content, encoding="utf-8")
        print("[OK] 已为 kernel_includes.h 中的 <linux/static_call.h> 添加 >= 5.10 保护。")

    # 2. preinit/common/preinit.h: 防止与 Makefile 传入的 -DKSU_NO_PREINIT 触发宏重定义错误
    preinit_h = ksu_dir / "preinit" / "common" / "preinit.h"
    if preinit_h.is_file():
        p_text = preinit_h.read_text(encoding="utf-8")
        old_preinit = (
            "#if !defined(CONFIG_ARM64) || !defined(KSU_CAN_USE_JUMP_LABEL)\n"
            "#define KSU_NO_PREINIT\n"
            "#endif"
        )
        new_preinit = (
            "#if !defined(CONFIG_ARM64) || !defined(KSU_CAN_USE_JUMP_LABEL)\n"
            "#ifndef KSU_NO_PREINIT\n"
            "#define KSU_NO_PREINIT\n"
            "#endif\n"
            "#endif"
        )
        if old_preinit in p_text:
            preinit_h.write_text(p_text.replace(old_preinit, new_preinit, 1), encoding="utf-8")
            print("[OK] 已为 preinit/common/preinit.h 的 KSU_NO_PREINIT 宏添加重复定义保护。")

    # 3. extension/kpm/kpm.c: Linux 4.19 的 access_ok 为 3 参数宏，改用内置的 ksu_access_ok 兼容宏
    kpm_c = ksu_dir / "extension" / "kpm" / "kpm.c"
    if kpm_c.is_file():
        k_text = kpm_c.read_text(encoding="utf-8")
        if "if (!access_ok(" in k_text:
            k_text = k_text.replace("if (!access_ok(", "if (!ksu_access_ok(")
            kpm_c.write_text(k_text, encoding="utf-8")
            print("[OK] 已将 extension/kpm/kpm.c 中的 2 参数 access_ok 替换为 ksu_access_ok。")

    # 4. Makefile: 放宽 CONFIG_CC_WERROR 下 4.19 条件编译产生的未使用变量警告（如 rules.c 中的 pol/old_pol）
    ksu_mk = ksu_dir / "Makefile"
    if ksu_mk.is_file():
        mk_text = ksu_mk.read_text(encoding="utf-8")
        extra_flags = "ccflags-y += -Wno-unused-variable -Wno-macro-redefined"
        if extra_flags not in mk_text:
            mk_text = mk_text.rstrip() + "\n" + extra_flags + "\n"
            ksu_mk.write_text(mk_text, encoding="utf-8")
            print("[OK] 已向 drivers/kernelsu/Makefile 追加 -Wno-unused-variable -Wno-macro-redefined。")


def main() -> int:
    if len(sys.argv) != 2:
        print(f"用法: {sys.argv[0]} <内核源码根目录>")
        return 1

    kernel_dir = Path(sys.argv[1]).resolve()
    if not kernel_dir.is_dir():
        print(f"[ERROR] 目录不存在：{kernel_dir}")
        return 1

    patch_reboot_c(kernel_dir)
    patch_nova_419_compat(kernel_dir)
    verify_existing_hooks(kernel_dir)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
