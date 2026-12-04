# -*- coding: utf-8 -*-
"""Inject windowscodecs JPEG truncated-stream tolerance.

Equivalent to as14725836/wine@ce32a9ee:
  windowscodecs: tolerate truncated JPEG streams

The change is applied by matching the common libjpeg.c structure instead of
line-number based patches, so it can be used across Wine 9/10/11 branches.
"""
import re
import sys
from pathlib import Path


FILL_FUNC = '''static boolean source_mgr_fill_input_buffer(j_decompress_ptr cinfo)
{
    struct jpeg_decoder *This = decoder_from_decompress(cinfo);
    HRESULT hr;
    ULONG bytesread;

    hr = stream_read(This->stream, This->source_buffer, 1024, &bytesread);
    if (FAILED(hr) || bytesread == 0)
    {
        /* Some game streams end before the JPEG EOI marker. libjpeg treats
         * premature EOF as a fatal error unless the source manager supplies a
         * fake EOI, so mirror the behaviour of libjpeg's stdio source manager.
         * This lets the partially decoded image reach the game instead of
         * failing the whole WIC decoder and provoking a NULL dereference. */
        if (!This->eoi_inserted)
        {
            This->source_buffer[0] = 0xff;
            This->source_buffer[1] = 0xd9;
            This->source_mgr.next_input_byte = This->source_buffer;
            This->source_mgr.bytes_in_buffer = 2;
            This->eoi_inserted = TRUE;
            WARN("Unexpected end of JPEG stream, inserting EOI marker.\\n");
            return TRUE;
        }
        return FALSE;
    }

    This->source_mgr.next_input_byte = This->source_buffer;
    This->source_mgr.bytes_in_buffer = bytesread;
    return TRUE;
}'''


SKIP_FUNC = '''static void source_mgr_skip_input_data(j_decompress_ptr cinfo, long num_bytes)
{
    struct jpeg_decoder *This = decoder_from_decompress(cinfo);
    BYTE buffer[1024];
    ULONG bytesread;
    HRESULT hr;

    if (num_bytes <= 0)
        return;

    if ((size_t)num_bytes <= This->source_mgr.bytes_in_buffer)
    {
        This->source_mgr.next_input_byte += num_bytes;
        This->source_mgr.bytes_in_buffer -= num_bytes;
        return;
    }

    num_bytes -= This->source_mgr.bytes_in_buffer;
    This->source_mgr.bytes_in_buffer = 0;

    /* Skip by reading instead of seeking. Some game IStream implementations
     * don't implement Seek reliably, and JPEG metadata segments can be large
     * (EXIF/Photoshop/ICC), so a failed seek would desynchronise the stream and
     * later make jpeg_read_scanlines() return 0. */
    while (num_bytes > 0)
    {
        ULONG chunk = num_bytes > (long)sizeof(buffer) ? (ULONG)sizeof(buffer) : (ULONG)num_bytes;
        hr = stream_read(This->stream, buffer, chunk, &bytesread);
        if (FAILED(hr) || !bytesread)
            break;
        num_bytes -= bytesread;
    }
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
        if c == '"':
            i += 1
            while i < n:
                if src[i] == '\\':
                    i += 2
                    continue
                if src[i] == '"':
                    i += 1
                    break
                i += 1
            continue
        if c == "'":
            i += 1
            while i < n:
                if src[i] == '\\':
                    i += 2
                    continue
                if src[i] == "'":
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


def _replace_function(src, kind, name, replacement):
    """Replace one C function definition, preserving surrounding text."""
    pat = re.compile(
        r'static\s+' + re.escape(kind) + r'\s+' + re.escape(name) +
        r'\s*\([^;{}]*\)\s*\{',
        re.MULTILINE,
    )
    m = pat.search(src)
    if not m:
        return src, False
    open_pos = src.find('{', m.start(), m.end())
    end = _block_end(src, open_pos)
    if open_pos < 0 or end is None:
        return src, False
    return src[:m.start()] + replacement + src[end:], True


def inject(src):
    changed = False
    missing = []

    # 1) struct jpeg_decoder: add eoi_inserted after cinfo_initialized.
    if not re.search(r'^[ \t]*BOOL[ \t]+eoi_inserted[ \t]*;', src, re.MULTILINE):
        pat = re.compile(
            r'(^[ \t]*BOOL[ \t]+cinfo_initialized[ \t]*;[ \t]*\r?\n)',
            re.MULTILINE,
        )
        m = pat.search(src)
        if m:
            indent = re.match(r'[ \t]*', m.group(1)).group(0)
            src = src[:m.end()] + indent + 'BOOL eoi_inserted;\n' + src[m.end():]
            changed = True
        else:
            missing.append('struct.eoi_inserted')

    # 2) fill_input_buffer: insert a synthetic EOI marker at premature EOF.
    if 'inserting EOI marker' not in src:
        src, ok = _replace_function(
            src, 'boolean', 'source_mgr_fill_input_buffer', FILL_FUNC
        )
        if ok:
            changed = True
        else:
            missing.append('source_mgr_fill_input_buffer')

    # 3) skip_input_data: consume skipped bytes instead of relying on Seek.
    if 'Skip by reading instead of seeking' not in src:
        src, ok = _replace_function(
            src, 'void', 'source_mgr_skip_input_data', SKIP_FUNC
        )
        if ok:
            changed = True
        else:
            missing.append('source_mgr_skip_input_data')

    # 4) initialize: reset eoi_inserted before assigning the stream.
    pat_init = re.compile(
        r'(^[ \t]*jpeg_CreateDecompress\([^\n]*\);[ \t]*\r?\n)'
        r'(?:[ \t]*\r?\n)*'
        r'(^([ \t]*)This->cinfo_initialized[ \t]*=[ \t]*TRUE;[ \t]*\r?\n)'
        r'(?:[ \t]*\r?\n)*'
        r'(^[ \t]*This->stream[ \t]*=[ \t]*stream;)',
        re.MULTILINE,
    )
    init_end = src.find('jpeg_decoder_create')
    init_src = src if init_end < 0 else src[:init_end]
    if 'This->eoi_inserted = FALSE;' not in init_src:
        m = pat_init.search(src)
        if m:
            repl = (
                m.group(1) +
                m.group(2) +
                m.group(3) + 'This->eoi_inserted = FALSE;\n' +
                m.group(4)
            )
            src = src[:m.start()] + repl + src[m.end():]
            changed = True
        else:
            missing.append('initialize.eoi_inserted')

    # 5) create: initialize the new field.
    pat_create = re.compile(
        r'(^[ \t]*This->cinfo_initialized[ \t]*=[ \t]*FALSE;[ \t]*\r?\n)'
        r'(?:[ \t]*\r?\n)*'
        r'(^([ \t]*)This->stream[ \t]*=[ \t]*NULL;)',
        re.MULTILINE,
    )
    create_pos = src.find('jpeg_decoder_create')
    if create_pos >= 0:
        create_src = src[create_pos:]
        if 'This->eoi_inserted = FALSE;' not in create_src:
            m = pat_create.search(src, create_pos)
            if m:
                repl = (
                    m.group(1) +
                    m.group(3) + 'This->eoi_inserted = FALSE;\n' +
                    m.group(2)
                )
                src = src[:m.start()] + repl + src[m.end():]
                changed = True
            else:
                missing.append('create.eoi_inserted')

    if missing:
        return src, 'no-match', missing
    if changed:
        return src, 'injected', []
    return src, 'already', []


def main():
    root = Path(sys.argv[1]) if len(sys.argv) > 1 else Path('.')
    target = root / 'dlls' / 'windowscodecs' / 'libjpeg.c'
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
    print('windowscodecs JPEG EOI: %s' % status)
    print(status)
    return 0 if status in ('injected', 'already') else 1


if __name__ == '__main__':
    sys.exit(main())
