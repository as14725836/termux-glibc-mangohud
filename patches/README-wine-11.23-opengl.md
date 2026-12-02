# Wine 11.23 OpenGL swapchain fallback fix

The Wine WoW64 workflow applies `wine-11.23-opengl-swapchain-context.patch`
after source preparation and before configure. The helper reads the source
`VERSION` file and only accepts Wine 11.23 (including a staging suffix).
Other versions, including 11.22, 11.23.1 and 11.24, are left untouched.

Wine 11.23 creates a helper GL context before exporting remote swapchain
textures. If export fails, the original function exits without deleting its
temporary texture or restoring the client context. In particular, the X11 GLX
backend's texture export callback is unimplemented and returns zero.
The patch restores the client context and deletes the temporary texture on
this failure path. It also stops GL commands when helper activation fails.
It does not implement GLX texture export or change the successful swapchain
path. This fixes the identified failure-path defect; confirming the reported
OpenGL regression still requires testing the rebuilt Wine on the affected device.

To apply manually from the build repository:

```sh
python3 -B patches/apply_wine_11_23_opengl.py /path/to/wine-source
```

Application is checked before any write, repeat application is safe, and an
unrecognized 11.23 source layout stops the build. No backup files are created.
To run the version-gating and compiled C regression checks:

```sh
python3 -B -m unittest discover -s patches/tests -p 'test_wine_11_23_opengl.py' -v
```
