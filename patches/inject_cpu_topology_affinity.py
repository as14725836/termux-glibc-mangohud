#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Apply as14725836/wine@643ba914 (CPU topology from process affinity) branch-agnostically.

Two source layouts are supported:

1. Trees with the newer cpu_override infrastructure receive the upstream logic:
   when WINE_CPU_TOPOLOGY is unset and the affinity mask is not 0..count-1, build
   cpu_override from sched_getaffinity().

2. Older Wine trees without cpu_override receive an equivalent fallback: every
   logical processor mask generated from sysfs is remapped from host CPU numbers
   to guest CPU numbers 0..count-1 using sched_getaffinity().  cpu_count itself
   is intentionally left at the host value: get_system_affinity_mask() is built
   from it, and shrinking it would intersect the host-numbered process affinity
   mask to zero (breaking GetProcessAffinityMask() for KiriKiri and similar
   applications).  Set WINE_CPU_TOPOLOGY at runtime to bypass this fallback.
configure.ac is updated when HAVE_SCHED_SETAFFINITY is absent, otherwise the
compiled code would be guarded out.

The script is applied to every wine branch built by termux-glibc-wine.yml
(staging, staging-tkg, staging-tkg-fsync, vanilla, ge-proton,
proton-9.0-x86_64), so both layout paths must keep the invariant above; a
regression fails the injection instead of shipping the bug on one branch.
"""
import io, os, re, sys

MARK = "termux_cpu_topology_from_affinity"

HDR_RE = re.compile(r"(#[ \t]*include[ \t]*<sys/resource\.h>[ \t]*\n#[ \t]*endif[ \t]*\n)")
HDR_BLOCK = "#ifdef HAVE_SCHED_SETAFFINITY\n# include <sched.h>\n#endif\n"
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
RETURN_OLD2 = (
    "    if (!env_override)\n"
    "    {\n"
    "        return;\n"
    "    }\n"
)
BODY = RETURN_NEW[len("    if (!env_override)\n"):]

FALLBACK_ANCHOR = "static ULONG_PTR system_cpu_mask;\n"

# Invariant for every branch that takes the fallback path: cpu_count /
# peb->NumberOfProcessors must stay at the host value.  Whenever this invariant
# is broken the build fails loudly instead of shipping a wine whose
# GetProcessAffinityMask() intersects the host-numbered affinity mask to zero.
COUNT_GUARD = "Keep the host CPU count."
COUNT_SHRINK = (
    "cpu_count = termux_cpu_affinity_count",
    "peb->NumberOfProcessors = termux_cpu_affinity_count",
)


def fallback_invariants_ok(text):
    """True when the injected fallback never shrinks the cpu count."""
    return COUNT_GUARD in text and not any(p in text for p in COUNT_SHRINK)
FALLBACK_HELPER = """
/* termux_cpu_topology_from_affinity: derive legacy Wine CPU topology from affinity. */
static int termux_cpu_affinity_active_state = -1;
static ULONG_PTR termux_cpu_affinity_allowed;

static int termux_cpu_affinity_active(void)
{
#ifdef HAVE_SCHED_SETAFFINITY
    static int initialized;
    cpu_set_t set;
    unsigned int i, count = 0, bits = sizeof(ULONG_PTR) * 8;
    ULONG_PTR contiguous;

    if (initialized) return termux_cpu_affinity_active_state == 1;
    initialized = 1;
    termux_cpu_affinity_active_state = 0;
    if (getenv("WINE_CPU_TOPOLOGY")) return 0;
    if (sched_getaffinity( 0, sizeof(set), &set )) return 0;

    for (i = 0; i < MAXIMUM_PROCESSORS && i < bits; i++)
    {
        if (!CPU_ISSET( i, &set )) continue;
        termux_cpu_affinity_allowed |= (ULONG_PTR)1 << i;
        count++;
    }
    if (!count) return 0;

    contiguous = (count == bits) ? ~(ULONG_PTR)0 : ((ULONG_PTR)1 << count) - 1;
    if (termux_cpu_affinity_allowed == contiguous) return 0;
    termux_cpu_affinity_active_state = 1;
    return 1;
#else
    return 0;
#endif
}
static ULONG_PTR termux_cpu_topology_map_mask( ULONG_PTR mask )
{
#ifdef HAVE_SCHED_SETAFFINITY
    ULONG_PTR mapped = 0;
    unsigned int i, guest = 0, bits = sizeof(ULONG_PTR) * 8;

    if (!termux_cpu_affinity_active()) return mask;
    for (i = 0; i < MAXIMUM_PROCESSORS && i < bits; i++)
    {
        if (!(mask & ((ULONG_PTR)1 << i))) continue;
        if (!(termux_cpu_affinity_allowed & ((ULONG_PTR)1 << i))) continue;
        mapped |= (ULONG_PTR)1 << guest++;
    }
    return mapped;
#else
    return mask;
#endif
}
static ULONG termux_cpu_topology_cpu_count( ULONG count )
{
    /* Keep the host CPU count.  get_system_affinity_mask() is derived from
     * cpu_count, while the server still stores host CPU numbers in the process
     * affinity mask.  Shrinking cpu_count to the affinity subset makes
     * GetProcessAffinityMask() return (host_mask & low_bits) == 0, which makes
     * applications that enumerate the process affinity mask (for example
     * KiriKiri) fail with "CPU check failure: Not supported CPU".  The mask
     * remapping above is enough to keep logical processor info usable. */
    return count;
}

"""

FALLBACK_FUNCS = (
    (
        re.compile(r"(static BOOL logical_proc_info_add_by_id\([^\n]*\)\s*\{\n)"),
        "    mask = termux_cpu_topology_map_mask( mask );\n",
    ),
    (
        re.compile(r"(static BOOL logical_proc_info_add_cache\([^\n]*\)\s*\{\n)"),
        "    mask = termux_cpu_topology_map_mask( mask );\n",
    ),
    (
        re.compile(r"(static BOOL logical_proc_info_add_numa_node\([^\n]*\)\s*\{\n)"),
        "    mask = termux_cpu_topology_map_mask( mask );\n",
    ),
    (
        re.compile(r"(static BOOL logical_proc_info_add_group\([^\n]*\)\s*\{\n)"),
        "    mask = termux_cpu_topology_map_mask( mask );\n"
        "    num_cpus = count_bits( mask );\n",
    ),
)

CONF_CHECK = """
dnl termux_cpu_topology_from_affinity: needed by ntdll system.c sched_getaffinity()
AC_CACHE_CHECK([for sched_getaffinity],wine_cv_have_sched_getaffinity,
[AC_TRY_LINK([#include <sched.h>], [[cpu_set_t set; sched_getaffinity(0, sizeof(set), &set);]],
  [wine_cv_have_sched_getaffinity=yes],[wine_cv_have_sched_getaffinity=no]))])
if test "$wine_cv_have_sched_getaffinity" = "yes"
then
  AC_DEFINE(HAVE_SCHED_SETAFFINITY, 1, [Define to 1 if you have the 'sched_getaffinity' function.])
fi
"""


def add_sched_include(text):
    """Return text with <sched.h> available, tolerating '# include' style."""
    if SCHED_INC_RE.search(text):
        return text
    m = HDR_RE.search(text)
    if not m:
        return text
    return text[:m.end()] + HDR_BLOCK + text[m.end():]


def patch_override(text):
    """Apply the upstream cpu_override logic; return (text, status)."""
    if RETURN_OLD in text:
        return text.replace(RETURN_OLD, RETURN_NEW, 1), "injected"
    if RETURN_OLD2 in text:
        return text.replace(RETURN_OLD2, "    if (!env_override)\n" + BODY, 1), "injected"
    return text, "no-match"


def patch_fallback(text):
    """Apply the legacy sysfs topology remapping; return (text, status)."""
    if FALLBACK_ANCHOR not in text:
        return text, "no-match"
    if "    init_cpu_model();\n" not in text:
        return text, "no-match"

    out = text.replace(FALLBACK_ANCHOR, FALLBACK_ANCHOR + FALLBACK_HELPER + "\n", 1)

    hits = 0
    for pattern, insertion in FALLBACK_FUNCS:
        out, n = pattern.subn(lambda m: m.group(1) + insertion, out, count=1)
        hits += n
    # add_by_id and add_group are required; cache/numa are optional but normally present.
    if hits < 2 or "termux_cpu_topology_map_mask( mask );" not in out:
        return text, "no-match"

    if "ULONG cpu_count = 1;" in out:
        old_assign = (
            "#ifdef _SC_NPROCESSORS_ONLN\n"
            "    num = sysconf(_SC_NPROCESSORS_ONLN);\n"
            "    if (num >= 1) cpu_count = num;\n"
        )
        new_assign = (
            "#ifdef _SC_NPROCESSORS_ONLN\n"
            "    num = sysconf(_SC_NPROCESSORS_ONLN);\n"
            "    if (num >= 1) cpu_count = termux_cpu_topology_cpu_count( num );\n"
        )
        if old_assign not in out:
            return text, "no-match"
        out = out.replace(old_assign, new_assign, 1)
    else:
        old_assign = "    peb->NumberOfProcessors = num;\n"
        new_assign = "    peb->NumberOfProcessors = termux_cpu_topology_cpu_count( num );\n"
        if old_assign not in out:
            return text, "no-match"
        out = out.replace(old_assign, new_assign, 1)

    if MARK not in out:
        return text, "no-match"
    if not fallback_invariants_ok(out):
        return text, "no-match"
    return out, "injected"


def patch_system(text):
    if MARK in text:
        return text, "already", "already"

    with_include = add_sched_include(text)

    override, st = patch_override(with_include)
    if st == "injected" and MARK in override:
        return override, "injected", "cpu_override"

    # If cpu_override exists but the expected early-return anchor changed, do not
    # guess: the upstream mapping must be applied inside that implementation.
    if "cpu_override" in text:
        return text, "no-match", "cpu_override-no-anchor"

    fallback, st = patch_fallback(with_include)
    if st == "injected":
        return fallback, "injected", "legacy-fallback"
    return text, "no-match", "no-anchor"


def patch_configure(text):
    if "HAVE_SCHED_SETAFFINITY" in text:
        return text, "already"
    check = CONF_CHECK.strip("\n") + "\n"
    m = re.search(r"^AC_OUTPUT\b.*$", text, re.M)
    if m:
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
    out, st, mode = patch_system(text)
    print("system:", st, "(" + mode + ")")

    if st == "injected":
        io.open(sysc, "w", encoding="utf-8", errors="surrogateescape").write(out)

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
    elif st == "already":
        print("already")
    else:
        print("no-match")
    return 0


if __name__ == "__main__":
    sys.exit(main())