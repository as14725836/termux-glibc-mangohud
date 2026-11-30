#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Apply as14725836/wine@643ba914 (CPU topology from process affinity) branch-agnostically.

Upstream patch only touches dlls/ntdll/unix/system.c and relies on configure.ac
already defining HAVE_SCHED_SETAFFINITY. Some branches in this workflow (Wine 9/10
tags, wine-tkg, custom forks) lack that configure check, so we add it here too,
otherwise the whole #ifdef block would be compiled out and the patch would be a no-op.
"""
import io, os, re, sys

MARK = "termux_cpu_topology_from_affinity"
HDR_RE = re.compile(r"(#[ \t]*include[ \t]*<sys/resource\.h>[ \t]*\n#[ \t]*endif[ \t]*\n)")
HDR_BLOCK = ("#ifdef HAVE_SCHED_SETAFFINITY\n# include <sched.h>\n#endif\n")
SCHED_INC_RE = re.compile(r"#[ \t]*include[ \t]*<sched\.h>")

RETURN_OLD = (
    "    if (!env_override)\n"
    "        return;\n"
)
RETURN_NEW = (
    "    if (!env_override)\n"
    "    {\n"
    "#ifdef HAVE_SCHED_SETAFFINITY\n"
    "        /* termux_cpu_topology_from_affinity: map guest CPUs to usable host CPUs */\n"
    "        const unsigned int mask_bits = sizeof(ULONG_PTR) * 8;\n"
    "        ULONG_PTR allowed = 0;\n"
    "        cpu_set_t set;\n"
    "        unsigned int count = 0, cpu;\n"
    "\n"
    "        if (sched_getaffinity( 0, sizeof(set), &set )) return;\n"
    "\n"
    "        for (cpu = 0; cpu < MAXIMUM_PROCESSORS && cpu < mask_bits; cpu++)\n"
    "        {\n"
    "            if (!CPU_ISSET( cpu, &set )) continue;\n"
    "            allowed |= (ULONG_PTR)1 << cpu;\n"
    "            count++;\n"
    "        }\n"
    "        if (!count) return;\n"
    "\n"
    "        /* keep the existing host CPU numbering when it is already 0..count-1 */\n"
    "        if (allowed != ((count == mask_bits) ? ~(ULONG_PTR)0 : ((ULONG_PTR)1 << count) - 1))\n"
    "        {\n"
    "            cpu_override.mapping.cpu_count = count;\n"
    "            count = 0;\n"
    "            for (cpu = 0; cpu < MAXIMUM_PROCESSORS && cpu < mask_bits; cpu++)\n"
    "            {\n"
    "                if (!CPU_ISSET( cpu, &set )) continue;\n"
    "                cpu_override.mapping.host_cpu_id[count] = cpu;\n"
    "                cpu_override.siblings_mask[count] = (ULONG_PTR)1 << count;\n"
    "                count++;\n"
    "            }\n"
    "            goto done;\n"
    "        }\n"
    "#endif\n"
    "        return;\n"
    "    }\n"
)
# Some forks already have braces around the early return.
RETURN_OLD2 = (
    "    if (!env_override)\n"
    "    {\n"
    "        return;\n"
    "    }\n"
)
# Fallback anchor removed: this patch touches cpu_override internals and must not
# guess a different source layout.
BODY = RETURN_NEW[len("    if (!env_override)\n"):]

CONF_OLD = "AC_CHECK_HEADERS([sched.h"  # best-effort anchor; we append a standalone check below
CONF_CHECK = """
dnl termux_cpu_topology_from_affinity: needed by ntdll system.c sched_getaffinity()
AC_CACHE_CHECK([for sched_setaffinity],wine_cv_have_sched_setaffinity,
[AC_TRY_LINK([#include <sched.h>], [[sched_setaffinity(0, 0, 0);]],
  [wine_cv_have_sched_setaffinity=yes],[wine_cv_have_sched_setaffinity=no]))])
if test "$wine_cv_have_sched_setaffinity" = "yes"
then
  AC_DEFINE(HAVE_SCHED_SETAFFINITY, 1, [Define to 1 if you have the 'sched_setaffinity' function.])
fi
"""


def patch_system(text):
    if MARK in text:
        return text, "already"
    out = text
    # 1) header: insert after sys/resource.h +#endif, tolerant of "# include" style.
    if not SCHED_INC_RE.search(out):
        m = HDR_RE.search(out)
        if m:
            out = out[:m.end()] + HDR_BLOCK + out[m.end():]
    # 2) early return
    if RETURN_OLD in out:
        out = out.replace(RETURN_OLD, RETURN_NEW, 1)
    elif RETURN_OLD2 in out:
        out = out.replace(RETURN_OLD2, "    if (!env_override)\n" + BODY, 1)
    else:
        return text, "no-match"
    if MARK not in out:
        return text, "no-match"
    return out, "injected"


def patch_configure(text):
    if "HAVE_SCHED_SETAFFINITY" in text:
        return text, "already"
    check = CONF_CHECK.strip("\n") + "\n"
    m = re.search(r"^AC_OUTPUT\b.*$", text, re.M)
    if m:
        # AC_OUTPUT must stay last in configure.ac.
        out = text[:m.start()] + check + text[m.start():]
    else:
        out = text.rstrip("\n") + "\n" + check
    return out, "injected"


def main():
    root = sys.argv[1] if len(sys.argv) > 1 else os.getcwd()
    sysc = os.path.join(root, "dlls", "ntdll", "unix", "system.c")
    conf = os.path.join(root, "configure.ac")
    if not os.path.isfile(sysc):
        print("system: no-match (file missing)")
        print("no-match")
        return 2
    text = io.open(sysc, encoding="utf-8", errors="surrogateescape").read()
    out, st = patch_system(text)
    print("system:", st)
    if st == "injected":
        io.open(sysc, "w", encoding="utf-8", errors="surrogateescape").write(out)

    # Only modify configure.ac when system.c actually matched; otherwise a no-op
    # source would still make the step report injected.
    cst = "skip"
    if st == "injected" and os.path.isfile(conf):
        ctext = io.open(conf, encoding="utf-8", errors="surrogateescape").read()
        cout, cst = patch_configure(ctext)
        print("configure:", cst)
        if cst == "injected":
            io.open(conf, "w", encoding="utf-8", errors="surrogateescape").write(cout)
    else:
        if st == "already":
            print("configure: skip (system already patched)")
        elif not os.path.isfile(conf):
            print("configure: skip (configure.ac missing)")
        else:
            print("configure: skip (system no-match)")

    if st == "injected" or cst == "injected":
        print("injected")
    elif st == "no-match":
        print("no-match")
    else:
        print("already")
    return 0


if __name__ == "__main__":
    sys.exit(main())
