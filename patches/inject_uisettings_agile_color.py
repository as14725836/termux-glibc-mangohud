#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Fix AdvHD crash on old Wine/Proton trees (e.g. Pipetto proton-9.0-x86_64).

Root cause in dlls/windows.ui/uisettings.c:
  * uisettings3_add_ColorValuesChanged() returns E_NOTIMPL (0x80004001).
    C++/WinRT turns that HRESULT into a language exception
    (RoOriginateLanguageException 0x80004001 -> EXCEPTION_WINE_CXX_EXCEPTION)
    and the game exits.
  * uisettings2_add_TextScaleFactorChanged() has the same problem.
  * factory_QueryInterface() does not report IID_IAgileObject
    (94ea2b94-e9cc-49e0-c0ff-ee64ca8f5b90) -> E_NOINTERFACE.

Wine >= 10.20 already returns S_OK with a dummy cookie and handles
IAgileObject, so this injector is a no-op there (and on any tree that is
already fixed).  It edits only these functions in place; it never replaces
the whole file, so it is safe across Wine 9.0 / 10.0 / Proton variants.

Usage: python3 inject_uisettings_agile_color.py <wine-src-root>
Prints injected / already / skip as the last line.
"""

import os
import sys

REL = os.path.join("dlls", "windows.ui", "uisettings.c")

COOKIE_DEF = "static EventRegistrationToken dummy_cookie = {.value = 0xdeadbeef};\n"
CHANNEL = "WINE_DEFAULT_DEBUG_CHANNEL(ui);"

# functions whose add_* must set a cookie and return S_OK
ADD_FUNCS = (
    "uisettings2_add_TextScaleFactorChanged",
    "uisettings3_add_ColorValuesChanged",
)
# functions whose remove_* must just return S_OK
REMOVE_FUNCS = (
    "uisettings2_remove_TextScaleFactorChanged",
    "uisettings3_remove_ColorValuesChanged",
)


def log(msg):
    print(msg)


def read_text(path):
    with open(path, "rb") as f:
        return f.read().decode("utf-8", "surrogateescape")


def write_text(path, data):
    with open(path, "wb") as f:
        f.write(data.encode("utf-8", "surrogateescape"))


def func_span(text, name):
    """Return [start, end) covering one static HRESULT WINAPI function."""
    marker = "static HRESULT WINAPI " + name
    start = text.find(marker)
    if start < 0:
        return None
    brace = text.find("{", start)
    if brace < 0:
        return None
    end = text.find("\n}", brace)
    if end < 0:
        return None
    return start, end + 2


def patch_add(text, name, changed):
    span = func_span(text, name)
    if not span:
        log("uisettings.c: %s not found" % name)
        return text
    a, b = span
    body = text[a:b]
    if "return S_OK" in body and "dummy_cookie" in body:
        log("uisettings.c: %s already returns S_OK" % name)
        return text
    if "return E_NOTIMPL" not in body:
        log("uisettings.c: %s has no E_NOTIMPL, leaving as is" % name)
        return text
    new_body = body.replace("return E_NOTIMPL;",
                            "*cookie = dummy_cookie;\n    return S_OK;")
    log("uisettings.c: %s E_NOTIMPL -> S_OK + cookie" % name)
    changed[0] = True
    return text[:a] + new_body + text[b:]


def patch_remove(text, name, changed):
    span = func_span(text, name)
    if not span:
        log("uisettings.c: %s not found" % name)
        return text
    a, b = span
    body = text[a:b]
    if "return S_OK" in body and "return E_NOTIMPL" not in body:
        log("uisettings.c: %s already returns S_OK" % name)
        return text
    if "return E_NOTIMPL" not in body:
        return text
    new_body = body.replace("return E_NOTIMPL;", "return S_OK;")
    log("uisettings.c: %s E_NOTIMPL -> S_OK" % name)
    changed[0] = True
    return text[:a] + new_body + text[b:]


def patch_factory_agile(text, changed):
    span = func_span(text, "factory_QueryInterface")
    if not span:
        log("uisettings.c: factory_QueryInterface not found")
        return text
    a, b = span
    body = text[a:b]
    if "IID_IAgileObject" in body:
        log("uisettings.c: factory_QueryInterface already handles IAgileObject")
        return text
    old = "IsEqualGUID( iid, &IID_IActivationFactory ))"
    if old not in body:
        log("uisettings.c: factory QI anchor not found")
        return text
    new = ("IsEqualGUID( iid, &IID_IActivationFactory ) ||\n"
           "        IsEqualGUID( iid, &IID_IAgileObject ))")
    new_body = body.replace(old, new, 1)
    log("uisettings.c: factory_QueryInterface accepts IAgileObject")
    changed[0] = True
    return text[:a] + new_body + text[b:]


def main():
    if len(sys.argv) < 2:
        print("usage: inject_uisettings_agile_color.py <wine-src-root>")
        return 2
    root = os.path.abspath(sys.argv[1])
    path = os.path.join(root, REL)
    if not os.path.isfile(path):
        log("uisettings.c: not present, skip")
        print("skip")
        return 0

    text = read_text(path)
    changed = [False]

    if "dummy_cookie" not in text and CHANNEL in text:
        text = text.replace(CHANNEL, CHANNEL + "\n" + COOKIE_DEF.rstrip("\n"), 1)
        log("uisettings.c: added dummy_cookie")
        changed[0] = True

    for name in ADD_FUNCS:
        text = patch_add(text, name, changed)
    for name in REMOVE_FUNCS:
        text = patch_remove(text, name, changed)
    text = patch_factory_agile(text, changed)

    if changed[0]:
        write_text(path, text)
        print("injected")
    else:
        print("already")
    return 0


if __name__ == "__main__":
    sys.exit(main())