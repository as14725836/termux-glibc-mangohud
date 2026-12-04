# -*- coding: utf-8 -*-
"""Default GDI glyph masks to smooth grayscale without hinting/subpixel.

Equivalent to as14725836/wine@upgrade/dwproton-11.0-17
  win32u: default GDI glyph masks to grayscale without hinting

Rationale: several 2D engines (KiriKiri/NScripter style) ask Wine for a glyph
mask via GetGlyphOutline(), then apply their own color + outline.  Wine enables
LCD subpixel rendering by default on FreeType >= 2.8.1, and GASP can downgrade
AA to GGO_BITMAP.  The engine then reads the LCD/mono bitmap as a plain
grayscale mask -> colored fringes / hard horizontal "毛边".

This injector replaces the two policy helpers wholesale so it works across
Wine 9/10/11 trees.  No environment variables are needed at runtime.
"""
import re
import sys
from pathlib import Path

SUBPIXEL_BODY = '''static BOOL is_subpixel_rendering_enabled( void )
{
    /* Keep GDI glyph masks in grayscale.  Many 2D engines treat the returned
     * bitmap as a plain alpha mask before adding their own outline/color; LCD
     * subpixel bitmaps then turn into colored fringes and horizontal fuzz. */
    return FALSE;
}'''

HINTING_BODY = '''static BOOL is_hinting_enabled(void)
{
    static int enabled = -1;
    if (enabled == -1)
    {
        /* Some 2D game engines ask Wine for a glyph mask and then apply their
         * own colors and outline.  Hinting makes those masks more likely to
         * show hard horizontal artifacts, so keep the default smooth. */
        enabled = FALSE;
        TRACE("hinting is %senabled\\n", enabled ? "" : "NOT ");
    }
    return enabled;
}'''


def _block_end(src, open_pos):
    """Return the position just after the matching closing brace."""
    depth = 0
    i = open_pos
    n = len(src)
    while i < n:
        c = src[i]
        if c == '/' and i + 1 < n and src[i + 1] == '/':
            nl = src.find('\n', i + 2)
            if nl < 0:
                return n
            i = nl + 1
            continue
        if c == '/' and i + 1 < n and src[i + 1] == '*':
            end = src.find('*/', i + 2)
            if end < 0:
                return n
            i = end + 2
            continue
        if c in ('"', "'"):
            quote = c
            i += 1
            while i < n:
                if src[i] == '\\':
                    i += 2
                    continue
                if src[i] == quote:
                    i += 1
                    break
                i += 1
            continue
        if c == '{':
            depth += 1
        elif c == '}':
            depth -= 1
            if depth == 0:
                return i + 1
        i += 1
    return None


def _replace_function(src, name, replacement):
    pat = re.compile(
        r'static\s+BOOL\s+' + re.escape(name) + r'\s*\([^;{}]*\)\s*\{',
        re.MULTILINE,
    )
    m = pat.search(src)
    if not m:
        return src, 'missing'
    open_pos = src.find('{', m.start(), m.end())
    end = _block_end(src, open_pos)
    if open_pos < 0 or end is None:
        return src, 'missing'
    current = src[m.start():end]
    # Normalize whitespace for an idempotency check.
    norm = lambda s: re.sub(r'\s+', '', s)
    if norm(current) == norm(replacement):
        return src, 'already'
    return src[:m.start()] + replacement + src[end:], 'injected'


def inject(src):
    changed = False
    missing = []

    # 1) subpixel rendering -> always off (grayscale masks only).
    src, st = _replace_function(src, 'is_subpixel_rendering_enabled', SUBPIXEL_BODY)
    if st == 'injected':
        changed = True
    elif st == 'missing':
        missing.append('is_subpixel_rendering_enabled')

    # 2) hinting -> always off (avoid hard horizontal edges after engine outline).
    src, st = _replace_function(src, 'is_hinting_enabled', HINTING_BODY)
    if st == 'injected':
        changed = True
    elif st == 'missing':
        missing.append('is_hinting_enabled')

    # 3) FT_Get_TrueType_Engine_Type now has no caller; drop its dynamic symbol
    #    so we don't leave an unused static function pointer behind.  Only do
    #    this if nothing else in the file references it.
    if 'pFT_Get_TrueType_Engine_Type' in src:
        rest = src.replace('MAKE_FUNCPTR(FT_Get_TrueType_Engine_Type);', '')
        rest = rest.replace('    LOAD_FUNCPTR(FT_Get_TrueType_Engine_Type)\n', '')
        if 'pFT_Get_TrueType_Engine_Type' not in rest:
            if rest != src:
                src = rest
                changed = True
        # If some other caller remains, leave the symbol alone.

    if missing:
        return src, 'no-match', missing
    if changed:
        return src, 'injected', []
    return src, 'already', []


def main():
    root = Path(sys.argv[1]) if len(sys.argv) > 1 else Path('.')
    target = root / 'dlls' / 'win32u' / 'freetype.c'
    if not target.is_file():
        print('skip: %s not found' % target)
        print('skip')
        return 0
    data = target.read_text(encoding='utf-8', errors='surrogateescape')
    out, status, missing = inject(data)
    if status == 'injected':
        target.write_text(out, encoding='utf-8', errors='surrogateescape')
    if missing:
        print('missing: ' + ', '.join(missing))
    print('win32u font grayscale: %s' % status)
    print(status)
    return 0 if status in ('injected', 'already', 'skip') else 1


if __name__ == '__main__':
    sys.exit(main())
