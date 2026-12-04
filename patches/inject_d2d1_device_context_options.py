# -*- coding: utf-8 -*-
"""Honour D2D1_DEVICE_CONTEXT_OPTIONS_ENABLE_MULTITHREADED_OPTIMIZATIONS.

Equivalent to as14725836/wine@upgrade/dwproton-11.0-17
  d2d1: honour device context multithreaded options

Wine used to log:
  fixme:d2d:d2d_device_create_device_context Options are ignored 0x1
for D2D1_DEVICE_CONTEXT_OPTIONS_ENABLE_MULTITHREADED_OPTIMIZATIONS. Wine
already has a factory critical section used by multithreaded factories; this
injector passes the device context options into init and uses that same CS
when the option is set. Unknown bits remain FIXME.
"""
import re
import sys
from pathlib import Path

SIG_OLD = '''static HRESULT d2d_device_context_init(struct d2d_device_context *render_target,
        struct d2d_device *device, IUnknown *outer_unknown, const struct d2d_device_context_ops *ops)
{'''
SIG_NEW = '''static HRESULT d2d_device_context_init(struct d2d_device_context *render_target,
        struct d2d_device *device, IUnknown *outer_unknown, const struct d2d_device_context_ops *ops,
        D2D1_DEVICE_CONTEXT_OPTIONS options)
{'''

CS_OLD = '''    factory = unsafe_impl_from_ID2D1Factory(render_target->factory);
    if (factory->factory_type == D2D1_FACTORY_TYPE_MULTI_THREADED)
        render_target->cs = &factory->cs;
'''
CS_NEW = '''    factory = unsafe_impl_from_ID2D1Factory(render_target->factory);
    if ((factory->factory_type == D2D1_FACTORY_TYPE_MULTI_THREADED) ||
        (options & D2D1_DEVICE_CONTEXT_OPTIONS_ENABLE_MULTITHREADED_OPTIMIZATIONS))
        render_target->cs = &factory->cs;
    if (options & ~D2D1_DEVICE_CONTEXT_OPTIONS_ENABLE_MULTITHREADED_OPTIMIZATIONS)
        FIXME("Ignoring unknown device context options %#x.\\n", (unsigned int)options);
'''

CREATE_OLD = '''    if (options)
        FIXME("Options are ignored %#x.\\n", options);

'''
CREATE_OLD_NO_BLANK = '''    if (options)
        FIXME("Options are ignored %#x.\\n", options);
'''
CREATE_NEW = ''

CALL_RT_OLD = 'd2d_device_context_init(object, device, outer_unknown, ops)'
CALL_RT_NEW = 'd2d_device_context_init(object, device, outer_unknown, ops, 0)'
CALL_DC_OLD = 'd2d_device_context_init(object, device, NULL, NULL)'
CALL_DC_NEW = 'd2d_device_context_init(object, device, NULL, NULL, options)'


def _replace_once(src, old, new, label, missing):
    if old in src:
        return src.replace(old, new, 1), True
    missing.append(label)
    return src, False


def inject(src):
    if 'Ignoring unknown device context options' in src and 'D2D1_DEVICE_CONTEXT_OPTIONS_ENABLE_MULTITHREADED_OPTIMIZATIONS))' in src:
        return src, 'already'
    missing = []
    src, _ = _replace_once(src, SIG_OLD, SIG_NEW, 'signature', missing)
    src, _ = _replace_once(src, CS_OLD, CS_NEW, 'factory_cs', missing)
    if CREATE_OLD in src:
        src = src.replace(CREATE_OLD, CREATE_NEW, 1)
    elif CREATE_OLD_NO_BLANK in src:
        src = src.replace(CREATE_OLD_NO_BLANK, CREATE_NEW, 1)
    else:
        missing.append('create_fixme')
    src, _ = _replace_once(src, CALL_RT_OLD, CALL_RT_NEW, 'render_target_call', missing)
    src, _ = _replace_once(src, CALL_DC_OLD, CALL_DC_NEW, 'device_context_call', missing)
    if missing:
        return src, 'no-match:' + ','.join(missing)
    return src, 'injected'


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
    print('d2d1 device context options: %s' % status)
    print(status)
    return 0 if status in ('injected', 'already', 'skip') else 1


if __name__ == '__main__':
    sys.exit(main())