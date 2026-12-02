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

Generated-by: LLM
