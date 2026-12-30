"""Read a SiteCut handoff independently of the writer. Never open or edit a user's live draft."""
from collections import defaultdict
from fractions import Fraction
import json
from math import isclose, isfinite
from pathlib import Path, PureWindowsPath
from zipfile import BadZipFile, ZipFile
from zlib import crc32

from import_jianying import check_paths, read_package, timeline
from studio_ass import _size, _srt_time, layout
from studio_config import local_file, require


def _same_media(archive, entry, source, fresh):
    """bundle() has already read and CRC-checked each ZIP member once.

    On a later audit read the actual bytes again, including ZIP CRC checks.
    Matching the original also catches a same-length replacement with a valid CRC.
    """
    if entry.file_size != source.stat().st_size:
        return False
    with source.open("rb") as original:
        chunks = iter(lambda: original.read(2 * 1024 * 1024), b"")
        if fresh:
            crc = 0
            for chunk in chunks:
                crc = crc32(chunk, crc)
            return crc == entry.CRC
        with archive.open(entry) as packed:
            return all(packed.read(len(chunk)) == chunk for chunk in chunks) and not packed.read(1)


def _expected(m, out):
    """Reconstruct the required targets in microseconds from the editorial plan.

    Multiple effect lanes are interchangeable, including simultaneous cues.
    Media and captions are compared by content, never by random draft IDs.
    """
    tracks, files, audio = defaultdict(list), {}, {}
    style = m["style"]

    def add(track, kind, start, end, value, **extra):
        tracks[track].append(dict(kind=kind, start=start * 1000, length=(end-start)*1000,
                                  value=value, **extra))

    source = Path(m["source"])
    speech = "speech" + source.suffix.lower()
    files[speech] = source
    cursor = 0
    for a, b in m["keep"]:
        zoom = style["zoom"] if any(x <= cursor < y for x, y in m["push"]) else 1
        add("口播", "video", cursor, cursor+b-a, speech, source=a*1000, zoom=zoom, volume=1)
        cursor += b - a
    if m["cover"] and style["cover_ms"]:
        files["cover.jpg"] = local_file(out, "cover.jpg")
        add("封面", "video", 0, style["cover_ms"], "cover.jpg", volume=0)
    for i, photo in enumerate(m["photos"], 1):
        name = f"image_{i:03d}.mp4"
        files[name] = local_file(out, f'clips/{photo["id"]}.mp4')
        a, b = photo["start"], photo["end"]
        add("设计配图", "video", a, b, name, volume=0)
        label = photo.get("photo_label", style["photo_label"])
        for track, label in [("图片标识", label), ("配图说明", photo["tag"])]:
            if label:
                add(track, "text", a, b, label)
    card = m["card"]
    if card:
        files["card.mp4"] = local_file(out, "clips/card.mp4")
        add("清单底版", "video", card["start"], card["end"], "card.mp4", volume=0)
    for a, b in m["windows"]:
        for track, value in [("姓名", m["name"]), ("简介", m["byline"])]:
            if value:
                add(track, "text", a, b, value)
    for i, ch in enumerate(m["chapters"], 1):
        add("分条标题", "text", ch["start"], ch["end"], ch["title"])
        if card:
            add(f"总览第{i}条", "text", card["start"], card["end"], ch["title"])
    for cue in m["cues"]:
        line = cue["text"].replace("*", "")
        size = _size(line, style["caption_size"], 930) / 11.5
        scale = style.get("draft_text_scale", 1)
        if scale != 1:
            size = min(size * scale, 884 / (6.4 * len(line)))
        add("字幕", "text", cue["start"], cue["end"], line,
            y=1-cue["y"]/960, size=size*layout(m["video"])[1])

    def sound(track, filename, path, start, volume):
        if path not in audio:
            from pymediainfo import MediaInfo
            info = MediaInfo.parse(str(path))
            duration = info.audio_tracks[0].duration or info.general_tracks[0].duration
            audio[path] = filename, round(float(duration) * 1000)
            files[filename] = path
        key, duration = audio[path]
        tracks[track].append(dict(kind="audio", start=start*1000, value=key, volume=volume,
                                  length=min(duration, (m["duration"]-start)*1000)))

    if m["music"]:
        path = Path(m["music"])
        sound("配乐", "music"+path.suffix.lower(), path, 0, style["music_volume"])
    for i, fx in enumerate(m["effects"], 1):
        sound("音效", f"fx_{i:03d}.wav", Path(fx["path"]), fx["start"], fx["volume"])
    return tracks, files


def _read_tracks(doc):
    mats = {it["id"]: it for group in ("videos", "texts", "audios")
            for it in doc["materials"][group]}
    rows = defaultdict(list)
    seen_text = False
    for i, tr in enumerate(doc["tracks"]):
        name, kind = tr["name"], tr["type"]
        require(not tr.get("attribute"), f"草稿的{name}轨状态异常，请检查隐藏或静音开关")
        require(not (kind == "video" and seen_text), "草稿中的视频图层可能遮挡文字，请调整层级")
        seen_text |= kind == "text"
        if name.startswith("音效") and name[2:].isdigit():
            name = "音效"
        for seg in tr["segments"]:
            require(seg["render_index"] == i and seg["visible"] and not seg["reverse"],
                    f"草稿的{name}轨存在隐藏、倒放或层级错位，请检查片段")
            mat = mats[seg["material_id"]]
            value = (json.loads(mat["content"])["text"] if kind == "text"
                     else PureWindowsPath(mat["path"]).name)
            rows[name].append((kind, value, mat, seg))
    return rows


def _differences(plan, actual):
    kind, value, mat, seg = actual
    if kind != plan["kind"]:
        return ["轨道类型"]
    errors = []
    if value != plan["value"]:
        errors.append("文字内容" if kind == "text" else "素材")
    span = seg["target_timerange"]
    if span["start"] != plan["start"] or span["duration"] != plan["length"]:
        errors.append("入点或时长")
    if kind != "audio" and seg["clip"]["alpha"] != 1:
        errors.append("不透明度")
    if kind == "text":
        if "size" in plan:
            pos = seg["clip"]["transform"]
            styles = json.loads(mat["content"])["styles"]
            if pos["x"] != 0 or not isclose(pos["y"], plan["y"], abs_tol=1e-8):
                errors.append("字幕位置")
            if not styles or any(not isclose(x["size"], plan["size"]) for x in styles):
                errors.append("字幕字号")
        return errors
    if seg["volume"] != plan["volume"]:
        errors.append("音量")
    if "zoom" in plan and seg["clip"]["scale"] != dict(x=plan["zoom"], y=plan["zoom"]):
        errors.append("画面缩放")
    source = seg["source_timerange"]
    length = plan["length"]
    if kind == "video" and "source" not in plan:
        # A rounded video overlay can be just under its target presentation time.
        length = min(length, mat["duration"])
    if (source["start"] != plan.get("source", 0) or source["duration"] != length
            or not isclose(seg["speed"], length / plan["length"])):
        errors.append("源片剪点或速度")
    return errors


def inspect_draft(m, out, draft, *, fresh=False):
    """Audit an already compiled plan and handoff. Use fresh only immediately after bundle()."""
    metrics, issues = {}, []

    def block(item, detail, at=None):
        issues.append(dict(level="block", item=item, detail=detail, at_ms=at))

    try:
        out = Path(out)
        package = local_file(out, draft["zip"], (".zip",))
        expected, files = _expected(m, out)
        with ZipFile(package) as archive:
            folder, doc, meta, entries = read_package(archive)
            require(folder == draft["draft_name"] == doc["name"], "草稿与本次记录的项目名称不符")
            counts, repaired = timeline(doc, repair=True)  # In memory only, as in the importer.
            video, canvas = m["video"], doc["canvas_config"]
            require(type(doc["fps"]) in (int, float) and isfinite(doc["fps"])
                    and type(canvas["width"]) is type(canvas["height"]) is int,
                    "草稿帧率或画布字段无效，请按原片规格重新建稿")
            metrics.update(width=canvas["width"], height=canvas["height"], fps=doc["fps"],
                           duration_ms=doc["duration"]/1000, media_count=len(entries),
                           tracks=counts, segments=sum(counts.values()), text_speed_defaults=repaired)
            if (canvas["width"], canvas["height"]) != (video["width"], video["height"]):
                block("剪映画布", f'草稿为 {canvas["width"]}×{canvas["height"]}，请恢复原片 {video["width"]}×{video["height"]}。')
            if doc["fps"] != float(Fraction(video["fps"])):
                block("剪映帧率", f'草稿为 {doc["fps"]} fps，请按原片 {video["fps"]} fps 重新建稿。')
            if doc["duration"] != m["duration"]*1000:
                block("剪映时长", "草稿总时长与精剪计划不一致，请核对首尾和口播剪点。")
            require(counts == draft["tracks"] and len(entries) == draft["media_count"],
                    "交接包中的轨道或媒体数量与本次记录不符，请核对版本")
            require(set(entries) == set(files), "交接包缺少素材或夹带未使用素材，请重新打包")
            paths, roots = set(), set()
            mats = doc["materials"]
            for item in mats["videos"] + mats["audios"]:
                path = PureWindowsPath(item["path"])
                entry = entries.get(path.name.casefold())
                require(path.is_absolute() and ".." not in path.parts and entry
                        and entry.filename == f"media/{folder}/{path.name}"
                        and path.as_posix().endswith("/" + entry.filename), "草稿素材引用与包内路径不匹配")
                paths.add(item["path"])
                roots.add(path.parent)
            require(len(roots) == 1 and len(paths) == len(entries) == len(mats["videos"]) + len(mats["audios"]),
                    "请修复剪映草稿中的重复、跨项目或缺失引用")
            check_paths(doc, paths)
            check_paths(meta, set())
            if any((v["width"], v["height"]) != (video["width"], video["height"]) for v in mats["videos"]):
                block("剪映素材尺寸", "草稿画面素材与原片显示尺寸不一致，请检查旋转方向和配图合成尺寸。")
            archive.read("交接说明.txt")
            require(not {"配图来源.md", "同步核对.md"}.intersection(archive.namelist()),
                    "本版交接包出现旧版额外文件，请复核是否夹带其他项目资料")
            if m["cues"]:
                srt = "".join(f'{i}\n{_srt_time(c["start"])} --> {_srt_time(c["end"])}\n'
                              f'{c["text"].replace("*", "")}\n\n' for i, c in enumerate(m["cues"], 1))
                if archive.read("captions.srt").decode("utf-8-sig").replace("\r\n","\n") != srt:
                    block("交接字幕", "包内 SRT 的文字或时间与本次剪辑计划不一致，请更新字幕备份。")
            elif "captions.srt" in archive.namelist():
                block("交接字幕", "无字幕项目含有额外的 SRT 文件，请检查是否混入旧稿。")
            actual = _read_tracks(doc)
            # A handoff can contain simultaneous effects on different lanes.
            expected["音效"].sort(key=lambda e: (e["start"], e["value"], e["volume"]))
            actual["音效"].sort(key=lambda x: (x[3]["target_timerange"]["start"], x[1], x[3]["volume"]))
            for key in sorted(set(actual) | set(expected)):
                if len(actual[key]) != len(expected[key]):
                    block("剪映"+key, f"计划 {len(expected[key])} 段，实际 {len(actual[key])} 段，请核对漏段或多余片段。")
                    continue
                for i, (ref, row) in enumerate(zip(expected[key], actual[key]), 1):
                    errors = _differences(ref, row)
                    if key == "图片标识" and errors == ["文字内容"] and row[1].strip():
                        # An earlier handoff may contain a deliberate, per-shot label.
                        issues.append(dict(level="review", item="剪映图片标识", at_ms=ref["start"]//1000,
                            detail=f'第 {i} 段计划为「{ref["value"]}」，草稿为「{row[1][:24]}」。'
                                   '请对照成片与图源，确认是否为单镜调整。'))
                        continue
                    if errors:
                        block("剪映"+key, f'第 {i} 段的{"、".join(errors)}与计划不符，请按项目时间线恢复。', ref["start"]//1000)
            metrics["media_check"] = "打包完整性和源文件 CRC 对照" if fresh else "包内素材与源文件逐字节比对"
            checked = 0
            for key, path in files.items():
                if not _same_media(archive, entries[key], path, fresh):
                    block("剪映素材", f"{key} 与本次使用的文件内容不同，请恢复对应素材后重新打包。")
                else:
                    checked += 1
            metrics["matched_files"] = checked
    except (BadZipFile, ValueError, OSError, KeyError, TypeError, IndexError,
            AttributeError, RuntimeError, OverflowError, ZeroDivisionError) as exc:
        block("剪映交接包", f"草稿核对未完成。{exc}。请检查交接包、素材与项目版本。")
    return {"metrics": metrics, "issues": issues}
