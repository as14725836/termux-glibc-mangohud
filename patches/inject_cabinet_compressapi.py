#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Inject cabinet.dll Compression API exports (port of as14725836/wine@83b3bc9).

Games resolve cabinet.dll ordinals 30/33/35/40/43/45 at runtime. Wine trees
before 11.6 do not export them, so GetProcAddress() returns NULL and the game
crashes while saving. This injector is idempotent: only missing pieces are added.

Last line: injected | already | skip | error
"""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
DATA = os.path.join(HERE, 'cabinet-compressapi')
TAB = chr(9)
BS = chr(92)
NL = chr(10)
PENDING = {}

EXPORTS = [
    ('30', 'CreateCompressor', 'CreateCompressor(long ptr ptr)'),
    ('33', 'Compress', 'Compress(ptr ptr long ptr long ptr)'),
    ('35', 'CloseCompressor', 'CloseCompressor(ptr)'),
    ('40', 'CreateDecompressor', 'CreateDecompressor(long ptr ptr)'),
    ('43', 'Decompress', 'Decompress(ptr ptr long ptr long ptr)'),
    ('45', 'CloseDecompressor', 'CloseDecompressor(ptr)'),
]


def read_text(path):
    with open(path, 'r', encoding='utf-8', errors='surrogateescape') as f:
        return f.read()


def write_text(path, text):
    PENDING[path] = text


def flush_writes():
    for path, text in PENDING.items():
        with open(path, 'w', encoding='utf-8', errors='surrogateescape') as f:
            f.write(text)


def write_lines(path, lines):
    body = NL.join(lines)
    if body and not body.endswith(NL):
        body += NL
    write_text(path, body)


def ensure_copy(src, dst, label, changes):
    if os.path.isfile(dst) and os.path.getsize(dst) > 0:
        return
    if not os.path.isfile(src):
        raise RuntimeError('missing payload ' + src)
    write_text(dst, read_text(src))
    changes.append(label + ' added')


def ensure_spec(path, changes):
    lines = read_text(path).splitlines()
    added = 0
    for ordinal, name, decl in EXPORTS:
        matches = []
        for i, line in enumerate(lines):
            parts = line.split('#', 1)[0].split()
            if len(parts) >= 3:
                symbols = [part.split('(')[0] for part in parts[2:] if not part.startswith('-')]
                if symbols and symbols[0] == name:
                    matches.append((i, parts))
        if matches:
            if len(matches) != 1:
                raise RuntimeError('duplicate export ' + name)
            i, parts = matches[0]
            if parts[1] == 'stub':
                lines[i] = parts[0] + ' stdcall ' + decl
                added += 1
            elif parts[0] != ordinal:
                raise RuntimeError('unexpected ordinal for ' + name + ': ' + parts[0])
            continue
        for line in lines:
            parts = line.split('#', 1)[0].split()
            if parts and parts[0] == ordinal:
                raise RuntimeError('ordinal ' + ordinal + ' already in use')
        lines.append(ordinal + ' stdcall ' + decl)
        added += 1
    if added:
        write_lines(path, lines)
        changes.append('cabinet.spec +' + str(added) + ' exports')


def ensure_source(path, filename, label, changes):
    if not os.path.isfile(path):
        raise RuntimeError('missing makefile ' + path)
    lines = read_text(path).splitlines()
    for line in lines:
        token = line.strip()
        if token.endswith(BS):
            token = token[:-1].strip()
        if filename in token.split() and not token.startswith('#'):
            return
    start = -1
    for i, line in enumerate(lines):
        token = line.strip()
        if token.startswith('SOURCES') and token.endswith(BS):
            start = i
            break
        if token.startswith('SOURCES') and '=' in token:
            lines.append('SOURCES += ' + filename)
            write_lines(path, lines)
            changes.append(label + ' += ' + filename)
            return
    if start < 0:
        lines.append('SOURCES += ' + filename)
        write_lines(path, lines)
        changes.append(label + ' += ' + filename)
        return
    end = start + 1
    while end < len(lines) and lines[end].rstrip().endswith(BS):
        end += 1
    insert_at = end
    for i in range(start + 1, end):
        token = lines[i].strip()
        if token.endswith(BS):
            token = token[:-1].strip()
        if token.lower() > filename.lower():
            insert_at = i
            break
    lines.insert(insert_at, TAB + filename + ' ' + BS)
    write_lines(path, lines)
    changes.append(label + ' += ' + filename)


def main():
    root = sys.argv[1] if len(sys.argv) > 1 else '.'
    cabinet = os.path.join(root, 'dlls', 'cabinet')
    spec = os.path.join(cabinet, 'cabinet.spec')
    if not os.path.isfile(spec):
        print('skip: ' + spec + ' not found')
        print('skip')
        return 0
    changes = []
    PENDING.clear()
    required = [os.path.join(cabinet, 'Makefile.in'), os.path.join(root, 'include', 'Makefile.in')]
    if not all(os.path.isfile(p) for p in required):
        print('skip: incomplete Wine source tree')
        print('skip')
        return 0
    try:
        ensure_copy(os.path.join(DATA, 'compressapi.c'), os.path.join(cabinet, 'compressapi.c'), 'dlls/cabinet/compressapi.c', changes)
        ensure_copy(os.path.join(DATA, 'compressapi.h'), os.path.join(root, 'include', 'compressapi.h'), 'include/compressapi.h', changes)
        ensure_spec(spec, changes)
        ensure_source(os.path.join(cabinet, 'Makefile.in'), 'compressapi.c', 'dlls/cabinet/Makefile.in', changes)
        ensure_source(os.path.join(root, 'include', 'Makefile.in'), 'compressapi.h', 'include/Makefile.in', changes)
        flush_writes()
    except Exception as exc:
        print('error: ' + type(exc).__name__ + ': ' + str(exc))
        print('error')
        return 1
    if changes:
        print('cabinet compressapi: injected (' + ', '.join(changes) + ')')
        print('injected')
    else:
        print('cabinet compressapi: already present')
        print('already')
    return 0


if __name__ == '__main__':
    sys.exit(main())
