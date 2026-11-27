#!/usr/bin/env python3
"""
Xiaomi Pad 6 (pipa) Linux 4.19 精简核心版 SUSFS v2.4.0 移植脚本。

目标：
在保持 Linux 4.19 结构体 ABI 零破坏的前提下，将 sm8250_mod 原有的旧 SUSFS v1.5.7
升级对齐至 SukiSU Nova v3 (builtin 分支) 要求的 SUSFS v2.4.0 核心子集：
  - CONFIG_KSU_SUSFS (核心框架 + v2.4.0 supercall 通信 + TIF_PROC_UMOUNTED/NO_SU)
  - CONFIG_KSU_SUSFS_SUS_MOUNT (隐藏 KSU 挂载，复用 4.19 已验证稳定的 namespace 钩子)
  - CONFIG_KSU_SUSFS_SPOOF_UNAME (伪造 uname 版本字符串)
  - CONFIG_KSU_SUSFS_SPOOF_CMDLINE_OR_BOOTCONFIG (伪造 /proc/cmdline)
  - CONFIG_KSU_SUSFS_HIDE_KSU_SUSFS_SYMBOLS (从 /proc/kallsyms 隐藏 KSU/SUSFS 符号)
  - CONFIG_KSU_SUSFS_ENABLE_LOG (SUSFS 内核日志开关)
"""

from pathlib import Path
import re
import sys


def patch_susfs_headers_and_core(kernel_dir: Path, susfs_src_dir: Path) -> None:
    """替换 fs/susfs.c、include/linux/susfs.h、include/linux/susfs_def.h 并做 4.19 兼容适配。"""
    mapping = {
        susfs_src_dir / "fs" / "susfs.c": kernel_dir / "fs" / "susfs.c",
        susfs_src_dir / "include" / "linux" / "susfs.h": kernel_dir / "include" / "linux" / "susfs.h",
        susfs_src_dir / "include" / "linux" / "susfs_def.h": kernel_dir / "include" / "linux" / "susfs_def.h",
    }
    for src, dst in mapping.items():
        if not src.is_file():
            raise FileNotFoundError(f"未找到 SUSFS v2.4.0 源文件：{src}")
        dst.parent.mkdir(parents=True, exist_ok=True)
        dst.write_bytes(src.read_bytes())

    # 清理旧版 SUSFS 1.5.x 废弃文件
    for obsolete in (kernel_dir / "fs" / "sus_su.c", kernel_dir / "include" / "linux" / "sus_su.h"):
        if obsolete.exists():
            obsolete.unlink()

    # 1. susfs_def.h: 补充 4.19 必需头文件（cred.h/sched.h/jump_label.h）与向后兼容别名
    def_h = kernel_dir / "include" / "linux" / "susfs_def.h"
    def_txt = def_h.read_text(encoding="utf-8")
    if "<linux/cred.h>" not in def_txt:
        def_txt = def_txt.replace(
            "#include <linux/string.h>",
            "#include <linux/string.h>\n#include <linux/cred.h>\n#include <linux/sched.h>\n#include <linux/jump_label.h>",
            1,
        )
    compat_aliases = (
        "\n/* 4.19 sm8250_mod 挂载隐藏向后兼容别名 */\n"
        "#ifndef DEFAULT_SUS_MNT_ID\n"
        "#define DEFAULT_SUS_MNT_ID DEFAULT_KSU_MNT_ID\n"
        "#endif\n"
        "#ifndef DEFAULT_SUS_MNT_ID_FOR_KSU_PROC_UNSHARE\n"
        "#define DEFAULT_SUS_MNT_ID_FOR_KSU_PROC_UNSHARE 2000000001\n"
        "#endif\n"
        "#ifndef DEFAULT_SUS_MNT_GROUP_ID\n"
        "#define DEFAULT_SUS_MNT_GROUP_ID DEFAULT_KSU_MNT_GROUP_ID\n"
        "#endif\n"
    )
    if "DEFAULT_SUS_MNT_ID_FOR_KSU_PROC_UNSHARE" not in def_txt:
        def_txt = def_txt.replace("#endif // #ifndef KSU_SUSFS_DEF_H", compat_aliases + "\n#endif // #ifndef KSU_SUSFS_DEF_H", 1)
        def_h.write_text(def_txt, encoding="utf-8")

    # 2. susfs.h: 在 < 5.0 内核将 SUSFS_VARIANT 标记为 NON-GKI
    sus_h = kernel_dir / "include" / "linux" / "susfs.h"
    h_txt = sus_h.read_text(encoding="utf-8")
    if '#define SUSFS_VARIANT "GKI"' in h_txt:
        h_txt = h_txt.replace(
            '#define SUSFS_VARIANT "GKI"',
            '#if LINUX_VERSION_CODE < KERNEL_VERSION(5, 0, 0)\n'
            '#define SUSFS_VARIANT "NON-GKI"\n'
            '#else\n'
            '#define SUSFS_VARIANT "GKI"\n'
            '#endif',
            1,
        )
        sus_h.write_text(h_txt, encoding="utf-8")

    # 3. fs/susfs.c: 适配 Linux 4.19 的 struct fsnotify_ops.handle_event（5.9+ 才改为 handle_inode_event）
    sus_c = kernel_dir / "fs" / "susfs.c"
    c_txt = sus_c.read_text(encoding="utf-8")
    old_fsnotify = (
        "static const struct fsnotify_ops fsnotify_ops = {\n"
        "\t.handle_inode_event = susfs_handle_sdcard_inode_event,\n"
        "};"
    )
    new_fsnotify = (
        "#if LINUX_VERSION_CODE < KERNEL_VERSION(5, 9, 0)\n"
        "static int susfs_handle_sdcard_event(struct fsnotify_group *group,\n"
        "\t\t\t\t     struct inode *inode, u32 mask,\n"
        "\t\t\t\t     const void *data, int data_type,\n"
        "\t\t\t\t     const unsigned char *file_name, u32 cookie,\n"
        "\t\t\t\t     struct fsnotify_iter_info *iter_info)\n"
        "{\n"
        "\tif (!file_name || strcmp((const char *)file_name, \"Android\"))\n"
        "\t\treturn 0;\n"
        "\tif (test_and_set_bit(0, &sdcard_cleanup_scheduled))\n"
        "\t\treturn 0;\n"
        "\tSUSFS_LOGI(\"'%s' detected, mask: 0x%x\\n\", SDCARD_ANDROID_PATH, mask);\n"
        "\tSUSFS_LOGI(\"deferring cleanup for 5 seconds\\n\");\n"
        "\tqueue_delayed_work(system_unbound_wq, &sdcard_cleanup_dwork, 5 * HZ);\n"
        "\treturn 0;\n"
        "}\n"
        "static const struct fsnotify_ops fsnotify_ops = {\n"
        "\t.handle_event = susfs_handle_sdcard_event,\n"
        "};\n"
        "#else\n"
        "static const struct fsnotify_ops fsnotify_ops = {\n"
        "\t.handle_inode_event = susfs_handle_sdcard_inode_event,\n"
        "};\n"
        "#endif"
    )
    if old_fsnotify in c_txt:
        c_txt = c_txt.replace(old_fsnotify, new_fsnotify, 1)
        sus_c.write_text(c_txt, encoding="utf-8")
    elif "susfs_handle_sdcard_event" not in c_txt:
        raise RuntimeError("未能在 fs/susfs.c 匹配 fsnotify_ops.handle_inode_event")

    # 4. fs/Makefile: 为 susfs.o 放宽 Proton Clang 13 兼容的告警选项（避免 4.19 关闭部分子项触发 Werror）
    fs_mk = kernel_dir / "fs" / "Makefile"
    mk_txt = fs_mk.read_text(encoding="utf-8")
    extra_flag = "CFLAGS_susfs.o += -Wno-unused-variable -Wno-unused-function -Wno-error"
    if extra_flag not in mk_txt:
        mk_txt = mk_txt.rstrip() + "\n" + extra_flag + "\n"
        fs_mk.write_text(mk_txt, encoding="utf-8")

    print("[OK] 已更新 SUSFS v2.4.0 核心文件并注入 4.19 兼容定义。")


def patch_proc_cmdline(kernel_dir: Path) -> None:
    """对齐 fs/proc/cmdline.c 至 SUSFS v2.4.0 的 void susfs_spoof_cmdline_or_bootconfig() 与 static_key。"""
    f = kernel_dir / "fs" / "proc" / "cmdline.c"
    txt = f.read_text(encoding="utf-8")

    old_decl = (
        "#ifdef CONFIG_KSU_SUSFS_SPOOF_CMDLINE_OR_BOOTCONFIG\n"
        "extern int susfs_spoof_cmdline_or_bootconfig(struct seq_file *m);\n"
        "#endif"
    )
    new_decl = (
        "#ifdef CONFIG_KSU_SUSFS_SPOOF_CMDLINE_OR_BOOTCONFIG\n"
        "#include <linux/jump_label.h>\n"
        "extern struct static_key_false susfs_is_fake_cmdline_or_bootconfig_buffer_set;\n"
        "extern void susfs_spoof_cmdline_or_bootconfig(struct seq_file *m);\n"
        "#endif"
    )
    if old_decl in txt:
        txt = txt.replace(old_decl, new_decl, 1)

    old_call = (
        "#ifdef CONFIG_KSU_SUSFS_SPOOF_CMDLINE_OR_BOOTCONFIG\n"
        "\tif (!susfs_spoof_cmdline_or_bootconfig(m)) {\n"
        "\t\tseq_putc(m, '\\n');\n"
        "\t\treturn 0;\n"
        "\t}\n"
        "#endif"
    )
    new_call = (
        "#ifdef CONFIG_KSU_SUSFS_SPOOF_CMDLINE_OR_BOOTCONFIG\n"
        "\tif (static_branch_unlikely(&susfs_is_fake_cmdline_or_bootconfig_buffer_set)) {\n"
        "\t\tsusfs_spoof_cmdline_or_bootconfig(m);\n"
        "\t\tseq_putc(m, '\\n');\n"
        "\t\treturn 0;\n"
        "\t}\n"
        "#endif"
    )
    if old_call in txt:
        txt = txt.replace(old_call, new_call, 1)
    elif "susfs_is_fake_cmdline_or_bootconfig_buffer_set" not in txt:
        raise RuntimeError("未能匹配 fs/proc/cmdline.c 中的旧 SUSFS 钩子")

    f.write_text(txt, encoding="utf-8")
    print("[OK] 已升级 fs/proc/cmdline.c 至 SUSFS v2.4.0。")


def patch_proc_namespace(kernel_dir: Path) -> None:
    """升级 fs/proc_namespace.c 使其联动 SUSFS v2.4.0 的 susfs_is_hide_sus_mnts_for_non_su_procs_enabled。"""
    f = kernel_dir / "fs" / "proc_namespace.c"
    txt = f.read_text(encoding="utf-8")

    old_ext = (
        "#ifdef CONFIG_KSU_SUSFS_SUS_MOUNT\n"
        "extern bool susfs_is_current_ksu_domain(void);\n"
        "#endif"
    )
    new_ext = (
        "#ifdef CONFIG_KSU_SUSFS_SUS_MOUNT\n"
        "extern struct static_key_false susfs_is_hide_sus_mnts_for_non_su_procs_enabled;\n"
        "extern bool susfs_is_current_ksu_domain(void);\n"
        "#endif"
    )
    if old_ext in txt:
        txt = txt.replace(old_ext, new_ext, 1)

    old_check = "if (unlikely((r->mnt_id >= DEFAULT_SUS_MNT_ID) && !susfs_is_current_ksu_domain()))"
    new_check = (
        "if (static_branch_likely(&susfs_is_hide_sus_mnts_for_non_su_procs_enabled) && "
        "unlikely((r->mnt_id >= DEFAULT_SUS_MNT_ID) && !susfs_is_current_ksu_domain()))"
    )
    if old_check in txt:
        txt = txt.replace(old_check, new_check)
    elif "susfs_is_hide_sus_mnts_for_non_su_procs_enabled" not in txt:
        raise RuntimeError("未能匹配 fs/proc_namespace.c 中的旧 SUS_MOUNT 检查")

    f.write_text(txt, encoding="utf-8")
    print("[OK] 已升级 fs/proc_namespace.c 联动 SUSFS v2.4.0 隐藏挂载开关。")


def patch_kernel_sys(kernel_dir: Path) -> None:
    """向 kernel/sys.c 注入 ksu_handle_setresuid，并升级 newuname 使用 static_key 保护。"""
    f = kernel_dir / "kernel" / "sys.c"
    txt = f.read_text(encoding="utf-8")

    if "ksu_handle_setresuid" not in txt:
        m = re.search(
            r"(long\s+__sys_setresuid\s*\(\s*uid_t\s+ruid\s*,\s*uid_t\s+euid\s*,\s*uid_t\s+suid\s*\)\s*\{)",
            txt,
        )
        if not m:
            raise RuntimeError("未能在 kernel/sys.c 中匹配 __sys_setresuid")
        decl = (
            "#ifdef CONFIG_KSU_SUSFS\n"
            "extern int ksu_handle_setresuid(uid_t ruid, uid_t euid, uid_t suid);\n"
            "#endif\n\n"
        )
        # 在函数体内 kruid = make_kuid(ns, ruid); 之前插入调用
        anchor = re.search(r"(\n[ \t]*kruid\s*=\s*make_kuid\s*\()", txt[m.end() : m.end() + 600])
        if not anchor:
            raise RuntimeError("未能在 __sys_setresuid 中找到 kruid = make_kuid 锚点")
        insert_pos = m.end() + anchor.start()
        call = "\n#ifdef CONFIG_KSU_SUSFS\n\t(void)ksu_handle_setresuid(ruid, euid, suid);\n#endif\n"
        txt = txt[:insert_pos] + call + txt[insert_pos:]
        txt = txt[: m.start()] + decl + txt[m.start() :]

    # 升级 susfs_spoof_uname 调用添加 static_branch_likely 保护
    old_uname_decl = (
        "#ifdef CONFIG_KSU_SUSFS_SPOOF_UNAME\n"
        "extern void susfs_spoof_uname(struct new_utsname* tmp);\n"
        "#endif"
    )
    new_uname_decl = (
        "#ifdef CONFIG_KSU_SUSFS_SPOOF_UNAME\n"
        "extern struct static_key_false susfs_is_uname_spoof_buffer_set;\n"
        "extern void susfs_spoof_uname(struct new_utsname* tmp);\n"
        "#endif"
    )
    if old_uname_decl in txt:
        txt = txt.replace(old_uname_decl, new_uname_decl, 1)

    old_uname_call = (
        "#ifdef CONFIG_KSU_SUSFS_SPOOF_UNAME\n"
        "\tsusfs_spoof_uname(&tmp);\n"
        "#endif"
    )
    new_uname_call = (
        "#ifdef CONFIG_KSU_SUSFS_SPOOF_UNAME\n"
        "\tif (static_branch_likely(&susfs_is_uname_spoof_buffer_set))\n"
        "\t\tsusfs_spoof_uname(&tmp);\n"
        "#endif"
    )
    if old_uname_call in txt:
        txt = txt.replace(old_uname_call, new_uname_call, 1)

    f.write_text(txt, encoding="utf-8")
    print("[OK] 已升级 kernel/sys.c（注入 ksu_handle_setresuid 并对齐 spoof_uname）。")


def patch_fs_open(kernel_dir: Path) -> None:
    """升级 fs/open.c: 在 CONFIG_KSU_SUSFS 下通过 struct filename** 调用 ksu_handle_faccessat。"""
    f = kernel_dir / "fs" / "open.c"
    txt = f.read_text(encoding="utf-8")

    # 1. 确保包含 susfs_def.h
    if "<linux/susfs_def.h>" not in txt:
        txt = txt.replace(
            '#include "internal.h"',
            '#ifdef CONFIG_KSU_SUSFS\n#include <linux/susfs_def.h>\n#endif\n#include "internal.h"',
            1,
        )

    # 2. 移除旧 SYSCALL_DEFINE3(faccessat) 中的 2 参数/user-ptr 调用（避免与 CONFIG_KSU_SUSFS 签名冲突）
    old_sys_decl = re.compile(
        r"#ifdef CONFIG_KSU\s*\nextern int ksu_handle_faccessat\([^;]+;\s*\n#endif",
        re.MULTILINE,
    )
    txt = old_sys_decl.sub("", txt)
    old_sys_call = re.compile(
        r"#ifdef CONFIG_KSU\s*\n\s*ksu_handle_faccessat\(&dfd,\s*&filename,\s*&mode,\s*NULL\);\s*\n#endif\s*\n",
        re.MULTILINE,
    )
    txt = old_sys_call.sub("", txt)

    # 3. 在 do_faccessat 中注入 SUSFS v2.4.0 内联钩子
    if "__ksu_is_allow_uid_for_current" not in txt:
        m = re.search(r"long do_faccessat\(int dfd, const char __user \*filename, int mode\)\s*\{", txt)
        if not m:
            raise RuntimeError("未能在 fs/open.c 匹配 do_faccessat")

        ext_block = (
            "#ifdef CONFIG_KSU_SUSFS\n"
            "extern bool ksu_su_compat_enabled __read_mostly;\n"
            "extern bool __ksu_is_allow_uid_for_current(uid_t uid);\n"
            "extern int ksu_handle_faccessat(int *dfd, struct filename **filename, int *mode, int *__unused_flags);\n"
            "#endif\n\n"
        )
        # 在 do_faccessat 内找到 retry: 后的 res = user_path_at(dfd, filename, lookup_flags, &path);
        sub_end = min(len(txt), m.end() + 1800)
        call_pat = re.compile(r"([ \t]*res = user_path_at\(dfd, filename, lookup_flags, &path\);)")
        cm = call_pat.search(txt, m.end(), sub_end)
        if not cm:
            raise RuntimeError("未能在 do_faccessat 内找到 res = user_path_at(...)")

        hook_repl = (
            "#ifdef CONFIG_KSU_SUSFS\n"
            "\t{\n"
            "\t\tstruct filename *fname = getname_flags(filename, lookup_flags, NULL);\n"
            "\t\tif (!likely(susfs_is_current_proc_no_su()) && likely(ksu_su_compat_enabled)) {\n"
            "\t\t\tif (unlikely(__ksu_is_allow_uid_for_current(current_uid().val)))\n"
            "\t\t\t\tksu_handle_faccessat(&dfd, &fname, &mode, NULL);\n"
            "\t\t}\n"
            "\t\tres = filename_lookup(dfd, fname, lookup_flags, &path, NULL);\n"
            "\t}\n"
            "#else\n"
            "\tres = user_path_at(dfd, filename, lookup_flags, &path);\n"
            "#endif"
        )
        txt = txt[: cm.start()] + hook_repl + txt[cm.end() :]
        txt = txt[: m.start()] + ext_block + txt[m.start() :]

    f.write_text(txt, encoding="utf-8")
    print("[OK] 已升级 fs/open.c（do_faccessat 使用 struct filename** 对齐 SUSFS v2.4.0）。")


def patch_fs_stat(kernel_dir: Path) -> None:
    """升级 fs/stat.c: 在 CONFIG_KSU_SUSFS 下于 vfs_statx 中通过 struct filename** 调用 ksu_handle_stat。"""
    f = kernel_dir / "fs" / "stat.c"
    txt = f.read_text(encoding="utf-8")

    if "<linux/susfs_def.h>" not in txt or "#ifdef CONFIG_KSU_SUSFS\n#include <linux/susfs_def.h>" not in txt:
        txt = txt.replace(
            '#include "internal.h"',
            '#ifdef CONFIG_KSU_SUSFS\n#include <linux/susfs_def.h>\n#endif\n#include "internal.h"',
            1,
        )

    # 移除旧 newfstatat 中的 user-ptr ksu_handle_stat 调用与声明
    txt = re.sub(
        r"#ifdef CONFIG_KSU\s*\nextern int ksu_handle_stat\([^;]+;\s*\n#endif",
        "",
        txt,
        flags=re.MULTILINE,
    )
    txt = re.sub(
        r"#ifdef CONFIG_KSU\s*\n\s*ksu_handle_stat\(&dfd,\s*&filename,\s*&flag\);[^\n]*\n#endif\s*\n",
        "",
        txt,
        flags=re.MULTILINE,
    )

    if "__ksu_is_allow_uid_for_current" not in txt:
        m = re.search(r"int vfs_statx\(int dfd, const char __user \*filename, int flags,", txt)
        if not m:
            raise RuntimeError("未能在 fs/stat.c 匹配 vfs_statx")

        ext_block = (
            "#ifdef CONFIG_KSU_SUSFS\n"
            "extern int filename_lookup(int dfd, struct filename *name, unsigned flags, struct path *path, struct path *root);\n"
            "extern bool ksu_su_compat_enabled __read_mostly;\n"
            "extern bool __ksu_is_allow_uid_for_current(uid_t uid);\n"
            "extern int ksu_handle_stat(int *dfd, struct filename **filename, int *flags);\n"
            "#endif\n\n"
        )
        cm = re.search(r"([ \t]*error = user_path_at\(dfd, filename, lookup_flags, &path\);)", txt[m.end() : m.end() + 1200])
        if not cm:
            raise RuntimeError("未能在 vfs_statx 中找到 error = user_path_at(...)")
        pos_s = m.end() + cm.start()
        pos_e = m.end() + cm.end()

        hook_repl = (
            "#ifdef CONFIG_KSU_SUSFS\n"
            "\t{\n"
            "\t\tstruct filename *fname = getname_flags(filename, lookup_flags, NULL);\n"
            "\t\tif (!likely(susfs_is_current_proc_no_su()) && likely(ksu_su_compat_enabled)) {\n"
            "\t\t\tif (unlikely(__ksu_is_allow_uid_for_current(current_uid().val)))\n"
            "\t\t\t\tksu_handle_stat(&dfd, &fname, &flags);\n"
            "\t\t}\n"
            "\t\terror = filename_lookup(dfd, fname, lookup_flags, &path, NULL);\n"
            "\t}\n"
            "#else\n"
            "\terror = user_path_at(dfd, filename, lookup_flags, &path);\n"
            "#endif"
        )
        txt = txt[:pos_s] + hook_repl + txt[pos_e:]
        txt = txt[: m.start()] + ext_block + txt[m.start() :]

    f.write_text(txt, encoding="utf-8")
    print("[OK] 已升级 fs/stat.c（vfs_statx 使用 struct filename** 对齐 SUSFS v2.4.0）。")


def patch_fs_exec(kernel_dir: Path) -> None:
    """升级 fs/exec.c: 在 __do_execve_file 中对接 SUSFS v2.4.0 的 sucompat + post_execveat 钩子。"""
    f = kernel_dir / "fs" / "exec.c"
    txt = f.read_text(encoding="utf-8")

    if "<linux/susfs_def.h>" not in txt:
        txt = txt.replace(
            "#include <linux/uaccess.h>",
            "#ifdef CONFIG_KSU_SUSFS\n#include <linux/susfs_def.h>\n#endif\n#include <linux/uaccess.h>",
            1,
        )

    # 在旧的 do_execve / compat_do_execve 钩子外再确保不重复执行：直接将旧 #ifdef CONFIG_KSU 改为 #if defined(CONFIG_KSU) && !defined(CONFIG_KSU_SUSFS)
    txt = txt.replace("#ifdef CONFIG_KSU\n", "#if defined(CONFIG_KSU) && !defined(CONFIG_KSU_SUSFS)\n")

    if "ksu_handle_post_execveat_sucompat" not in txt:
        m = re.search(
            r"(static int __do_execve_file\s*\(\s*int fd\s*,\s*struct filename \*filename\s*,[\s\S]*?\{)",
            txt,
        )
        if not m:
            raise RuntimeError("未能在 fs/exec.c 中匹配 __do_execve_file")

        ext_block = (
            "#ifdef CONFIG_KSU_SUSFS\n"
            "extern bool ksu_su_compat_enabled __read_mostly;\n"
            "extern struct static_key_true susfs_is_sdcard_android_data_not_decrypted;\n"
            "extern int ksu_handle_execveat(int *fd, struct filename **filename_ptr, void *argv, void *envp, int *flags);\n"
            "extern int ksu_handle_execveat_sucompat(int *fd, struct filename **filename_ptr, void *argv, void *envp, int *flags);\n"
            "extern int ksu_handle_post_execveat_sucompat(int *fd, struct filename **filename_ptr, void *argv, void *envp, int *flags, int *retval);\n"
            "#endif\n\n"
        )

        # 在函数内找到 if (IS_ERR(filename)) 之后注入前置钩子，以及 exec_binprm(bprm); 之后注入后置钩子
        body_window = txt[m.end() : m.end() + 4500]
        is_err_m = re.search(r"(if\s*\(\s*IS_ERR\s*\(\s*filename\s*\)\s*\)\s*\n\s*return PTR_ERR\s*\(\s*filename\s*\)\s*;)", body_window)
        exec_m = re.search(r"([ \t]*retval = exec_binprm\(bprm\);)", body_window)
        if not is_err_m or not exec_m:
            raise RuntimeError("未能在 __do_execve_file 中找到 IS_ERR(filename) 或 exec_binprm(bprm) 锚点")

        decl_local = "\n#ifdef CONFIG_KSU_SUSFS\n\tbool is_su_session = false;\n#endif"
        pre_hook = (
            "\n#ifdef CONFIG_KSU_SUSFS\n"
            "\tif (!file && !likely(susfs_is_current_proc_no_su()) && likely(ksu_su_compat_enabled)) {\n"
            "\t\tif (static_branch_unlikely(&susfs_is_sdcard_android_data_not_decrypted)) {\n"
            "\t\t\tis_su_session = !ksu_handle_execveat(&fd, &filename, &argv, &envp, &flags);\n"
            "\t\t} else {\n"
            "\t\t\tis_su_session = !ksu_handle_execveat_sucompat(&fd, &filename, &argv, &envp, &flags);\n"
            "\t\t}\n"
            "\t}\n"
            "#endif\n"
        )
        post_hook = (
            "\n#ifdef CONFIG_KSU_SUSFS\n"
            "\tif (unlikely(is_su_session))\n"
            "\t\t(void)ksu_handle_post_execveat_sucompat(&fd, &filename, &argv, &envp, &flags, &retval);\n"
            "#endif"
        )

        # 从后往前插入保证索引不漂移
        exec_end = m.end() + exec_m.end()
        err_end = m.end() + is_err_m.end()
        txt = txt[:exec_end] + post_hook + txt[exec_end:]
        txt = txt[:err_end] + pre_hook + txt[err_end:]
        # 在函数开头声明局部变量（放在 struct linux_binprm *bprm; 之后）
        bprm_m = re.search(r"([ \t]*int retval;)", txt[m.end() : m.end() + 400])
        if not bprm_m:
            raise RuntimeError("未能在 __do_execve_file 中找到 int retval; 声明")
        bprm_end = m.end() + bprm_m.end()
        txt = txt[:bprm_end] + decl_local + txt[bprm_end:]
        txt = txt[: m.start()] + ext_block + txt[m.start() :]

    f.write_text(txt, encoding="utf-8")
    print("[OK] 已升级 fs/exec.c（__do_execve_file 对齐 SUSFS v2.4.0）。")


def patch_fs_notify_fdinfo_and_proc_fd_and_statfs(kernel_dir: Path) -> None:
    """升级 fs/notify/fdinfo.c、fs/proc/fd.c、fs/statfs.c 中旧 SUSFS v1.5.7 残留宏至 v2.4.0。"""
    # 1. fs/notify/fdinfo.c: 仅在同时开启 SUS_MOUNT 和 SUS_KSTAT 时编译 kstat fdinfo 伪装分支
    fdinfo_c = kernel_dir / "fs" / "notify" / "fdinfo.c"
    txt = fdinfo_c.read_text(encoding="utf-8")
    old_block = (
        "#ifdef CONFIG_KSU_SUSFS_SUS_MOUNT\n"
        "\t\tif (likely(current->susfs_task_state & TASK_STRUCT_NON_ROOT_USER_APP_PROC) &&\n"
        "\t\t\t\tunlikely(inode->i_state & INODE_STATE_SUS_KSTAT)) {"
    )
    new_block = (
        "#if defined(CONFIG_KSU_SUSFS_SUS_MOUNT) && defined(CONFIG_KSU_SUSFS_SUS_KSTAT)\n"
        "\t\tif (susfs_is_current_proc_umounted_app() &&\n"
        "\t\t\t\tunlikely(inode->i_mapping && test_bit(AS_FLAGS_SUS_KSTAT, &inode->i_mapping->flags))) {"
    )
    if old_block in txt:
        txt = txt.replace(old_block, new_block, 1)
    elif "TASK_STRUCT_NON_ROOT_USER_APP_PROC" in txt:
        raise RuntimeError("未能匹配 fs/notify/fdinfo.c 中的旧 SUSFS 宏")
    fdinfo_c.write_text(txt, encoding="utf-8")

    # 2. fs/proc/fd.c: 使用 susfs_is_current_proc_umounted_app() 替代旧 susfs_task_state
    procfd_c = kernel_dir / "fs" / "proc" / "fd.c"
    txt = procfd_c.read_text(encoding="utf-8")
    old_pfd = "if (likely(current->susfs_task_state & TASK_STRUCT_NON_ROOT_USER_APP_PROC) &&"
    if old_pfd in txt:
        txt = txt.replace(old_pfd, "if (susfs_is_current_proc_umounted_app() &&")
    procfd_c.write_text(txt, encoding="utf-8")

    # 3. fs/statfs.c: 替换为 v2.4.0 的 susfs_is_current_proc_umounted_app() 与 AS_FLAGS_SUS_MOUNT
    statfs_c = kernel_dir / "fs" / "statfs.c"
    txt = statfs_c.read_text(encoding="utf-8")
    txt = txt.replace(
        "if (likely(current->susfs_task_state & TASK_STRUCT_NON_ROOT_USER_APP_PROC))",
        "if (susfs_is_current_proc_umounted_app())",
    )
    txt = txt.replace(
        "if (unlikely(s->s_root->d_inode->i_state & INODE_STATE_SUS_MOUNT))",
        "if (unlikely(s->s_root->d_inode->i_mapping && test_bit(AS_FLAGS_SUS_MOUNT, &s->s_root->d_inode->i_mapping->flags)))",
    )
    statfs_c.write_text(txt, encoding="utf-8")
    print("[OK] 已升级 fs/notify/fdinfo.c、fs/proc/fd.c、fs/statfs.c 至 SUSFS v2.4.0 宏。")


def patch_filename_lookup_and_sulog(kernel_dir: Path) -> None:
    """导出 4.19 fs/namei.c 的 filename_lookup 给 open.c/stat.c，并修复 sulog/event.c 的 4.19 strncpy 调用。"""
    # 1. fs/namei.c: 取消 filename_lookup 的 static 修饰，与 Linux 5.10+ 一致
    namei_c = kernel_dir / "fs" / "namei.c"
    n_txt = namei_c.read_text(encoding="utf-8")
    old_fn = "static int filename_lookup(int dfd, struct filename *name, unsigned flags,"
    new_fn = "int filename_lookup(int dfd, struct filename *name, unsigned flags,"
    if old_fn in n_txt:
        namei_c.write_text(n_txt.replace(old_fn, new_fn, 1), encoding="utf-8")

    # 2. fs/internal.h: 添加 filename_lookup 函数原型声明
    internal_h = kernel_dir / "fs" / "internal.h"
    ih_txt = internal_h.read_text(encoding="utf-8")
    decl = "extern int filename_lookup(int dfd, struct filename *name, unsigned flags, struct path *path, struct path *root);"
    if "filename_lookup(" not in ih_txt:
        internal_h.write_text(ih_txt.rstrip() + "\n" + decl + "\n", encoding="utf-8")

    # 3. drivers/kernelsu/sulog/event.c: 4.19 无 strncpy_from_user_nofault，统一替换为内置兼容函数 ksu_strncpy_from_user_nofault
    event_c = kernel_dir / "drivers" / "kernelsu" / "sulog" / "event.c"
    if event_c.is_file():
        e_txt = event_c.read_text(encoding="utf-8")
        new_e_txt, n_sub = re.subn(
            r"(?<![a-zA-Z0-9_])strncpy_from_user_nofault\(",
            "ksu_strncpy_from_user_nofault(",
            e_txt,
        )
        if n_sub > 0:
            event_c.write_text(new_e_txt, encoding="utf-8")
            print(f"[OK] 已将 sulog/event.c 中 {n_sub} 处裸 strncpy_from_user_nofault 替换为 ksu_strncpy_from_user_nofault。")

    # 4. drivers/tty/pty.c: 开启 CONFIG_KSU_SUSFS 时 SukiSU Nova 不编译旧版 dead code ksu_handle_devpts，避免链接未定义
    pty_c = kernel_dir / "drivers" / "tty" / "pty.c"
    if pty_c.is_file():
        p_txt = pty_c.read_text(encoding="utf-8")
        if "#ifdef CONFIG_KSU\n" in p_txt and "ksu_handle_devpts" in p_txt:
            p_txt = p_txt.replace("#ifdef CONFIG_KSU\n", "#if defined(CONFIG_KSU) && !defined(CONFIG_KSU_SUSFS)\n")
            pty_c.write_text(p_txt, encoding="utf-8")
            print("[OK] 已屏蔽 drivers/tty/pty.c 在 CONFIG_KSU_SUSFS 下的旧 ksu_handle_devpts 引用。")

    print("[OK] 已导出 fs/namei.c::filename_lookup 并修复 sulog/event.c 与 pty.c 的 4.19 兼容调用。")


def main() -> int:
    if len(sys.argv) != 3:
        print(f"用法: {sys.argv[0]} <内核源码根目录> <susfs4ksu/kernel_patches 目录>")
        return 1

    kernel_dir = Path(sys.argv[1]).resolve()
    susfs_src_dir = Path(sys.argv[2]).resolve()
    if not kernel_dir.is_dir() or not susfs_src_dir.is_dir():
        print("[ERROR] 输入目录不存在")
        return 1

    patch_susfs_headers_and_core(kernel_dir, susfs_src_dir)
    patch_proc_cmdline(kernel_dir)
    patch_proc_namespace(kernel_dir)
    patch_kernel_sys(kernel_dir)
    patch_fs_open(kernel_dir)
    patch_fs_stat(kernel_dir)
    patch_fs_exec(kernel_dir)
    patch_fs_notify_fdinfo_and_proc_fd_and_statfs(kernel_dir)
    patch_filename_lookup_and_sulog(kernel_dir)
    print("[OK] 全部 SUSFS v2.4.0 精简核心 4.19 移植补丁应用完毕！")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
