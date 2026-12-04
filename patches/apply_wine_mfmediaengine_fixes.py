#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""MF MediaEngine frame-server fixes (7 commits from as14725836/wine).

Source commits (branch upgrade/dwproton-11.0-17):
  1. mfmediaengine: start frame server playback implicitly and report the first frame as ready
  2. mfmediaengine: stamp the build and log the frame server mode decision
  3. mfmediaengine: treat the initial paused state as autoplay for frame server sources
  4. mfmediaengine: log every engine event, report canplaythrough and periodic timeupdate
  5. mfmediaengine: move the event probe helper after the engine struct
  6. mfmediaengine: add a volume override switch and log the applied volume
  7. mfmediaengine: ignore mute requests for frame server streams by default

Why a semantic injector instead of a git patch: the seven commits are byte
identical only against wine 11.0 trees.  The Wine/Proton branches built by this
workflow span wine 9.x, 10.x and 11.x layouts, so every hunk below is anchored on
stable code fragments, applied independently and idempotently.  Optional hunks
that do not exist in older trees (frame sink tick, per-channel volume) report
"skip" instead of failing.

Usage: apply_wine_mfmediaengine_fixes.py <wine-source-dir> [--dry-run]
Last line of output: injected | already | partial | error
"""

import os
import re
import sys

MAIN = os.path.join("dlls", "mfmediaengine", "main.c")

HELPERS = '''static BOOL termux_frame_server_autoplay_disabled(void)
{
    const char *value = getenv("WINE_MF_NO_FRAME_SERVER_AUTOPLAY");

    return value && value[0];
}
static void termux_event_notify(struct media_engine *engine, unsigned int event,
        DWORD_PTR param1, DWORD param2)
{
    WARN("termux_mf_event: %u, %lu, %lu.\\n", event, (unsigned long)param1, (unsigned long)param2);
    IMFMediaEngineNotify_EventNotify(engine->callback, event, param1, param2);
}
static double termux_forced_volume(double volume)
{
    const char *value = getenv("WINE_MF_FORCE_VOLUME");

    if (value && value[0])
        return atof(value);
    return volume;
}
/* A frame server source whose audio track is muted by the application would end
 * up silent on Wine even when the same build is audible on Windows.  Ignore such
 * mute requests unless explicitly allowed. */
static BOOL termux_should_ignore_zero_volume(void)
{
    const char *value = getenv("WINE_MF_ALLOW_ZERO_VOLUME");

    return !(value && value[0]);
}
'''

AUTOPLAY = '''    WARN("termux_mf_load: mode %d, play_pending %d, pause_requested %d, autoplay_disabled %d.\\n",
            (int)engine->mode, !!(engine->flags & FLAGS_ENGINE_PLAY_PENDING),
            !!(engine->flags & FLAGS_ENGINE_PAUSE_REQUESTED), termux_frame_server_autoplay_disabled());
    if (!start_playback && engine->mode == MEDIA_ENGINE_FRAME_SERVER_MODE
            && !(engine->flags & FLAGS_ENGINE_PAUSE_REQUESTED)
            && !termux_frame_server_autoplay_disabled())
    {
        WARN("termux_mf_probe: frame server source loaded, starting playback implicitly.\\n");
        start_playback = TRUE;
    }
'''

BUILD_STAMP = '''    WARN("termux_mf_build: v6 frame-server patch, mode %d, hwnd %llu, format hr %#lx.\\n",
            (int)engine->mode, (unsigned long long)playback_hwnd, hr);
'''

RESULT = []


def report(name, status):
    RESULT.append((name, status))
    print("%-34s %s" % (name, status))


def load(root):
    path = os.path.join(root, MAIN)
    if not os.path.isfile(path):
        print("missing " + MAIN)
        return None, None
    with open(path, "r", encoding="utf-8", errors="surrogateescape") as f:
        return path, f.read()


def struct_span(src):
    m = re.search(r"^struct media_engine\n\{\n", src, re.M)
    if not m:
        return None, None
    end = src.find("\n};\n", m.end())
    if end < 0:
        return None, None
    return m.end(), end


def ensure_include(src):
    if "#include <stdlib.h>" in src:
        return src, "already"
    anchor = "#include <stdarg.h>\n"
    if anchor not in src:
        return src, "skip"
    return src.replace(anchor, anchor + "#include <stdlib.h>\n", 1), "ok"


def ensure_flag(src):
    """Add FLAGS_ENGINE_PAUSE_REQUESTED, taking the next free bit."""
    if "FLAGS_ENGINE_PAUSE_REQUESTED" in src:
        return src, "already"
    m = re.search(r"^enum media_engine_flags\n\{\n", src, re.M)
    if not m:
        return src, "miss"
    close = src.find("\n};", m.end())
    if close < 0:
        return src, "miss"
    values = [int(v, 16) for v in re.findall(r"= (0x[0-9a-fA-F]+)", src[m.end():close])]
    if not values:
        return src, "miss"
    bit = max(values) * 2
    if bit > 0x40000000:
        return src, "miss"
    insert = "\n    FLAGS_ENGINE_PAUSE_REQUESTED = 0x%x," % bit
    return src[:close] + insert + src[close:], "ok"


def ensure_struct_field(src):
    if "termux_last_timeupdate" in src:
        return src, "already"
    start, end = struct_span(src)
    if start is None:
        return src, "skip"
    if "CRITICAL_SECTION cs;" not in src[start:end]:
        return src, "skip"
    idx = src.rfind("\n", start, end)
    return src[:idx] + "\n    MFTIME termux_last_timeupdate;" + src[idx:], "ok"


def ensure_helpers(src):
    if "termux_event_notify" in src:
        return src, "already"
    start, end = struct_span(src)
    if start is None:
        return src, "miss"
    pos = end + len("\n};\n")
    return src[:pos] + HELPERS + src[pos:], "ok"


def rewrite_events(src):
    if "termux_event_notify(engine" in src:
        return src, "already"
    pat = re.compile(
        r"IMFMediaEngineNotify_EventNotify\(engine->callback, "
        r"([^,;\n]+?), 0, 0\)")
    src, n = pat.subn(lambda m: "termux_event_notify(engine, %s, 0, 0)" % m.group(1), src)
    if not n:
        return src, "skip"
    return src, "ok"


def ensure_autoplay(src):
    if "starting playback implicitly" in src:
        return src, "already"
    # Two known upstream layouts:
    #   dwproton / patched wine: start_playback = engine->flags & FLAGS_ENGINE_PLAY_PENDING;
    #   vanilla wine 11.x:       start_playback = (engine->flags & FLAGS_ENGINE_PLAY_PENDING) || !(engine->flags & FLAGS_ENGINE_PAUSED);
    anchors = (
        "    start_playback = engine->flags & FLAGS_ENGINE_PLAY_PENDING;\n",
        "    start_playback = (engine->flags & FLAGS_ENGINE_PLAY_PENDING) || !(engine->flags & FLAGS_ENGINE_PAUSED);\n",
    )
    for anchor in anchors:
        if anchor in src:
            return src.replace(anchor, anchor + AUTOPLAY, 1), "ok"
    return src, "miss"


def ensure_canplaythrough(src):
    if "MF_MEDIA_ENGINE_EVENT_CANPLAYTHROUGH" in src:
        return src, "already"
    m = re.search(r"^([ \t]+).*?MF_MEDIA_ENGINE_EVENT_CANPLAY, 0, 0\);\n", src, re.M)
    if not m:
        return src, "skip"
    indent = m.group(1)
    if "termux_event_notify(engine" in src:
        new = indent + "termux_event_notify(engine, MF_MEDIA_ENGINE_EVENT_CANPLAYTHROUGH, 0, 0);\n"
    else:
        new = indent + "IMFMediaEngineNotify_EventNotify(engine->callback, MF_MEDIA_ENGINE_EVENT_CANPLAYTHROUGH, 0, 0);\n"
    return src[:m.end()] + new + src[m.end():], "ok"


def ensure_setvolume(src):
    """Ignore a mute request for a frame server stream.

    The guard is inserted right after EnterCriticalSection() inside SetVolume and
    returns early, so the existing if/else chain is never rewritten.  Rewriting it
    broke the build on trees whose SetVolume differs from wine 11.0.
    """
    if "ignoring a request to mute" in src:
        return src, "already"
    m = re.search(r"static HRESULT WINAPI media_engine_SetVolume\([^)]*\)\n\{\n", src)
    if not m:
        return src, "miss"
    body_end = src.find("\n}\n", m.end())
    if body_end < 0:
        return src, "miss"
    body = src[m.end():body_end]
    anchor = "    EnterCriticalSection(&engine->cs);\n"
    if anchor not in body:
        return src, "miss"
    guard = ("    if (!volume && engine->mode == MEDIA_ENGINE_FRAME_SERVER_MODE\n"
             "            && termux_should_ignore_zero_volume())\n"
             "    {\n"
             "        WARN(\"termux_mf_probe: ignoring a request to mute the frame server stream.\\n\");\n"
             "        LeaveCriticalSection(&engine->cs);\n"
             "        return S_OK;\n"
             "    }\n")
    body = body.replace(anchor, anchor + guard, 1)
    return src[:m.end()] + body + src[body_end:], "ok"


def ensure_apply_volume(src):
    """Support both the per-channel and the master-volume implementations."""
    if "termux_mf_volume" in src:
        return src, "already"

    channel = "IMFAudioStreamVolume_SetChannelVolume(as_volume, i, engine->volume)"
    master = "IMFSimpleAudioVolume_SetMasterVolume(sa_volume, engine->volume)"

    if channel in src:
        m = re.search(r"^([ \t]+)for \(i = 0; i < count; i\+\+\)\n", src, re.M)
        if not m:
            return src, "skip"
        indent = m.group(1)
        log = (indent + "WARN(\"termux_mf_volume: engine %.3f, applied %.3f, channels %u.\\n\",\n"
               + indent + "        engine->volume, termux_forced_volume(engine->volume), count);\n")
        src = src[:m.start()] + log + src[m.start():]
        src = src.replace(channel, channel.replace("engine->volume", "termux_forced_volume(engine->volume)"), 1)
        return src, "ok"

    if master in src:
        src = src.replace(master, master.replace("engine->volume", "termux_forced_volume(engine->volume)"), 1)
        m = re.search(r"^static void media_engine_apply_volume\([^)]*\)\n\{\n", src, re.M)
        if not m:
            return src, "skip"
        log = ("    WARN(\"termux_mf_volume: engine %.3f, applied %.3f.\\n\",\n"
               "            engine->volume, termux_forced_volume(engine->volume));\n")
        src = src[:m.end()] + log + src[m.end():]
        return src, "ok"

    return src, "skip"


def ensure_build_stamp(src):
    """Log the mode decision without splitting the if/else chain that sets it."""
    if "termux_mf_build" in src:
        return src, "already"
    pos = src.find("IMFAttributes_GetUINT64(attributes, &MF_MEDIA_ENGINE_PLAYBACK_HWND, &playback_hwnd);")
    if pos < 0:
        return src, "skip"
    idx = src.find("\n    return S_OK;\n", pos)
    if idx < 0:
        return src, "skip"
    return src[:idx + 1] + BUILD_STAMP + src[idx + 1:], "ok"


def ensure_tick(src):
    """Report FIRSTFRAMEREADY and drive a periodic TIMEUPDATE from the clock."""
    m = re.search(r"static HRESULT WINAPI media_engine_OnVideoStreamTick\([^)]*\)\n\{\n", src)
    if not m:
        return src, "skip"
    body_end = src.find("\n}\n", m.end())
    if body_end < 0:
        return src, "skip"
    body = src[m.end():body_end]
    if "video_frame_sink_get_pts" not in body:
        # wine 9.x style engines have no frame sink tick; nothing to do there.
        return src, "skip"
    changed = False

    if "FLAGS_ENGINE_FIRST_FRAME" not in body:
        decl = "    struct media_engine *engine = impl_from_IMFMediaEngineEx(iface);\n"
        if decl not in body:
            return src, "skip"
        body = body.replace(decl, decl + "    BOOL first_frame = FALSE;\n", 1)
        anchor = ("        if (SUCCEEDED(IMFPresentationClock_GetTime(engine->clock, &clocktime)))\n"
                  "            hr = video_frame_sink_get_pts(engine->presentation.frame_sink, clocktime, pts);\n"
                  "        else\n"
                  "            hr = S_FALSE;\n")
        if anchor not in body:
            return src, "skip"
        detect = ("        if (hr == S_OK && !(engine->flags & FLAGS_ENGINE_FIRST_FRAME))\n"
                  "        {\n"
                  "            media_engine_set_flag(engine, FLAGS_ENGINE_FIRST_FRAME, TRUE);\n"
                  "            first_frame = TRUE;\n"
                  "        }\n")
        body = body.replace(anchor, anchor + detect, 1)
        leave = "    LeaveCriticalSection(&engine->cs);\n"
        if leave not in body:
            return src, "skip"
        body = body.replace(leave,
                            leave + "    if (first_frame)\n"
                                    "        termux_event_notify(engine, MF_MEDIA_ENGINE_EVENT_FIRSTFRAMEREADY, 0, 0);\n", 1)
        changed = True

    if "time_update" not in body:
        if "    BOOL first_frame = FALSE;\n" in body:
            body = body.replace("    BOOL first_frame = FALSE;\n",
                                "    BOOL first_frame = FALSE, time_update = FALSE;\n", 1)
        elif "BOOL first_frame = FALSE, time_update = FALSE;" not in body:
            return src, "skip"
        hook = ("        if (SUCCEEDED(IMFPresentationClock_GetTime(engine->clock, &clocktime))\n"
                "                && (clocktime < engine->termux_last_timeupdate\n"
                "                    || clocktime - engine->termux_last_timeupdate >= 2500000))\n"
                "        {\n"
                "            engine->termux_last_timeupdate = clocktime;\n"
                "            time_update = !first_frame;\n"
                "        }\n")
        m2 = re.search(r"\n    \}\n\s*\n    LeaveCriticalSection\(&engine->cs\);", body)
        if not m2:
            return src, "skip"
        pos = m2.start() + 1
        body = body[:pos] + hook + body[pos:]
        notify = ("    if (first_frame)\n"
                  "        termux_event_notify(engine, MF_MEDIA_ENGINE_EVENT_FIRSTFRAMEREADY, 0, 0);\n")
        if notify not in body:
            return src, "skip"
        body = body.replace(
            notify,
            notify + "    if (!first_frame && time_update)\n"
                     "        termux_event_notify(engine, MF_MEDIA_ENGINE_EVENT_TIMEUPDATE, 0, 0);\n",
            1)
        changed = True

    if body.count("{") != body.count("}"):
        return src, "skip"
    if not changed:
        return src, "already"
    return src[:m.end()] + body + src[body_end:], "ok"


STEPS = [
    ("stdlib-include", ensure_include, False),
    ("pause-requested-flag", ensure_flag, True),
    ("timeupdate-field", ensure_struct_field, False),
    ("event-helpers", ensure_helpers, True),
    ("event-probe", rewrite_events, False),
    ("frame-server-autoplay", ensure_autoplay, True),
    ("canplaythrough", ensure_canplaythrough, False),
    ("volume-ignore-zero", ensure_setvolume, True),
    ("volume-override", ensure_apply_volume, False),
    ("build-stamp", ensure_build_stamp, False),
    ("tick-timeupdate", ensure_tick, False),
]


def main(argv):
    dry = "--dry-run" in argv
    args = [a for a in argv[1:] if not a.startswith("--")]
    if not args:
        print("usage: apply_wine_mfmediaengine_fixes.py <wine-source-dir> [--dry-run]")
        return 2
    path, src = load(args[0])
    if src is None:
        print("error")
        return 0
    original = src
    critical_fail = False
    for name, fn, critical in STEPS:
        try:
            src, status = fn(src)
        except Exception as exc:  # keep the build alive, report and move on
            src, status = src, "error: %s" % exc
        report(name, status)
        if critical and status not in ("ok", "already"):
            critical_fail = True
    changed = src != original
    if changed and not dry:
        with open(path, "w", encoding="utf-8", errors="surrogateescape") as f:
            f.write(src)
    ok = sum(1 for _, s in RESULT if s == "ok")
    bad = sum(1 for _, s in RESULT if s.startswith("error"))
    if bad or critical_fail:
        print("partial")
    elif ok == 0:
        print("already")
    else:
        print("injected")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))