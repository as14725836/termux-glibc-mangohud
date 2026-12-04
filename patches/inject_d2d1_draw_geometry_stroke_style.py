# -*- coding: utf-8 -*-
"""Reduce noisy D2D DrawGeometry stroke-style FIXMEs.

Equivalent to as14725836/wine@upgrade/dwproton-11.0-17
  d2d1: report DrawGeometry stroke style details as trace

Wine's d2d1 DrawGeometry logs:
  fixme:d2d:d2d_device_context_DrawGeometry Ignoring stroke style %p.
for every draw call with any ID2D1StrokeStyle, even when the style is the
default solid style and the only useful behaviour we already implement is
D2D1_STROKE_TRANSFORM_TYPE_FIXED.  This injector keeps that fixed-transform
handling and replaces the unconditional FIXME with detailed TRACEs for
unsupported properties.  Normal/default styles no longer spam stderr.
"""
import re
import sys
from pathlib import Path

REPLACEMENT = '''    if (stroke_style_impl)
    {
        const D2D1_STROKE_STYLE_PROPERTIES1 *desc = &stroke_style_impl->desc;

        /* Wine only supports solid outline geometry right now.  The stroke
         * style is still meaningful for the fixed transform case, which is
         * handled here.  The remaining properties are tracked separately so
         * a normal/default stroke style doesn't spam FIXME on every draw. */
        if (desc->transformType == D2D1_STROKE_TRANSFORM_TYPE_FIXED)
            stroke_width /= context->drawing_state.transform.m11;
        else if (desc->transformType != D2D1_STROKE_TRANSFORM_TYPE_NORMAL)
            TRACE("Ignoring stroke transform type %u.\\n", (unsigned int)desc->transformType);

        if (desc->dashStyle != D2D1_DASH_STYLE_SOLID || desc->dashOffset != 0.0f)
            TRACE("Ignoring stroke dash style %u, offset %.8e.\\n",
                  (unsigned int)desc->dashStyle, desc->dashOffset);
        if (desc->startCap != D2D1_CAP_STYLE_FLAT || desc->endCap != D2D1_CAP_STYLE_FLAT ||
            desc->dashCap != D2D1_CAP_STYLE_FLAT)
            TRACE("Ignoring stroke caps %u/%u/%u.\\n",
                  (unsigned int)desc->startCap, (unsigned int)desc->endCap,
                  (unsigned int)desc->dashCap);
        if (desc->lineJoin != D2D1_LINE_JOIN_MITER || desc->miterLimit != 10.0f)
            TRACE("Ignoring stroke line join %u, miter limit %.8e.\\n",
                  (unsigned int)desc->lineJoin, desc->miterLimit);
    }
    else if (stroke_style)
        TRACE("Ignoring external stroke style %p.\\n", stroke_style);
'''

OLD = '''    if (stroke_style)
        FIXME("Ignoring stroke style %p.\\n", stroke_style);

    if (stroke_style_impl)
    {
        if (stroke_style_impl->desc.transformType == D2D1_STROKE_TRANSFORM_TYPE_FIXED)
            stroke_width /= context->drawing_state.transform.m11;
    }
'''
OLD_NO_BLANK = '''    if (stroke_style)
        FIXME("Ignoring stroke style %p.\\n", stroke_style);
    if (stroke_style_impl)
    {
        if (stroke_style_impl->desc.transformType == D2D1_STROKE_TRANSFORM_TYPE_FIXED)
            stroke_width /= context->drawing_state.transform.m11;
    }
'''


def inject(src):
    if 'Ignoring stroke dash style' in src and 'Ignoring stroke transform type' in src:
        return src, 'already'
    for old in (OLD, OLD_NO_BLANK):
        if old in src:
            return src.replace(old, REPLACEMENT, 1), 'injected'
    # Whitespace-tolerant fallback for reindented trees.
    pat = re.compile(
        r'[ \t]*if\s*\(\s*stroke_style\s*\)\s*\r?\n'
        r'[ \t]*FIXME\s*\(\s*"Ignoring stroke style %p\\n"\s*,\s*stroke_style\s*\)\s*;\s*(?:\r?\n[ \t]*)?\r?\n'
        r'[ \t]*if\s*\(\s*stroke_style_impl\s*\)\s*\r?\n'
        r'[ \t]*\{\s*\r?\n'
        r'[ \t]*if\s*\(\s*stroke_style_impl->desc\.transformType\s*==\s*D2D1_STROKE_TRANSFORM_TYPE_FIXED\s*\)\s*\r?\n'
        r'[ \t]*stroke_width\s*/=\s*context->drawing_state\.transform\.m11\s*;\s*\r?\n'
        r'[ \t]*\}\s*\r?\n',
        re.MULTILINE,
    )
    new, count = pat.subn(REPLACEMENT, src, count=1)
    if count:
        return new, 'injected'
    return src, 'no-match'


def main():
    root = Path(sys.argv[1]) if len(sys.argv) > 1 else Path('.')
    target = root / 'dlls' / 'd2d1' / 'device.c'
    if not target.is_file():
        print('skip: %s not found' % target)
        print('skip')
        return 0
    data = target.read_text(encoding='utf-8', errors='surrogateescape')
    out, status = inject(data)
    if status == 'injected':
        target.write_text(out, encoding='utf-8', errors='surrogateescape')
    print('d2d1 DrawGeometry stroke style: %s' % status)
    print(status)
    return 0 if status in ('injected', 'already', 'skip') else 1


if __name__ == '__main__':
    sys.exit(main())