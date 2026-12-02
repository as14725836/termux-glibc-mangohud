# Wine EVR video input format fix (11.18+)

## Symptom

A game plays its opening movie (or any in-game video) through DirectShow with
working audio, but the video window stays black. The Wine log fills up with
one line per frame:

```
00e8:fixme:evr:evr_render Unhandled input type {32315659-0000-0010-8000-00aa00389b71}.
```

`{32315659-...}` is the **YV12** FOURCC, the format produced by
gst-based MPEG-1/MPEG-2 software decoders (the game in question ships an
MPEG-PS opening, `mpegpsdemux` -> MPEG-1 video -> YV12).

## Root cause

`dlls/evr/evr.c` has two different opinions about the accepted formats:

* `evr_render()` copies only `ARGB32`, `RGB32`, `YUY2` and `NV12` samples. Any
  other subtype hits a `FIXME` and the sample is dropped (`E_NOTIMPL`).
* `evr_test_input_type()` delegates the check to
  `IMFTransform_SetInputType(..., MFT_SET_TYPE_TEST_ONLY)`, and the mixer input
  accepts almost any subtype.

So a YV12 stream connects successfully and then every single frame is thrown
away. The audio stream is independent, which is why the movie is not silent.

## Fix

`wine-evr-reject-unsupported-input.patch` rejects every subtype that
`evr_render()` cannot copy during media type negotiation. The DirectShow
connection loop then tries the next format offered by the decoder, which is
`YUY2` here, and `wg_parser`'s existing `videoconvert` performs the
YV12 -> YUY2 conversion. Negotiation and rendering capability stay in sync.

## Version matrix

`dlls/evr/evr.c` is byte-identical from Wine 11.18 through 11.23, so one patch
covers the whole range:

| Wine version | Behaviour |
| --- | --- |
| < 11.18 | skipped |
| 11.18 - 11.23 | patch applied |
| > 11.23 | best-effort: a mismatch only warns, the build continues |

`apply_wine_evr_fixes.py` does a forward check, then a reverse check (already
applied), before writing anything, so a failed match never leaves a half
patched tree behind.

## Notes

* Unrelated log noise (`Need to specify a color matrix ... YV12`, quartz
  `E_NOINTERFACE` stubs, dxva2 semi-stubs, DSound underrun) does not cause the
  black frame.
* If a game insists on YV12 and the graph fails instead of falling back, the
  next step would be a real YV12 copy path in `evr_copy_sample_buffer()` plus
  matching D3D surface support, which is a much larger change.

## Video playback performance (`patches/wow64/fix_evr_dxva2.py`)

The whitelist above only decides whether the frame is accepted. Frames that the
renderer cannot copy as-is still need a colour space conversion, and
`fix_evr_dxva2.py` provides it in `video_processor_convert_copy()`.

That path is the most expensive part of EVR playback on Android: the sample is
read back from GPU memory, converted per pixel on the CPU and uploaded again.
The helper therefore:

* converts through 2048 entry LUTs instead of per-pixel clamping branches, and
  hoists the chroma terms out of the inner loop;
* caches the temporary `D3DFMT_X8R8G8B8` surface per (device, size) instead of
  creating and releasing one per frame;
* converts only the `src_rect` window and keeps the chroma planes 2x2 aligned;
* logs a timing line every 120 converted frames, e.g.
  `120 YUV->RGB32 conversions (1280x720 format 0x32595559), avg 7 ms/frame.`

When a report says "video plays but the frame rate is low", grep the log for
`Dropping frame due to QoS` (GStreamer is dropping frames because the pipeline
misses its deadline) and for the conversion timing line above:

* conversion lines present and slow -> the CPU conversion is the bottleneck;
* no conversion lines at all -> the playback path never reaches the helper and
  the cost is elsewhere (wined3d command stream, GL/Zink present, mixer copy).

`patches/tests/test_wine_evr_dxva2.py` compiles the helper against a minimal
d3d9 shim (`patches/tests/wine_evr_convert_harness.h`) and checks every
supported input format against a reference implementation, plus the sub-rect
clipping and the surface cache behaviour.
Generated-by: LLM
