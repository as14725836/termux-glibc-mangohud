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

/* Unmodified opengl_context_init, Kron4ek/wine-tkg
 * 749b1b32bd17a2acf53f08cd189f0ddea7ae6dfa, Wine 11.23. */
static void opengl_context_init( struct opengl_context *context )
{
#define USE_GL_EXT(x) [x] = TRUE,
    static const BOOLEAN exposed_extensions[GL_EXTENSION_COUNT] = { ALL_GL_CLIENT_EXTS ALL_WGL_EXTS };
#undef USE_GL_EXT
    struct opengl_context *root = get_root_context( context->attrs );
    const struct opengl_funcs *funcs = &display_funcs;
    struct opengl_client_context *client;
    BOOL doublebuffer;
    const char *str;
    size_t len;

    if (!(str = (const char *)funcs->p_glGetString( GL_VERSION ))) str = "1.0";
    parse_version( str, &context->attrs.major, &context->attrs.minor );

    if (context->attrs.major >= 3)
    {
        if (context->attrs.major > 3 || context->attrs.minor > 1)
            funcs->p_glGetIntegerv( GL_CONTEXT_PROFILE_MASK, (GLint *)&context->attrs.profile );
        funcs->p_glGetIntegerv( GL_CONTEXT_FLAGS, (GLint *)&context->attrs.flags );
    }

    TRACE( "context %p attrs %s version %s\n", context, debugstr_opengl_context_attrs( &context->attrs ), str );

    parse_current_extensions( context->attrs.major, context->extensions );

    if ((client = opengl_client_context_from_client( context->client_context )))
    {
        client->attrs = context->attrs;

        if ((len = strlen( str )) >= ARRAY_SIZE(client->version_str)) FIXME( "version_str buffer too small, need %zu\n", len );
        lstrcpynA( client->version_str, str, ARRAY_SIZE(client->version_str) );

        client->extensions[GL_EXT_memory_object_win32] = context->extensions[GL_EXT_memory_object_fd];
        client->extensions[GL_EXT_semaphore_win32] = context->extensions[GL_EXT_semaphore_fd];

        for (UINT i = MIN_GL_EXTENSION; i <= MAX_GL_EXTENSION; i++)
        {
            if (!context->extensions[i]) continue;
            if (!enabled_extensions[i]) TRACE( "-- %s (disabled)\n", all_extensions[i].name );
            else if (!exposed_extensions[i]) TRACE( "-- %s (hidden)\n", all_extensions[i].name );
            client->extensions[i] = enabled_extensions[i] && exposed_extensions[i];
        }
        for (UINT i = MIN_WGL_EXTENSION; i <= MAX_WGL_EXTENSION; i++)
        {
            if (!root->extensions[i]) continue;
            if (!enabled_extensions[i]) TRACE( "-- %s (disabled)\n", all_extensions[i].name );
            else if (!exposed_extensions[i]) TRACE( "-- %s (hidden)\n", all_extensions[i].name );
            client->extensions[i] = enabled_extensions[i] && exposed_extensions[i];
        }
    }

    doublebuffer = !!(pixel_formats[context->attrs.format - 1].pfd.dwFlags & PFD_DOUBLEBUFFER);
    context->draw_buffers[0] = doublebuffer ? GL_BACK : GL_FRONT;
    context->read_buffer = doublebuffer ? GL_BACK : GL_FRONT;

    context->initialized = TRUE;
}
