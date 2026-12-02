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

/* Unmodified get_thread_context from Kron4ek/wine-tkg
 * 749b1b32bd17a2acf53f08cd189f0ddea7ae6dfa (Wine 11.23). */
static struct opengl_context *get_thread_context( struct opengl_context *root, struct opengl_drawable *drawable )
{
    struct opengl_context_attrs attrs = root ? root->attrs : core_attrs;
    struct opengl_thread_data *data = get_opengl_thread_data();
    struct opengl_context **context;

    if (!root && !(root = get_root_context( attrs ))) return NULL;

    if (attrs.profile & WGL_CONTEXT_COMPATIBILITY_PROFILE_BIT_ARB && driver_funcs->broken_sharing) context = &data->compat_context;
    else if (attrs.no_error) context = &data->noerror_context;
    else context = &data->core_context;

    /* re-create the context if the drawable we want to activate uses a different format */
    if (drawable && driver_funcs->context_format) attrs.format = drawable->format;
    if (*context && attrs.format && (*context)->attrs.format != attrs.format)
    {
        driver_funcs->p_context_destroy( *context );
        *context = NULL;
    }

    if (!*context) *context = internal_context_create( attrs, root );
    return *context;
}
