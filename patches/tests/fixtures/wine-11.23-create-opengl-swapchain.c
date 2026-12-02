/*
 * Copyright 2012 Alexandre Julliard
 * Copyright 2025 Rémi Bernon for CodeWeavers
 *
 * This library is free software; you can redistribute it and/or
 * modify it under the terms of the GNU Lesser General Public
 * License as published by the Free Software Foundation; either
 * version 2.1 of the License, or (at your option) any later version.
 *
 * This library is distributed in the hope that it will be useful,
 * but WITHOUT ANY WARRANTY; without even the implied warranty of
 * MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the GNU
 * Lesser General Public License for more details.
 *
 * You should have received a copy of the GNU Lesser General Public
 * License along with this library; if not, write to the Free Software
 * Foundation, Inc., 51 Franklin St, Fifth Floor, Boston, MA 02110-1301, USA
 */

/* Wine wine-11.23, dlls/win32u/opengl.c, create_opengl_swapchain.
 * Source: https://github.com/wine-mirror/wine/blob/wine-11.23/dlls/win32u/opengl.c
 * LGPL-2.1-or-later; copyright the Wine project contributors.
 * Unmodified function retained as a regression fixture.
 */
D3DKMT_HANDLE create_opengl_swapchain( HWND toplevel, HWND hwnd )
{
    struct opengl_swapchain *swapchain;
    D3DKMT_HANDLE resources[3], global;
    const struct opengl_funcs *funcs;
    GLuint texture;
    int format;
    SIZE size;
    WND *win;

    TRACE( "toplevel %p hwnd %p\n", toplevel, hwnd );

    if (!(funcs = __wine_get_opengl_driver( WINE_OPENGL_DRIVER_VERSION ))) return 0;

    for (format = 1; format <= formats_count; format++)
    {
        struct wgl_pixel_format *desc = pixel_formats + format - 1;
        if (!(desc->pfd.dwFlags & PFD_SUPPORT_OPENGL)) continue;
        if (desc->pfd.iPixelType != PFD_TYPE_RGBA) continue;
        if (desc->pfd.cColorBits == 24) break;
    }

    if (!(swapchain = calloc( 1, sizeof(*swapchain) ))) return 0;
    if (!(swapchain->drawable = get_window_unused_drawable( hwnd, format, TRUE ))) goto failed;
    size = swapchain->drawable->virtual_size;

    make_thread_context_current( NULL, swapchain->drawable );

    funcs->p_glGenTextures( 1, &texture );
    funcs->p_glBindTexture( GL_TEXTURE_2D, texture );

    for (UINT i = 0; i < ARRAY_SIZE(resources); i++)
    {
        funcs->p_glTexStorage2D( GL_TEXTURE_2D, 1, GL_RGBA8, size.cx, size.cy );
        resources[i] = driver_funcs->p_texture_export( texture, &global );
        if (!resources[i]) goto failed;
    }

    funcs->p_glDeleteTextures( 1, &texture );

    make_client_context_current();

    if (d3dkmt_swapchain_create( toplevel, hwnd, size, resources, &swapchain->local, &swapchain->global )) goto failed;

    if (!(win = get_win_ptr( toplevel )) || win == WND_DESKTOP || win == WND_OTHER_PROCESS) goto failed;
    list_add_tail( &win->opengl_swapchains, &swapchain->entry );
    release_win_ptr( win );

    TRACE( "Created external swapchain %p/%#x\n", swapchain, swapchain->global );
    return swapchain->global;

failed:
    WARN( "Failed to create external swapchain\n" );
    free_opengl_swapchain( swapchain );
    return 0;
}
