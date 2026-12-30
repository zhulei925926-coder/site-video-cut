"""Render at the source display dimensions and nominal rate. Intervals are half-open."""
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from fractions import Fraction
from functools import lru_cache
from pathlib import Path
from tempfile import TemporaryDirectory

import imageio_ffmpeg
from pymediainfo import MediaInfo

if __package__:
    from .studio_ass import frame, write_tracks
    from .studio_plan import probe_video
else:
    from studio_ass import frame, write_tracks
    from studio_plan import probe_video


def _run(folder, *args):
    subprocess.run([imageio_ffmpeg.get_ffmpeg_exe(), "-nostdin", "-v", "error", "-n",
                    *map(str, args)], cwd=folder, check=True)


def _pixel(video):
    return "yuv420p10le" if video["bit_depth"] == 10 else "yuv420p"


def _overlay(video):
    return "overlay=format=yuv420p10" if video["bit_depth"] == 10 else "overlay=format=yuv420"


def _timing(video, expression="N"):
    return f"settb={1 / Fraction(video['fps'])},setpts='{expression}'"


@lru_cache(maxsize=8)
def _hardware(width, height, fps, ten, hevc):
    # Merely listing VideoToolbox encoders doesn't prove the process has
    # access to one. Test this exact mode before starting a long render.
    if sys.platform != "darwin":
        return ()
    codec = "hevc" if hevc else "h264"
    options = ["-c:v", codec + "_videotoolbox", "-q:v", "85",
               "-pix_fmt", "p010le" if ten else "yuv420p"]
    if hevc:
        options += ["-tag:v", "hvc1", "-profile:v", "main10" if ten else "main"]
    try:
        subprocess.run([imageio_ffmpeg.get_ffmpeg_exe(), "-nostdin", "-v", "error",
                        "-f", "lavfi", "-i", f"color=s={width}x{height}:r={fps}",
                        "-frames:v", "2", *options, "-f", "null", "-"],
                       check=True, stderr=subprocess.PIPE, timeout=15)
    except (subprocess.CalledProcessError, subprocess.TimeoutExpired):
        return ()
    return tuple(options)


def _color_filter(video):
    # Encoders can inherit frame properties over the stream options. Keep the
    # RGB still's ICC profile out of the YUV container and synchronize both.
    settings = [f"{key}={video[field]}" for field, key in (
        ("color_primaries", "color_primaries"), ("transfer", "color_trc"),
        ("matrix", "colorspace"), ("range", "range")) if video.get(field)]
    return "sidedata=mode=delete:type=ICC_PROFILE" + (",setparams=" + ":".join(settings) if settings else "")


def _color_args(video, codec):
    """Write matching container and bitstream tags, including VideoToolbox."""
    ids = {"bt709": 1, "bt470bg": 5, "smpte170m": 6, "bt2020": 9, "bt2020nc": 9,
           "iec61966-2-1": 13, "bt2020-10": 14, "pc": 1, "tv": 0}
    options, vui = [], []
    for field, flag, key in (("color_primaries", "-color_primaries", "colour_primaries"),
                             ("transfer", "-color_trc", "transfer_characteristics"),
                             ("matrix", "-colorspace", "matrix_coefficients"),
                             ("range", "-color_range", "video_full_range_flag")):
        value = video.get(field)
        if value:
            options.extend([flag, value])
            vui.append(f"{key}={ids[value]}")
    if vui:
        options.extend(["-bsf:v", codec + "_metadata=" + ":".join(vui)])
    return options


def _retag(path, target, video):
    """Repair conflicting image ICC tags on previously rendered clips without re-encoding."""
    path, target = Path(path).resolve(), Path(target).resolve()
    track = MediaInfo.parse(str(path)).video_tracks[0]
    codec = {"AVC": "h264", "HEVC": "hevc"}[track.format]
    _run(target.parent, "-i", path, "-map", "0", "-c", "copy", *_color_args(video, codec),
         "-tag:v", "hvc1" if codec == "hevc" else "avc1", "-movflags", "+write_colr+faststart", target)


def _encode(video):
    """Use high quality VBR. Never lower the pixel count, frame rate or depth."""
    ten = video["bit_depth"] == 10
    fps = video["fps"]
    w, h = video["width"], video["height"]
    hw = ()
    if w * h >= 3000000 and video.get("range") not in ("pc", "full"):
        hw = _hardware(w, h, fps, ten, ten or video.get("codec") == "hevc")
    options = list(hw)
    if not options:
        options = ["-c:v", "libx265" if ten else "libx264", "-threads", "5",
                   "-preset", "veryfast", "-pix_fmt", _pixel(video), "-crf", "14"]
        if ten:
            options.extend(["-tag:v", "hvc1", "-x265-params", "pools=4:log-level=error"])
    codec = "hevc" if ten or "hevc_videotoolbox" in options else "h264"
    return options + _color_args(video, codec) + ["-r", fps, "-fps_mode", "cfr"]


def _check_clip(path, frames, video):
    tracks = MediaInfo.parse(str(path)).video_tracks
    if not tracks or int(tracks[0].frame_count or 0) != frames:
        raise RuntimeError(f"{path.name} 导出后帧数不符，应为 {frames} 帧")
    actual = probe_video(path, require_audio=False)
    if actual["rotation"] or actual["vfr"] or Fraction(actual["fps"]) != Fraction(video["fps"]):
        raise RuntimeError(f"{path.name} 导出方向或帧率与时间线不符")
    for key in ("width", "height", "bit_depth", "color_primaries", "transfer", "matrix", "range"):
        if video.get(key) and actual[key] != video[key]:
            raise RuntimeError(f"{path.name} 的 {key} 与原片不符，应为 {video[key]}，实际为 {actual[key]}")


def _even(value):
    return max(2, round(value / 2) * 2)


def _image_colors(video):
    # Photos may arrive as full-range JPEG or RGB. Convert before assigning
    # output color tags so a 709 video doesn't get 601 luma/chroma samples.
    matrix = video.get("matrix")
    suffix = ":out_range=" + ("full" if video.get("range") in ("pc", "full") else "limited")
    if matrix in ("bt709", "bt470bg", "smpte170m", "bt2020nc"):
        suffix += ":out_color_matrix=" + ("bt2020" if matrix == "bt2020nc" else matrix)
    return suffix


def _photo(path, target, frames, height, focus, reverse, video):
    """Generate a full-size independent clip at precisely the project rate."""
    w, h, fps = video["width"], video["height"], video["fps"]
    pic_h = min(h, _even(h * height / 1920))
    # Avoid a 4x-pixel zoom source on already large native canvases.
    factor = 2 if w * pic_h <= 2500000 else 1
    span = max(1, frames - 1)
    amount = 0.021 if pic_h == h else 0.049
    phase = f"(1-on/{span})" if reverse else f"(on/{span})"
    colors = _image_colors(video)
    fg = (f"crop=w='min(iw,ih*{w}/{pic_h})':h='min(ih,iw*{pic_h}/{w})':"
          f"x='(iw-ow)*{focus}':y='(ih-oh)/2',scale={w*factor}:{pic_h*factor}:flags=lanczos{colors},"
          f"format=yuv444p,zoompan=z='1.001+{amount}*{phase}':x='(iw-iw/zoom)/2':"
          f"y='(ih-ih/zoom)/2':d={frames}:s={w}x{pic_h}:fps={fps},setsar=1")
    if pic_h == h:
        graph = f"[0:v]{fg}"
    else:
        bw, bh = _even(w / 4), _even(h / 4)
        radius = min(12, max(1, min(bw, bh) // 5))
        graph = (f"[0:v]split[fill][main];[fill]scale={bw}:{bh}:force_original_aspect_ratio=increase{colors},"
                 f"crop={bw}:{bh},boxblur={radius}:2,eq=brightness=-0.14:saturation=0.78,"
                 f"scale={w}:{h},setsar=1,loop=-1:1:0,{_timing(video)}[soft];"
                 f"[main]{fg}[pic];[soft][pic]{_overlay(video)}:x=0:y=(H-h)/2:shortest=1")
    graph += f",format={_pixel(video)},{_color_filter(video)}[v]"
    _run(target.parent, "-threads", 1, "-i", path, "-filter_complex_threads", 2,
         "-filter_complex", graph, "-map", "[v]", "-frames:v", frames,
         "-an", *_encode(video), "-movflags", "+write_colr", target)
    _check_clip(target, frames, video)


def _card(m, target):
    card, style, video = m["card"], m["style"], m["video"]
    fps = video["fps"]
    w, h = video["width"], video["height"]
    start, end = frame(card["start"], fps), frame(card["end"], fps)
    # The paper uses the same centered, isotropic coordinate system as its
    # editable labels. On a wide screen the blurred margins grow, not the art.
    scale = min(w / 1080, h / 1920)
    cw, ch = _even(1080 * scale), _even(1280 * scale)
    x = round((w - cw) / 4) * 2
    y = round((h / 2 - 792 * scale) / 2) * 2
    bw, bh = _even(w / 5), _even(h / 5)
    radius = min(8, max(1, min(bw, bh) // 5))
    seconds = float(start / Fraction(fps))
    inputs = ["-threads", 2, "-ss", f"{seconds:.9f}", "-i", m["master"]]
    graph = (f"[0:v]trim=end_frame={end-start},{_timing(video)},"
             f"scale={bw}:{bh},boxblur={radius}:2,eq=brightness=-0.13:saturation=0.72,"
             f"scale={w}:{h},setsar=1")
    if style["card_art"]:
        inputs.extend(["-i", style["card_art"]])
        graph += (f"[soft];[1:v]scale={cw}:{ch}:flags=lanczos{_image_colors(video)},"
                  f"setsar=1,format=yuva420p[paper];[soft][paper]{_overlay(video)}:x={x}:y={y}:repeatlast=1")
    else:
        bg = style["card_bg"][1:]
        ink = style["card_color"][1:]
        graph += f",drawbox={x}:{y}:{cw}:{ch}:c=0x{bg}:t=fill"
        count = len(m["chapters"])
        for i in range(1, count):
            yline = round(h / 2 + (1200 * i / count - 752) * scale)
            graph += f",drawbox={x+round(64*scale)}:{yline}:{round(952*scale)}:{max(1,round(2*scale))}:c=0x{ink}@0.32:t=fill"
    _run(target.parent, *inputs, "-filter_complex_threads", 2, "-filter_complex",
         graph + f",format={_pixel(video)},{_color_filter(video)}[v]", "-map", "[v]", "-frames:v", end - start,
         "-an", *_encode(video), "-movflags", "+write_colr", target)
    _check_clip(target, end - start, video)


def _visual_tracks(m, out):
    video = m["video"]
    fps = video["fps"]

    def make(i_photo):
        i, photo = i_photo
        start, end = frame(photo["start"], fps), frame(photo["end"], fps)
        path = out / "clips" / (photo["id"] + ".mp4")
        _photo(photo["path"], path, end - start, photo["height"], photo["focus"], i % 3 == 1, video)
        return start, end, path

    (out / "clips").mkdir(exist_ok=True)
    _encode(video)  # Complete any capability probe before starting the pool.
    with ThreadPoolExecutor(max_workers=2) as pool:
        clips = list(pool.map(make, enumerate(m["photos"])))
    if m["card"]:
        path = out / "clips" / "card.mp4"
        _card(m, path)
        clips.append((frame(m["card"]["start"], fps), frame(m["card"]["end"], fps), path))
    return sorted(clips)


def _video_graph(m, clips):
    style, video = m["style"], m["video"]
    fps, w, h = video["fps"], video["width"], video["height"]
    inputs = ["-threads", 4, "-i", m["master"]]
    graph = [f"[0:v:0]{_timing(video)},format={_pixel(video)}[base]"]
    if m["push"] and style["zoom"] > 1:
        gate = "+".join(f"between(n,{frame(a,fps)},{frame(b,fps)-1})" for a,b in m["push"])
        zw, zh = _even(w * style["zoom"]), _even(h * style["zoom"])
        graph.extend(["[base]split[wide][detail]",
                      f"[detail]scale={zw}:{zh},crop={w}:{h},setsar=1[zoom]",
                      f"[wide][zoom]{_overlay(video)}:enable='{gate}'[v0]"])
    else:
        graph.append("[base]null[v0]")
    head = "[v0]"
    if clips:
        # Only one B-roll decoder is open, regardless of the number of shots.
        # Restore the exact gap lengths from integer frame indices instead of
        # accumulating the rounded durations of the individual MP4 containers.
        listing = clips[0][2].parent / "shots.ffconcat"
        rows, gates, gaps = [], [], []
        last = count = 0
        for a, b, path in clips:
            if a < last or b <= a or path.parent != listing.parent:
                raise ValueError("配图镜头重叠、短于一帧或不在同一目录")
            rows.append(f"file '{path.name}'")
            gates.append(f"between(n,{a},{b-1})")
            if a > last:
                gaps.append(f"{a-last}*gte(N,{count})")
            count += b - a
            last = b
        listing.write_text("ffconcat version 1.0\n" + "\n".join(rows) + "\n", encoding="utf-8")
        inputs.extend(["-threads", 2, "-f", "concat", "-safe", 1, "-i", listing])
        stamp = _timing(video, "+".join(["N", *gaps]))
        graph.extend([f"[1:v:0]{stamp}[shots]",
                      f"[v0][shots]{_overlay(video)}:enable='{'+'.join(gates)}'[cut]"])
        head = "[cut]"
    if m["cover"]:
        head += f"drawbox=c=black@0.5:t=fill:enable='lt(n,{frame(style['cover_ms'],fps)})',"
    graph.append(head + f"ass=interview.ass,{_color_filter(video)}[final]")
    return inputs, graph


def _audio_graph(m, first, inputs, graph):
    if not m["music"] and not m["effects"]:
        return ["-map", "0:a:0", "-c:a", "aac", "-b:a", "256k"]
    duration = m["duration"] / 1000
    graph.append(f"[0:a:0]aresample=48000,asetpts=PTS-STARTPTS,apad,atrim=duration={duration}[voice]")
    tracks = ["[voice]"]
    if m["music"]:
        source = m["music"]
        inputs.extend(["-i", source])
        info = MediaInfo.parse(source).audio_tracks[0]
        length = min(duration, float(info.duration or m["duration"]) / 1000)
        fade_in, fade_out = min(0.35, length / 2), min(2, length / 2)
        graph.append(f"[{first}:a:0]aresample=48000,asetpts=PTS-STARTPTS,atrim=duration={length},"
                     f"volume={m['style']['music_volume']},afade=t=in:d={fade_in:.6f},"
                     f"afade=t=out:st={length-fade_out:.6f}:d={fade_out:.6f}[bed]")
        tracks.append("[bed]")
        first += 1
    # Decode each effect file once. Start offsets already account for its transient.
    groups = {}
    for i, fx in enumerate(m["effects"]):
        groups.setdefault(fx["path"], []).append((i, fx))
    for index, (source, uses) in enumerate(groups.items(), first):
        inputs.extend(["-i", source])
        branches = "".join(f"[fx{i}]" for i, _ in uses)
        graph.append(f"[{index}:a:0]aresample=48000,asetpts=PTS-STARTPTS,asplit={len(uses)}{branches}")
        for i, fx in uses:
            graph.append(f"[fx{i}]volume={fx['volume']},adelay={fx['start']}:all=1[s{i}]")
            tracks.append(f"[s{i}]")
    graph.append("".join(tracks) + f"amix=inputs={len(tracks)}:duration=first:normalize=0,"
                 f"alimiter=limit=0.93:level=false:latency=1,atrim=duration={duration}[audio]")
    return ["-map", "[audio]", "-c:a", "aac", "-b:a", "256k"]


def render(m: dict, out: Path):
    """Write the review movie, cover, captions and clean clips into a new directory."""
    out = out.resolve()
    write_tracks(m, out)
    clips = _visual_tracks(m, out)
    inputs, graph = _video_graph(m, clips)
    audio = _audio_graph(m, 1 + int(bool(clips)), inputs, graph)
    # Use a script file so a long graph does not hit Windows' command-line limit.
    with TemporaryDirectory(dir=out) as scratch:
        script = Path(scratch) / "filters.txt"
        script.write_text(";\n".join(graph), encoding="utf-8")
        _run(out, *inputs, "-filter_complex_threads", 4, "-filter_complex_script", script,
             "-map", "[final]", *audio, *_encode(m["video"]), "-movflags", "+faststart+write_colr", "mix.mp4")
    _run(out, "-i", "mix.mp4" if m["cover"] else m["master"], "-frames:v", 1,
         "-q:v", 2, "-update", 1, "cover.jpg")
