#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""把 Wine 11.6 的 ICU 导出层同步进低于 10.20 的 Wine/Proton 源码树。

背景（wine-mirror/wine @ wine-11.6 = 6e073d28dee3）:
  Wine 11.6 的 icu.dll 是「真实实现」，由 dlls/icu/icu.spec 的 cdecl/varargs
  导出 + libs/icucommon(libicucommon.a) + libs/icui18n(libicui18n.a) 静态链接构成，
  依赖 Wine 11.x 才有的 C++/PE 工具链：
    * configure 的 enable_cplusplus / CXX_PE_LIBS
    * libs/c++(libc++) 与 libs/c++abi
    * tools/makedep 对 .cpp 源文件的 PE 编译支持
  这些在 Wine <= 10.20 的源码树里完全不存在（10.20 的 dlls/icu 只是
  `EXTRADLLFLAGS = -Wb,--prefer-native` 的空壳 + 大量 `@ stub`），
  因此 11.6 的 ICU 实现无法原样回移到旧树。

本注入器做的是该约束下可行且无构建风险的部分：
  1) 写入 11.6 的完整 ICU 导出表（1059 项，按官方顺序；真实函数降级为 `@ stub`），
     使旧树的 icu.dll 具备与 Windows 11 / Wine 11.6 完全一致的导出面。
  2) 写入 stub 形态的 dlls/icu/Makefile.in（`-Wb,--prefer-native`）：
     prefix 里存在原生 icu.dll 时优先使用原生实现，否则加载可用的 stub，
     不再出现「module not found」。
  3) 对完全没有 dlls/icu 的旧树（9.0/10.0 系）补上 configure / configure.ac 注册，
     让构建系统真正编译并安装这个 icu.dll。

幂等：重复执行输出 `already`。版本 >= 10.20 或已带真实 ICU 实现的源码树输出 `skip`。

用法:
    python3 inject_wine_icu_spec.py <wine-src-root>
最后一行为 injected / already / skip。
"""

import os
import re
import sys

MIN_VERSION = (10, 20)
SPEC_SRC = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                        "wine-11.6-icu-stub.spec")

MAKEFILE_IN = """MODULE    = icu.dll
IMPORTLIB = icu
EXTRADLLFLAGS = -Wb,--prefer-native
"""

CONFIGURE_LINE = "wine_fn_config_makefile dlls/icu enable_icu"
CONFIGURE_AC_LINE = "WINE_CONFIG_MAKEFILE(dlls/icu)"

FUNC_RE = re.compile(
    r"^@\s+(cdecl|stdcall|varargs|thiscall|fastcall|extern)\s+")


def log(msg):
    print(msg)


def read_text(path):
    with open(path, "rb") as f:
        return f.read().decode("utf-8", "surrogateescape")


def write_text(path, data):
    with open(path, "wb") as f:
        f.write(data.encode("utf-8", "surrogateescape"))


def parse_version(root):
    path = os.path.join(root, "VERSION")
    if not os.path.isfile(path):
        return None
    raw = read_text(path).strip()
    # Wine 源码树的 VERSION 内容是 "Wine version 10.15"（前 13 字符为前缀），
    # Proton/部分分支可能是 "wine-10.15" 或纯 "10.15"。统一提取首个 X.Y。
    m = re.search(r"(\d+)\.(\d+)", raw[:60])
    if not m:
        return None
    return (int(m.group(1)), int(m.group(2)))


def has_real_icu(root):
    """上游 11.x 的真实 ICU 实现是否存在。"""
    if not os.path.isfile(os.path.join(root, "libs", "icucommon", "Makefile.in")):
        return False
    if not os.path.isfile(os.path.join(root, "libs", "icui18n", "Makefile.in")):
        return False
    spec = os.path.join(root, "dlls", "icu", "icu.spec")
    if os.path.isfile(spec):
        for line in read_text(spec).splitlines():
            if FUNC_RE.match(line):
                return True
    return False


def count_exports(text):
    return sum(1 for line in text.splitlines() if line.startswith("@ "))


def ensure_spec(root):
    """写入 dlls/icu/{Makefile.in,icu.spec}；返回是否有改动。"""
    with open(SPEC_SRC, "r", encoding="utf-8") as f:
        spec = f.read()

    dll_dir = os.path.join(root, "dlls", "icu")
    existing = os.path.join(dll_dir, "icu.spec")
    if os.path.isfile(existing):
        cur = read_text(existing)
        # 防降级：现有导出表比 11.6 更丰富时保持原样
        if count_exports(cur) > count_exports(spec):
            log("dlls/icu/icu.spec: 现有导出表更丰富（%d > %d），保持原样"
                % (count_exports(cur), count_exports(spec)))
            return False

    if not os.path.isdir(dll_dir):
        os.makedirs(dll_dir)
        log("mkdir dlls/icu")

    changed = False
    for name, content in (("Makefile.in", MAKEFILE_IN), ("icu.spec", spec)):
        path = os.path.join(dll_dir, name)
        if os.path.isfile(path):
            cur = read_text(path)
            if cur == content:
                log("dlls/icu/%s: 已是 11.6 导出层" % name)
                continue
            backup_reason = "updated"
        else:
            backup_reason = "created"
        write_text(path, content)
        log("dlls/icu/%s: %s (%d 字节)" % (name, backup_reason, len(content)))
        changed = True
    return changed


def insert_sorted(lines, prefix, new_line, key):
    """在 prefix 开头的行块里，按 key 的字典序插入 new_line。"""
    idx = [i for i, l in enumerate(lines) if l.startswith(prefix)]
    if not idx:
        return None
    for i in idx:
        name = key(lines[i])
        if name is not None and name > "dlls/icu":
            lines.insert(i, new_line)
            return i
    lines.insert(idx[-1] + 1, new_line)
    return idx[-1] + 1


def registered(text):
    return re.search(r"(?<![\w/.-])dlls/icu(?=[\s\n])", text) is not None


def ensure_configure_ac(root):
    path = os.path.join(root, "configure.ac")
    if not os.path.isfile(path):
        log("configure.ac: 缺失，跳过注册")
        return False
    text = read_text(path)
    if CONFIGURE_AC_LINE in text:
        return False
    lines = text.split("\n")
    pos = insert_sorted(
        lines,
        "WINE_CONFIG_MAKEFILE(dlls/",
        CONFIGURE_AC_LINE,
        lambda l: l.split("(", 1)[1].split(")", 1)[0]
        if l.startswith("WINE_CONFIG_MAKEFILE(dlls/") else None,
    )
    if pos is None:
        # 没有可参照的 dlls 列表：插到第一条 WINE_CONFIG_MAKEFILE 之前
        for i, l in enumerate(lines):
            if l.startswith("WINE_CONFIG_MAKEFILE("):
                lines.insert(i, CONFIGURE_AC_LINE)
                pos = i
                break
    if pos is None:
        log("configure.ac: 未找到 WINE_CONFIG_MAKEFILE 列表，跳过注册")
        return False
    write_text(path, "\n".join(lines))
    log("configure.ac: 注册 WINE_CONFIG_MAKEFILE(dlls/icu)")
    return True


def ensure_configure(root):
    path = os.path.join(root, "configure")
    if not os.path.isfile(path):
        log("configure: 缺失（可能是未生成 configure 的树），跳过注册")
        return False
    text = read_text(path)
    if registered(text):
        return False
    lines = text.split("\n")
    pos = insert_sorted(
        lines,
        "wine_fn_config_makefile dlls/",
        CONFIGURE_LINE,
        lambda l: l.split()[1] if len(l.split()) > 1 else None,
    )
    if pos is None:
        log("configure: 未找到 wine_fn_config_makefile dlls/ 列表，跳过注册")
        return False
    write_text(path, "\n".join(lines))
    log("configure: 注册 " + CONFIGURE_LINE)
    return True


def main():
    if len(sys.argv) < 2:
        log("usage: inject_wine_icu_spec.py <wine-src-root>")
        print("skip")
        return 2

    root = os.path.abspath(sys.argv[1])
    if not os.path.isdir(os.path.join(root, "dlls")):
        log("不是 Wine 源码树: " + root)
        print("skip")
        return 0

    version = parse_version(root)
    log("Wine source: %s" % root)
    log("VERSION: %s" % ("%d.%d" % version if version else "unknown"))

    if version and version >= MIN_VERSION:
        log("Wine >= %d.%d：上游已具备 ICU 支持，跳过" % MIN_VERSION)
        print("skip")
        return 0

    if has_real_icu(root):
        log("源码树已带 Wine 11.x 真实 ICU 实现（libs/icucommon + 真实导出），跳过")
        print("skip")
        return 0

    if not os.path.isfile(SPEC_SRC):
        log("缺少导出表模板: " + SPEC_SRC)
        print("skip")
        return 0

    changed = ensure_spec(root)
    changed = ensure_configure_ac(root) or changed
    changed = ensure_configure(root) or changed

    if changed:
        print("injected")
    else:
        print("already")
    return 0


if __name__ == "__main__":
    sys.exit(main())
