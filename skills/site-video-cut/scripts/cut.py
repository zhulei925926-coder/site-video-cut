"""Plan silence cuts, then render one approved timeline to MP4 and Jianying."""
import argparse
import json
import re
import shutil
import subprocess
import tempfile
import uuid
from fractions import Fraction
from pathlib import Path, PureWindowsPath

import imageio_ffmpeg
import pyJianYingDraft as jy
from pymediainfo import MediaInfo
from studio_plan import probe_video

FF = imageio_ffmpeg.get_ffmpeg_exe()


def run(*args, verbose=False):
    p = subprocess.run([FF, "-nostdin", "-hide_banner", "-loglevel",
                        "info" if verbose else "error", *map(str, args)],
                       stderr=subprocess.PIPE, encoding="utf-8", errors="replace")
    if p.returncode:
        raise RuntimeError(p.stderr[-1500:])
    return p.stderr


def save(path, obj):
    path.write_text(json.dumps(obj, ensure_ascii=False, indent=2), encoding="utf-8")


def load(path):
    return json.loads(path.read_text(encoding="utf-8"))


def info(path):
    media = MediaInfo.parse(str(path))
    if not media.video_tracks:
        raise ValueError(f"找不到视频流 {path}")
    v = media.video_tracks[0]
    w, h = int(v.width), int(v.height)
    if round(float(v.rotation or 0) / 90) % 2:
        w, h = h, w
    return int(v.duration or media.general_tracks[0].duration), w, h, bool(media.audio_tracks)


def scan(path, out, db, gap, pad):
    if out.exists():
        raise FileExistsError(out)
    length, w, h, audio = info(path)
    if not audio:
        raise ValueError("口播文件没有音轨，请选带声音的视频")
    if gap <= 0 or pad < 0 or pad * 2 >= gap:
        raise ValueError("最短静音长度应大于两倍留白")
    log = run("-i", path, "-vn", "-af", f"silencedetect=noise={db}dB:d={gap}",
              "-f", "null", "-", verbose=True)
    spans, cursor, start = [], 0, None
    for kind, val in re.findall(r"silence_(start|end): ([-.0-9e+]+)", log):
        ms = round(float(val) * 1000)
        if kind == "start":
            start = max(0, ms)
        elif start is not None:
            if start > cursor + 40:
                spans.append([cursor, min(length, start + round(pad*1000))])
            cursor = max(cursor, ms - round(pad*1000)) if ms < length-40 else length
            start = None
    if length > cursor + 40:
        spans.append([cursor, length])
    if not spans:
        raise ValueError("整条被判为静音，请检查声音或调低 --db")
    spec = probe_video(path)
    plan = dict(source=str(path.resolve()), size=[w,h], source_spec=spec,
                keep=spans, captions=[], inserts=[])
    out.parent.mkdir(parents=True, exist_ok=True)
    save(out, plan)
    print(f"原片 {length/1000:.3f}s，建议保留 {sum(b-a for a,b in spans)/1000:.3f}s，{len(spans)} 段。")


def srt_time(ms):
    return f"{ms//3600000:02}:{ms//60000%60:02}:{ms//1000%60:02},{ms%1000:03}"


def ranges(items, limit):
    last = 0
    for a,b,*rest in items:
        if not (type(a) is type(b) is int and last <= a < b <= limit):
            raise ValueError(f"区间必须按毫秒排序、不重叠且在素材内 {a}, {b} (0..{limit})")
        last = b
        yield a,b,rest


def render(plan_file, out, windows):
    plan = load(plan_file)
    def resolve(name):
        return (plan_file.parent / name).resolve(strict=True)
    src = resolve(plan["source"])
    spec = probe_video(src)
    length, w, h = spec["duration_ms"], spec["width"], spec["height"]
    rate = Fraction(spec["fps"])
    previous = plan.get("source_spec", spec)
    if any(previous.get(k) != spec[k] for k in ("width","height","fps","file_size","bit_depth")):
        raise ValueError("主片与原先记录的文件规格不同，请核对原片")
    if plan.get("size") != [w,h]:
        print(f"旧计划尺寸与主片不一致，已采用原片显示尺寸 {w}×{h}")
    plan.update(size=[w,h],source_spec=spec)
    clips, total = [], 0
    for a,b,rest in ranges(plan["keep"], length):
        if rest or b-a < 40:
            raise ValueError("保留片段须至少 40ms 且只含起止时间")
        clips.append((a,b,total))
        total += b-a
    if not clips:
        raise ValueError("没有保留的口播")
    # Captions refer to original footage, inserts to the final timeline.
    subs = []
    for a,b,rest in ranges(plan.get("captions",[]), length):
        text, = rest
        if not isinstance(text,str) or not text.strip():
            raise ValueError("字幕不能为空")
        for x,y,t in clips:
            if x <= a and b <= y:
                subs.append((t+a-x,t+b-x,text.strip()))
                break
        else:
            raise ValueError(f"字幕 {a}..{b} 未完整落在保留区间内，请按剪点拆分或删除")
    layers = []
    for a,b,rest in ranges(plan.get("inserts",[]), total):
        name, offset = rest
        video = resolve(name)
        probe_video(video, require_audio=False)
        if type(offset) is not int or offset < 0 or offset+b-a > info(video)[0]:
            raise ValueError(f"补充镜头长度不足 {video}")
        layers.append((a,b,video,offset))
    if windows and not PureWindowsPath(windows).is_absolute():
        raise ValueError("--win-root 需为 Windows 上交接包所在的完整目录")
    out.mkdir(parents=True, exist_ok=False)
    pack = out / "handoff"
    media = pack / "media"
    media.mkdir(parents=True)
    name = "SiteCut_" + uuid.uuid4().hex[:8]
    script = jy.DraftFolder(str(pack)).create_draft(name,w,h,
                      fps=rate.numerator if rate.denominator == 1 else float(rate))
    tracks = [jy.TrackSpec(jy.TrackType.video, "口播")]
    if layers:
        tracks.append(jy.TrackSpec(jy.TrackType.video, "实拍"))
    if subs:
        tracks.append(jy.TrackSpec(jy.TrackType.text, "字幕"))
    topics = list(ranges(plan.get("topics", []), total))
    if topics:
        tracks.append(jy.TrackSpec(jy.TrackType.text, "章节"))
    script.append_tracks(tracks)
    assets = {}
    paths = {}
    for p in dict.fromkeys([src] + [r[2] for r in layers]):
        dest = media / f"clip_{len(assets)+1:03}{p.suffix.lower()}"
        shutil.copyfile(p,dest)
        assets[p] = jy.VideoMaterial(str(dest))
        _, assets[p].width, assets[p].height, _ = info(p)
        paths[str(dest)] = dest.name

    def timer(a,b):
        return jy.Timerange(a*1000,(b-a)*1000)
    for a,b,t in clips:
        script.add_segment(jy.VideoSegment(assets[src],timer(t,t+b-a),
                           source_timerange=timer(a,b)), "口播")
    for a,b,p,offset in layers:
        script.add_segment(jy.VideoSegment(assets[p],timer(a,b),volume=0,
                           source_timerange=timer(offset,offset+b-a)), "实拍")
    for a,b,text in subs:
        script.add_segment(jy.TextSegment(text,timer(a,b),
            style=jy.TextStyle(size=6,align=1,auto_wrapping=True),
            clip_settings=jy.ClipSettings(transform_y=-0.50)), "字幕")
    for a,b,(label,) in topics:
        script.add_segment(jy.TextSegment(label,timer(a,b),
            style=jy.TextStyle(size=4.5,align=1,bold=True,color=(1.0,0.88,0.60)),
            clip_settings=jy.ClipSettings(transform_y=-0.34)), "章节")
    script.save()
    draft = pack/name/"draft_content.json"
    doc = load(draft)
    for entry in doc["materials"]["videos"]:
        filename = paths[entry["path"]]
        if windows:
            entry["path"] = (PureWindowsPath(windows)/"media"/filename).as_posix()
        entry["material_name"] = filename
    save(draft,doc)
    meta = pack/name/"draft_meta_info.json"
    metadata = load(meta)
    metadata.update(draft_id=doc["id"],draft_name=name,tm_duration=total*1000)
    save(meta,metadata)
    if subs:
        srt = out/"captions.srt"
        srt.write_text("".join(f"{i}\n{srt_time(a)} --> {srt_time(b)}\n{text}\n\n"
                        for i,(a,b,text) in enumerate(subs,1)), encoding="utf-8")
    plan["source"] = str(src)
    for row, (_,_,p,_) in zip(plan.get("inserts",[]),layers):
        row[2] = str(p)
    save(out/"plan.json",plan)
    root_hint = f"将 handoff 内容放到 {windows}。" if windows else "将整个 handoff 文件夹复制到固定目录。"
    (pack/"交接说明.txt").write_text(
        root_hint + f"\n退出剪映，把 {name} 文件夹复制到剪映设置中的草稿目录，保留 media 原位。"
        "\n重新打开剪映。若提示素材缺失，选 media 目录中同名文件重新关联。"
        "\n核对字幕、切点和画外音，再导出成片。请勿覆盖已有同名草稿。\n", encoding="utf-8-sig")
    # Keep both the legacy insert workflow and the studio pipeline on the
    # same source-rate grid. Avoid a second lossy encode before compositing.
    from studio import master
    from studio_qc import legacy_qc
    from studio_render import _color_filter, _encode, _overlay, _pixel
    m = dict(source=str(src), video=spec, duration=total, keep=plan["keep"])
    with tempfile.TemporaryDirectory(dir=out) as tmp:
        tmp = Path(tmp).resolve()
        clean = master(m, tmp)
        vf = (f"scale={w}:{h}:force_original_aspect_ratio=decrease:force_divisible_by=2,"
              f"pad={w}:{h}:(ow-iw)/2:(oh-ih)/2,setsar=1,fps={rate},format={_pixel(spec)}")
        cmd = ["-i",clean]
        filters = []
        for i,(a,b,p,offset) in enumerate(layers,1):
            cmd += ["-ss",offset/1000,"-t",(b-a)/1000,"-i",p]
            base = "[0:v]" if i==1 else f"[v{i-1}]"
            filters += [f"[{i}:v]{vf},tpad=stop_mode=clone:stop_duration=0.1,setpts=PTS-STARTPTS+{a/1000}/TB[b{i}]",
                        f"{base}[b{i}]{_overlay(spec)}:eof_action=pass:enable='gte(t,{a/1000})*lt(t,{b/1000})'[v{i}]"]
        if subs:
            cmd += ["-i",srt]
        if filters:
            filters.append(f"[v{len(layers)}]{_color_filter(spec)}[final]")
            cmd += ["-filter_complex",";".join(filters),"-map","[final]"]
        else:
            cmd += ["-map","0:v:0","-vf",_color_filter(spec)]
        cmd.extend(_encode(spec))
        if subs:
            cmd += ["-map",f"{len(layers)+1}:s:0","-c:s","mov_text","-disposition:s:0","default","-metadata:s:s:0","language=zho"]
        movie = out/"preview.mp4"
        run(*cmd,"-map","0:a:0","-c:a","aac","-b:a","256k","-movflags","+faststart+write_colr",tmp/"mix.mp4")
        (tmp/"mix.mp4").rename(movie)
        legacy_qc(movie,spec,total)
        actual,width,height,sound = info(movie)
        if not sound or (width,height)!=(w,h) or abs(actual-total)>100:
            raise RuntimeError(f"请复核 MP4 音轨、尺寸和时长，实测 {actual}ms，目标 {total}ms")
    print(f"MP4 {actual}ms，口播 {len(clips)} 段，实拍 {len(layers)} 段，字幕 {len(subs)} 条。草稿 {name}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    subs = parser.add_subparsers(dest="action",required=True)
    scan_cmd = subs.add_parser("scan")
    scan_cmd.add_argument("source",type=Path)
    scan_cmd.add_argument("plan",type=Path)
    scan_cmd.add_argument("--db",type=float,default=-38)
    scan_cmd.add_argument("--gap",type=float,default=.85)
    scan_cmd.add_argument("--pad",type=float,default=.18)
    build = subs.add_parser("render")
    build.add_argument("plan",type=Path)
    build.add_argument("output",type=Path)
    build.add_argument("--win-root")
    args = parser.parse_args()
    if args.action == "scan":
        scan(args.source,args.plan,args.db,args.gap,args.pad)
    else:
        render(args.plan.resolve(),args.output.resolve(),args.win_root)
