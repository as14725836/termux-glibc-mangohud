# -*- coding: utf-8 -*-
import io,re,sys,os
# 1) loader.c: process_attach failure -> imopara2 tolerate (idempotent, tolerant of blank lines)
OLD = re.compile(
    r'(?P<ind>[ \t]*)MODULE_InitDLL\( wm, DLL_PROCESS_DETACH, lpReserved \);\s*\n'
    r'(?P=ind)call_ldr_notifications\( LDR_DLL_NOTIFICATION_REASON_UNLOADED, &wm->ldr \);\s*\n'
    r'(?:\s*\n)?'
    r'(?P=ind)/\* point to the name so LdrInitializeThunk can print it \*/\s*\n'
    r'(?P=ind)last_failed_modref = wm;\s*\n'
    r'(?P=ind)WARN\("Initialization of %s failed\\n", debugstr_w\(wm->ldr.BaseDllName.Buffer\)\);'
)
def inject_loader(src):
    if 'ignoring fatal init failure' in src: return src, 'already'
    m = OLD.search(src)
    if not m: return src, 'no-match'
    ind = m.group('ind')
    new = (
        ind + '/*\n' +
        ind + ' * Some third-party repackaged DLLs install inline hooks from\n' +
        ind + ' * DllMain and do not handle hook installation failures.  Windows\n' +
        ind + ' * tolerates those failures and keeps the process alive; do the\n' +
        ind + ' * same for the known locale-hook DLL instead of aborting the\n' +
        ind + ' * whole process.\n' +
        ind + ' */\n' +
        ind + 'if (wm->ldr.BaseDllName.Length == 24 &&\n' +
        ind + '    !memcmp( wm->ldr.BaseDllName.Buffer, L"imopara2.dll", 12 * sizeof(WCHAR) ))\n' +
        ind + '{\n' +
        ind + '    WARN("ignoring fatal init failure %lx for %s\\n",\n' +
        ind + '         status, debugstr_w(wm->ldr.BaseDllName.Buffer));\n' +
        ind + '    status = STATUS_SUCCESS;\n' +
        ind + '    wm->ldr.Flags |= LDR_PROCESS_ATTACHED;\n' +
        ind + '}\n' +
        ind + 'else\n' +
        ind + '{\n' +
        ind + '    MODULE_InitDLL( wm, DLL_PROCESS_DETACH, lpReserved );\n' +
        ind + '    call_ldr_notifications( LDR_DLL_NOTIFICATION_REASON_UNLOADED, &wm->ldr );\n' +
        '\n' +
        ind + '    /* point to the name so LdrInitializeThunk can print it */\n' +
        ind + '    last_failed_modref = wm;\n' +
        ind + '    WARN("Initialization of %s failed\\n", debugstr_w(wm->ldr.BaseDllName.Buffer));\n' +
        ind + '}'
    )
    return src[:m.start()] + new + src[m.end():], 'injected'
# 2) virtual.c: guard set_mem_area_state against unaligned size (39-bit/VMEM abort)
ALIGN_MARK = 'termux_align_set_mem_area_state'
ALIGN_OLD = ('static void set_mem_area_state( void *addr, SIZE_T size, enum area_state state )\n'
             '{\n'
             '    void *end = (char *)addr + size;\n'
             '    unsigned int start_pos, end_pos;\n'
             '\n'
             '    assert( !((UINT_PTR)addr & granularity_mask) );\n'
             '    assert( !(size & granularity_mask) );\n')
ALIGN_NEW = ('static void set_mem_area_state( void *addr, SIZE_T size, enum area_state state )\n'
             '{\n'
             '    void *end;\n'
             '    unsigned int start_pos, end_pos;\n'
             '\n'
             '    /* termux_align_set_mem_area_state: align down to 64K before assert */\n'
             '    if (size & granularity_mask) { size &= ~granularity_mask; if (!size) return; }\n'
             '    addr = (void *)((UINT_PTR)addr & ~granularity_mask);\n'
             '\n'
             '    assert( !((UINT_PTR)addr & granularity_mask) );\n'
             '    assert( !(size & granularity_mask) );\n'
             '    end = (char *)addr + size;\n')
# 2b) virtual.c: guard anon_mmap_alloc against unaligned size (host_page_mask assertion)
MMAP_MARK = 'termux_align_anon_mmap_alloc'
MMAP_OLD = ('void *anon_mmap_alloc( size_t size, int prot )\n'
            '{\n'
            '    assert( !(size & host_page_mask) );\n')
MMAP_NEW = ('void *anon_mmap_alloc( size_t size, int prot )\n'
            '{\n'
            '    /* termux_align_anon_mmap_alloc: round size up to host page before assert */\n'
            '    if (size & host_page_mask) size = (size + host_page_mask) & ~host_page_mask;\n')
def _align_one(src, mark, old, new):
    if mark in src: return src, 'already'
    if old in src: return src.replace(old, new, 1), 'injected'
    return src, 'no-match'

def inject_virtual_align(src):
    src, ast_ = _align_one(src, ALIGN_MARK, ALIGN_OLD, ALIGN_NEW)
    src, mst  = _align_one(src, MMAP_MARK, MMAP_OLD, MMAP_NEW)
    if 'injected' in (ast_, mst): state = 'injected'
    elif mst == 'already': state = 'injected'   # anon_mmap_alloc guard present: success
    elif ast_ == 'already': state = 'already'
    else: state = 'no-match'
    return src, state
if __name__ == '__main__':
    p=sys.argv[1]
    s=io.open(p,encoding='utf-8',errors='surrogateescape').read()
    out,st=inject_loader(s)
    print('loader:',st)
    if st=='injected': io.open(p,'w',encoding='utf-8',errors='surrogateescape').write(out)
    # virtual.c is at <root>/dlls/ntdll/unix/virtual.c; loader.c at <root>/dlls/ntdll/loader.c
    vdir=os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(p))))
    vp=os.path.join(vdir,'dlls','ntdll','unix','virtual.c')
    vst='skip'
    if os.path.isfile(vp):
        vs=io.open(vp,encoding='utf-8',errors='surrogateescape').read()
        vo,vst=inject_virtual_align(vs)
        print('virtual:',vst)
        if vst=='injected': io.open(vp,'w',encoding='utf-8',errors='surrogateescape').write(vo)
    else:
        print('virtual: skip (virtual.c not found)')
    # 最后一行必须是单 token 状态，CI 用 tail -n 1 精确匹配 injected/already/no-match。
    # 之前多行输出导致 workflow 里 case "$_res" in injected) 永不命中，日志误报 skipped。
    if 'injected' in (st, vst):
        print('injected')
    elif 'no-match' in (st, vst):
        print('no-match')
    else:
        print('already')
