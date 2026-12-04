# Wine EVR video input format fix (all branches)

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

## Upstream commits

The fix exists in the Wine fork as an ordered series:

| Commit | Subject | How it reaches a build |
| --- | --- | --- |
| `fbbde53` | evr: reject input formats that cannot be rendered | this script |
| `92e17c2` | evr: bring the EVR video fixes from termux-glibc-mangohud into the source | `fix_evr_dxva2.py`, `fix_evr_mf_samples.py`, `fix_evr_mf_mixer_cpu.py`, `fix_d3d9_stretchrect_sysmem.py` |
| `f47b2d7` | evr: drop the duplicated input-type check from evr.c | net effect of the row above, i.e. this script |

`f47b2d7` only removes the second, duplicated check that `92e17c2` had added to
`dlls/evr/evr.c`, so `fbbde53` and `f47b2d7` together are already the final
state and this script applies it exactly once.

## Version / branch matrix

Both workflow jobs (`build-proton` and `build-wine-wow64`) run this script for
every selectable branch, so `proton_branch` / `wine_branch` no longer decide
whether the fix lands:

| Tree | Behaviour |
| --- | --- |
| `dlls/evr/evr.c` byte-identical to 11.18 - 11.23 | checked-in patch, byte exact |
| any other layout (Proton 9.0, Wine 10.x, 11.17, 12.x, no `VERSION` file) | semantic anchor injection around `evr_test_input_type()` |
| no `evr_test_input_type()` or no `MFVideoFormat_*` names | warning, tree unchanged, build continues |
| `dlls/evr/evr.c` missing | warning, tree unchanged, build continues |

The script applies the patch (forward check, then reverse check for already
applied), falls back to the anchor injection, and only then warns, so a failed
match never leaves a half patched tree behind and never breaks a branch build.
Both paths are idempotent, therefore a second run reports `already applied`.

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

## MF 视频渲染器样例分配兜底（`patches/wow64/fix_evr_mf_samples.py`）

有些游戏不用 DirectShow，而是走 **Media Foundation 会话**播放 `video/x-ms-asf` 内嵌视频，
症状是**黑屏有声音**。日志里能直接看到失败点：

```
trace:dxva2:device_manager_processor_service_CreateSurface <manager>, 1920, 1080, 0, 808596553, ...
      # 808596553 = 0x30323449 = I420
warn:evr:sample_allocator_create_samples Unable to allocate 2 samples.
warn:mfplat:session_append_node Failed to initialize sample allocator for the stream, hr 0x8876086c
      # 0x8876086c = D3DERR_INVALIDCALL
warn:mfplat:session_collect_nodes Failed to add node 1.
```

`dlls/evr/sample.c` 的 `sample_allocator_create_samples()` 用 `D3DPOOL_DEFAULT` 创建
平面 YUV 离屏表面，wined3d 不支持这种组合，于是输出节点初始化失败、节点加不进 MF 会话，
视频流整条不建立，音频流照常播放。

注入后的回退链：

1. `D3DPOOL_DEFAULT`（原行为，GPU 表面，最快）；
2. 失败则 WARN 出 subtype / 尺寸 / 格式 / hr，改用 `D3DPOOL_SYSTEMMEM` 重试；
   mixer 的 `VideoProcessBlt` 会落回 CPU 的 YUV→RGB32 转换（见上文性能章节），照样能出图；
3. 仍失败才用 `MFCreate2DMediaBuffer` 系统内存缓冲，保证会话能建起来。

排查时看 `termux_evr_mf_samples:` 开头的 WARN，能直接判断当前走的是哪一级回退。

## MF EVR mixer 平面 YUV 兜底（`patches/wow64/fix_evr_mf_mixer_cpu.py`）

`fix_evr_mf_samples.py` 让样例能创建之后，同一款游戏仍然黑屏有声，日志把失败点推到 mixer：

```
warn:evr:video_mixer_render Failed to get source surface for stream 0, hr 0x80004001.
warn:evr:video_presenter_process_input Failed to allocate a sample, hr 0xc00d4a3e.
warn:evr:video_presenter_schedule_sample Streaming thread hasn't been started.
```

原因链：

1. `I420`（`0x30323449`）在 wined3d 里连 `D3DPOOL_SYSTEMMEM` 都建不出表面，
   样例最终退化为 `MFCreate2DMediaBuffer` 的内存缓冲；
2. mixer 的 `video_mixer_get_sample_surface()` 走
   `IMFMediaBuffer -> IMFGetService(MR_BUFFER_SERVICE) -> IDirect3DSurface9`，
   2D 内存缓冲的 `GetService()` 直接 `return E_NOTIMPL`（`0x80004001`）；
3. mixer 拿不到源表面就 `break`，presenter 永远没有可呈现帧 ⇒ 黑屏有声。

注入内容（`dlls/evr/mixer.c`）：

1. `struct input_stream` 增加 `termux_cpu_surface` / 宽 / 高 缓存字段；
2. 新增 `termux_mixer_yuv_to_rgb32()`：BT.601 有限范围整数 YUV→RGB32；
3. 新增 `video_mixer_termux_cpu_surface()`：`IMF2DBuffer::Lock2D` 取 I420/YV12 平面，
   转进缓存的 `X8R8G8B8` 离屏表面后当作源表面返回；
4. `video_mixer_render()` 在 `GetSampleSurface` 失败时先走 CPU 回退，仍失败才 `break`；
5. `video_mixer_clear_types()` 释放缓存表面。

关键细节：转换表面必须是 `D3DPOOL_DEFAULT`。`d3d9_device_CreateOffscreenPlainSurface()`
会给离屏表面追加 `WINED3D_RESOURCE_ACCESS_MAP_R|MAP_W`，所以 DEFAULT 也能 `LockRect` 写入；
而 `d3d9_device_StretchRect()` 明确拒绝带 CPU 访问标志的 SYSTEMMEM 表面
（`Source resource is not in DEFAULT pool.`），用 SYSTEMMEM 会在 blit 阶段再次失败。

Wine 的 `IDirectXVideoProcessor::VideoProcessBlt` 只是 `StretchRect`（不做色彩空间转换），
而 `fix_evr_dxva2.py` 注入的 CPU 转换只对「源是 D3D 表面」的 YUV 生效，
对 2D 内存缓冲完全不起作用 —— 这就是必须在本层做转换的原因。
源表面变成 RGB32 之后，`video_processor_convert_copy()` 返回 `E_NOTIMPL`，
自然落回 `StretchRect`（RGB32→RGB32，缩放也由它完成）。

排查命令：

```
grep -F 'termux_evr_mf_mixer_cpu' winebug_log.txt | head
grep -F 'using CPU-converted RGB32 surface' winebug_log.txt | wc -l
```

看到 `using CPU-converted RGB32 surface for stream 0` 说明 CPU 回退已接管；
看到 `failed to create 1920x1080 RGB32 surface` 说明连 RGB32 离屏表面都建不出来，
需要继续查 wined3d 设备状态。

### 性能：CPU 转换的实现方式（`b6b7155` 之后优化）

1080p I420→RGB32 是纯 CPU 工作，在 box64/ARM 上很容易吃掉一帧预算，所以内层循环按两点优化：

1. **查表替代 clamp 分支**：三张 2048 字节 LUT（`TERMUX_YUV_LUT_SIZE` / `TERMUX_YUV_LUT_BIAS`），
   索引 `((298 * (Y - 16) + chroma + 128) >> 8) + BIAS`，把上下限裁剪变成一次查表；
2. **两像素共用一个色度**：I420/YV12 的 U/V 是 2x2 采样，所以一次循环处理 2 个 Y，
   色度乘法（`409*v`、`-100*u - 208*v`、`516*u`）每 2 像素只算一次。

同时每 60 帧输出一条统计，用来判断到底是不是 CPU 转换的锅：

```
warn:evr:termux_evr_mf_mixer_cpu: 120 frames, cpu convert 7.2 ms/frame, interval 41.6 ms (24.0 fps).
```

- `cpu convert` 大（接近或超过一帧预算）→ 继续优化转换循环（多线程/跳采样）；
- `cpu convert` 很小但 `interval` 很大 → 瓶颈不在转换，去查解码（gstreamer）或
  播放端 `StretchRect`/present 的等待。

### 修正：直接 LockRect 默认池表面会卡死（`bbd1493` + 本次）

上一版直接把 RGB32 写成 `D3DPOOL_DEFAULT` 表面（每帧 `LockRect` 写显存）。实测效果是
“流畅但会卡死”，原因在于：

- `D3DPOOL_DEFAULT` 表面 `LockRect` 会要求 wined3d 把 GPU 表面映射到 CPU，
  在 Zink/Turnip 下会和 GL 线程抢同一把锁，偶发整进程挂住；
- 同时每帧还 `LockDevice`/`UnlockDevice` 一次，与 presenter 自己的设备锁产生交互。

现在改成：

1. 转换写进 `D3DPOOL_SYSTEMMEM` 表面（纯 CPU 内存，不碰 GPU 映射）；
2. 用 `IDirect3DDevice9::UpdateSurface` 把数据上传到缓存的 `D3DPOOL_DEFAULT` 表面，
   作为 `SrcSurface` 交给 `StretchRect`（d3d9 明确拒绝 SYSTEMMEM 源表面）；
3. 设备句柄直接用 `IDirect3DSurface9::GetDevice(rt)` 拿，不再 `LockDevice`；
4. 每帧只记录耗时，单帧超过 80 ms 打一条 `slow frame` WARN，便于定位卡顿点。

新一轮日志看这几条：

```
grep -F 'termux_evr_mf_mixer_cpu' winebug_log.txt | tail
grep -F 'slow frame' winebug_log.txt | head
```

- 有 `slow frame`：转换/上传偶发变慢，看数值是转换还是上传；
- 完全没有新日志且画面静止：进程已经挂住，下一步用 `winedbg` / `proton` 线程栈定位。

### 调试开关（卡死排查用）

这一版加了两个环境变量，用来判断问题是否出在 CPU 回退本身：

| 变量 | 作用 |
|---|---|
| `WINE_EVR_NO_CPU_FALLBACK=1` | 完全关闭 mixer 的 CPU 回退（回到原来的黑屏行为，音频照常） |
| `WINE_EVR_TRACE_FRAMES=1` | 每帧打印 `frame enter` / `frame leave hr ...`，确认卡在哪一帧、是进函数前就停还是函数内部停 |

排查已确认的事实（来自用户提供的进程转储）：

- `VmRSS` 稳定在 1.28 GB（`VmSize` 6.7 GB），没有内存暴涨；
- 62 个线程几乎全部在 `futex_wait_queue_me`，主线程在 `common_nsleep`，2 秒内只涨 7 个 CPU tick；
- 同时存在 8 个 `av:h264:df*`、`asfdemux0`、`qtdemux0`、`multiqueue*`、3 对 `WSI swapchain` 线程。

即：不是内存耗尽、不是某线程死循环，而是整进程互相等待（丢失唤醒 / 样本饥饿一类）。
用 `WINE_EVR_NO_CPU_FALLBACK=1` 复现一次即可判断是否 CPU 回退引入：
关掉后若不再卡死（黑屏但音频正常），说明问题在回退路径；仍然卡死则是 MF sink / gst 侧上游逻辑。

### 卡死根因与最终形态（`WINE_EVR_NO_CPU_FALLBACK=1` 对照实验）

用户实测：

- 默认（启用 CPU 回退）：画面正常、约 20–60 秒后整进程卡死，音频也停；
- `WINE_EVR_NO_CPU_FALLBACK=1`：黑屏有声，**长时间不卡死**。

→ 卡死由 CPU 回退路径引入。进程转储显示 `VmRSS` 稳定在 1.28 GB、62 线程几乎全部
`futex_wait_queue_me`，属于锁等待而不是内存问题；上一版每帧一次
`IDirect3DDevice9::UpdateSurface`（提交上传并等待）正好符合这个特征。

最终做法改成「零额外提交」：

1. mixer 把 RGB32 写进缓存的 `D3DPOOL_SYSTEMMEM` 离屏表面，**直接把它当 SrcSurface 返回**；
2. 新增 `patches/wow64/fix_d3d9_stretchrect_sysmem.py`：把 `d3d9_device_StretchRect()`
   里“源表面带 CPU 访问就拒绝”改成只拒绝纹理级表面（`&& src->texture`），
   离屏纯表面（`texture == NULL`）放行；
3. 上传由 wined3d 在 `wined3d_device_context_blt()` 内部用 `load_location` 完成，
   视频线程不再额外提交、也不再等待上传完成。

保留的调试开关：`WINE_EVR_NO_CPU_FALLBACK=1`（关回退）、`WINE_EVR_TRACE_FRAMES=1`（逐帧 enter/leave）。

### 回归：SYSTEMMEM 源表面在 dxva2 blit 里被拒（黑屏有声）

把上传完全交给 blit（`D3DPOOL_SYSTEMMEM` 直接当源）后实测**又变回黑屏有声**，日志：

```
warn:evr:video_mixer_termux_cpu_surface ... frame leave hr 0.   (1118 次，转换全部成功)
warn:dxva2:video_processor_VideoProcessBlt Failed to copy sample 0, hr 0x8876086c (convert hr 0x80004001).  (1118 次)
```

即 converter 每帧都对，但 `VideoProcessBlt` -> `IDirect3DDevice9::StretchRect` 全部失败，
渲染目标只剩 `ColorFill` 的背景色，所以黑屏但有声音。
`termux_d3d9_stretch_sysmem` 已把“CPU 源表面”的检查收窄为 `&& src->texture`，
说明失败发生在 wined3d 的 blit 内部（系统内存源无法在那里同步上传）。

结论与最终形态：
1. mixer 的缓存表面改回 `D3DPOOL_DEFAULT`（`D3DFMT_X8R8G8B8`），CPU 写完后直接作为源表面返回；
   这与 DirectShow 路径一致，也是唯一验证过能出画的方式。
2. 不再调用 `UpdateSurface`，也不做 `LockDevice`；只对源表面 `LockRect`/`UnlockRect`。
3. 新增 `WINE_EVR_MAX_FPS`（**默认 30**，设 0 关闭上限）：超过该帧率时直接复用上一帧表面，
   不做转换也不做新的 GPU blit，用于把锁/提交频率压下来（排查卡死与降载）。
4. `fix_d3d9_stretchrect_sysmem.py` 保留但不再是主路径（默认池源不会触发它）。

### 第六轮：撤销限帧，改为「系统内存转换 + 单次 GPU blit 上传」

用户复测两个配置：
- 默认（`WINE_EVR_MAX_FPS=30`）：播放有延迟、卡顿，仍会卡画面；
- `WINE_EVR_MAX_FPS=0`（不限帧）：播放流畅，但过一会儿仍卡住。

→ 限帧方案有害（复用旧帧会让画面与样本时间戳错位，表现就是持续延迟），已删除。

新日志（不限帧）关键事实：
- `frame enter` / `frame leave hr 0.` 一直交替到日志末尾才突然断掉；
- `Failed to copy sample` = 0，`Failed to get source surface` = 0；
- 最后一条是 `sample_copier_transform_ProcessOutput` -> `sample_allocator_AllocateSample`。

即：转换与 blit 都在正常工作，卡死发生在 MF 渲染链继续排队取样本时，而不是转换失败；
结合前几次转储（全线程 `futex_wait`，`VmRSS` 不涨），指向每帧在默认池表面上做
`LockRect`（GPU 资源的映射/上传同步）与 swapchain 互等。

本版做法：
1. CPU 只写 `D3DPOOL_SYSTEMMEM` 表面（纯内存，不触发 GPU 同步）；
2. 每帧用一次 `IDirect3DDevice9::StretchRect` 把 sysmem 表面 blit 到缓存的
   `D3DPOOL_DEFAULT` 表面，再把默认池表面交给 dxva2；上传在 wined3d 的 blit 内部完成；
3. 若该 blit 失败，自动退回「直接写默认池表面」，并打印一次
   `blit upload failed, hr ... (src WxH fmt pool -> dst WxH fmt pool)`；
4. 每 60 帧的统计行改为 `convert+upload N ms/frame ... upload blit|default-pool`。

新增日志关键字：`blit upload failed`、`upload blit`、`upload default-pool`。
