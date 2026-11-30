# -*- coding: utf-8 -*-
import io,re,sys
# 通用注入：把 process_attach 失败处理块改成 imopara2 容错版（幂等，容忍空行差异）
OLD = re.compile(
    r'(?P<ind>[ \t]*)MODULE_InitDLL\( wm, DLL_PROCESS_DETACH, lpReserved \);\s*\n'
    r'(?P=ind)call_ldr_notifications\( LDR_DLL_NOTIFICATION_REASON_UNLOADED, &wm->ldr \);\s*\n'
    r'(?:\s*\n)?'
    r'(?P=ind)/\* point to the name so LdrInitializeThunk can print it \*/\s*\n'
    r'(?P=ind)last_failed_modref = wm;\s*\n'
    r'(?P=ind)WARN\("Initialization of %s failed\\n", debugstr_w\(wm->ldr.BaseDllName.Buffer\)\);'
)
def inject(src):
    if 'ignoring fatal init failure' in src:
        return src, 'already'
    m = OLD.search(src)
    if not m:
        return src, 'no-match'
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
if __name__ == '__main__':
    p=sys.argv[1]
    s=io.open(p,encoding='utf-8',errors='surrogateescape').read()
    out,st=inject(s)
    print(st)
    if st=='injected':
        io.open(p,'w',encoding='utf-8',errors='surrogateescape').write(out)