static BOOL make_thread_context_current( struct opengl_context *root, struct opengl_drawable *drawable )
{
    return make_internal_context_current( get_thread_context( root ? root->attrs : core_attrs ), drawable );
}
