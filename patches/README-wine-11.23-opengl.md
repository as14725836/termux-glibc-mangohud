# Wine 11.23 OpenGL context fixes

The Wine WoW64 workflow applies `wine-11.23-opengl-context-flags.patch`,
`wine-11.23-opengl-swapchain-context.patch`, and
`wine-11.23-opengl-client-pointer-guard.patch` after source preparation and
before configure. The helper reads the source `VERSION` file and only accepts Wine
11.23 (including a staging suffix). Other versions, including 11.22, 11.23.1
and 11.24, are left untouched. This step covers every Wine WoW64 source branch,
including staging-tkg-fsync, which is excluded by the older flags-fix step.

## Internal context creation flags

The device log reports `internal_context_create` failing with
`major 4 minor 6 flags 0x8 profile 0x2 no_error 0`, followed by WineD3D adapter
initialization failure. `opengl_context_init` stores queried GL context flags
in the cached attributes. These must be translated before creating an internal
WGL/GLX context: DEBUG and FORWARD_COMPATIBLE exchange bit positions, and the
GL NO_ERROR query bit (0x8) must not become the WGL RESET_ISOLATION creation bit.
The patch converts only the local copy, preserves cached attributes and the
separate `no_error` setting, and leaves pre-GL3/uninitialized attributes alone.

The logged format 661 is also the final exhausted fallback value when 660
formats were tried; this message alone does not prove the initial format was
invalid. The older pixel-format clamp cannot repair invalid context flags.
The compiled regression models the logged flag rejection; it is not a GPU test.

## Mesa client-pointer mapping capability

The next device log gets past context creation but reports both
`glAddClientPointerRangeMESA not found` and
`glReleaseClientPointerRangeMESA not found`. It then reports access violations
from `wglDeleteContext` and `glMapBufferRange`, followed by a null write in the
WineD3D command-stream thread. These private entry points are called directly
by Wine's WoW64 mapping and context-destruction code when the Mesa extension
is advertised; the original capability check does not validate the pointers.

The guard disables `GL_MESA_map_buffer_client_pointer` in each Wine context
when either entry point is unavailable, before copying client capabilities.
This avoids calling missing functions and allows Wine's existing Vulkan,
pinned-memory or copied-buffer fallback to be selected. If no persistent
mapping backend is available, Wine already limits the WoW64 client to OpenGL
4.3 and disables `GL_ARB_buffer_storage`. Complete drivers retain the fast path.
The guard does not change the host driver's extension list or unrelated Wine
capabilities.

The `GL_OUT_OF_MEMORY ... needs client pointer range: not an error` message is
part of Mesa's request for a client-memory range; it alone does not establish
physical memory exhaustion. Compiled capability tests reproduce the unchecked
entry-point condition; they do not reproduce the full application or GPU stack.

## Swapchain failure cleanup

Wine 11.23 creates a helper GL context before exporting remote swapchain
textures. If export fails, the original function exits without deleting its
temporary texture or restoring the client context. The X11 GLX backend's texture
export callback returns zero. The cleanup patch restores the client context,
deletes the temporary texture, and stops GL commands when helper activation
fails. It does not implement GLX texture export.

## Application and verification

```sh
python3 -B patches/apply_wine_11_23_opengl.py /path/to/wine-source
python3 -B -m unittest discover -s patches/tests -p 'test_wine_11_23_opengl.py' -v
```

All patches are checked before writing. Existing copies of either fix are
recognized by reverse checks, including the older inline flags patch. An
unrecognized 11.23 source layout stops the build. No backup files are created.
Confirming OpenGL recovery requires testing the rebuilt package on the affected
device; the version string alone does not establish which patches are installed.
