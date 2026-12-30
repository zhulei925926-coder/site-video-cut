"""Build an editable Jianying package from a validated studio manifest.

Only files registered as timeline materials enter the archive. Never collect
the entire render directory, a client directory, or an earlier handoff.
"""
from copy import deepcopy
from fractions import Fraction
import json
from math import ceil
from pathlib import Path, PureWindowsPath
import re
from tempfile import TemporaryDirectory
import uuid
from zipfile import ZipFile, ZIP_STORED

import pyJianYingDraft as jy

if __package__:
    from .studio_ass import _bio_gap, _size, _srt_time, layout
    from .studio_plan import probe_video
else:
    from studio_ass import _bio_gap, _size, _srt_time, layout
    from studio_plan import probe_video


def _span(a, b):
    return jy.Timerange(a * 1000, (b - a) * 1000)


def _rgb(value):
    return tuple(int(value[i:i + 2], 16) / 255 for i in (1, 3, 5))


def _windows_root(location):
    root = PureWindowsPath(location)
    if (not root.is_absolute() or root.drive.startswith(("\\\\?", "\\\\."))
            or re.search(r"[\x00-\x1f]", str(root))):
        raise ValueError("请指定 Windows 完整解压目录，例如 D:\\剪映交接\\项目")
    if re.search(r"/(Users|Volumes|private|tmp|home|var)/", root.as_posix()+"/",re.I):
        raise ValueError("草稿交接请使用不包含个人目录的短路径，如 C:/SiteCut/项目代号")
    for part in root.parts[1:]:
        if (part.endswith((".", " ")) or re.search(r'[<>:"|?*\x00-\x1f]', part)
                or PureWindowsPath(part).is_reserved()):
            raise ValueError(f"Windows 解压目录中有无效名称 {part!r}")
    return root


def _rendered(out, relative):
    """Generated assets must be regular files inside the current output."""
    path = out / relative
    if path.is_symlink() or not path.is_file() or not path.resolve().is_relative_to(out):
        raise ValueError(f"渲染文件缺失或超出当前项目 {relative}")
    return path


class _Timeline:
    def __init__(self, script, root, name, video):
        self.script = script
        self.canvas = video["width"], video["height"]
        self.rate = Fraction(video["fps"])
        self.bit_depth = video["bit_depth"]
        self.virtual_width, self.layout_scale = layout(video)
        self.root = root
        self.prefix = f"media/{name}/"
        self.files = {}
        self.audio = {}
        self.emphasis = {}
        self.text_scale = 1

    def material(self, path, key, *, audio=False):
        path = Path(path)
        if audio and path in self.audio:
            return self.audio[path]
        if not path.is_file() or not re.fullmatch(r"\.[A-Za-z0-9]{1,8}", path.suffix):
            raise ValueError(f"缺少可用的交接素材 {key}")
        filename = key + path.suffix.lower()
        entry = self.prefix + filename
        if entry in self.files:
            raise ValueError(f"重复的媒体文件名 {key}")
        self.files[entry] = path
        cls = jy.AudioMaterial if audio else jy.VideoMaterial
        mat = cls(str(path), material_name=filename)
        # MediaInfo has already probed the source. The JSON must contain only
        # the destination, including on macOS and when the drive is offline.
        mat.path = (self.root / entry).as_posix()
        if audio:
            self.audio[path] = mat
        return mat

    def add(self, kind, track, segment):
        if track not in self.script.tracks:
            self.script.append_track(jy.TrackSpec(getattr(jy.TrackType, kind), track))
        self.script.add_segment(segment, track)

    def overlay(self, path, key, track, a, b):
        mat = self.material(path, key)
        if (mat.width, mat.height) != self.canvas:
            raise ValueError(f"{track} 的尺寸与原片不符，请按原片规格重新生成")
        if mat.material_type == "video":
            info = probe_video(path, require_audio=False)
            if (info["rotation"] or Fraction(info["fps"]) != self.rate
                    or info["bit_depth"] != self.bit_depth):
                raise ValueError(f"{track} 的朝向、帧率或位深与时间线不符，请按原片规格重新生成")
        # Frame rounding can make a rendered clip slightly shorter than its
        # millisecond interval. Allow one frame plus MediaInfo's ms rounding.
        target = _span(a, b)
        if mat.duration + ceil(1_000_000 / self.rate) + 1000 < target.duration:
            raise ValueError(f"{track} 的素材时长不足")
        source = jy.Timerange(0, min(target.duration, mat.duration))
        self.add("video", track, jy.VideoSegment(mat, target, source_timerange=source, volume=0))

    def text(self, track, line, a, b, x, y, size, color, *, left=False,
             bold=False, card=False, emphasis=None):
        parts = line.split("*") if emphasis else [line]
        text = "".join(parts)
        units = size / 11.5
        columns = len(text)
        if self.text_scale != 1:
            # Mac editor preview: a 14-glyph line at 6.314 units spans 117
            # of 230 px, i.e. ~6.23 px/unit on a 1080 canvas. Allow a little
            # more for fitting. Left aligned clips still pivot at the center.
            width = 1020 - x if left else min(884, 2 * (min(x, 1080 - x) - 48))
            units = min(units * self.text_scale, width / (6.4 * max(1, columns)))
            # Anchor by estimated drawn width, including half-width digits.
            columns -= sum(c.isascii() and c.isdigit() for c in text) * .45
            size = units * 6.25
        if left:
            x += columns * size / 2
        # Text size and anchor are already in design units. Do not apply the
        # 4K pixel ratio to them a second time. Center the overview on wide
        # canvases, leaving the left-hand ID and chapter labels at the edge.
        w, scale = self.virtual_width, self.layout_scale
        if card:
            x, y = w / 2 + (x - 540) * scale, 960 + (y - 960) * scale
        elif track == "字幕":
            x = w / 2
        else:
            x *= scale
        segment = jy.TextSegment(
            text, _span(a, b),
            style=jy.TextStyle(size=units * scale, align=0 if left else 1,
                               bold=bold, color=_rgb(color)),
            clip_settings=jy.ClipSettings(transform_x=2 * x / w - 1, transform_y=1 - y / 960),
            border=None if card else jy.TextBorder(width=14, alpha=.74),
            shadow=None if card else jy.TextShadow(alpha=.65, distance=3))
        self.add("text", track, segment)
        if len(parts) > 1 and emphasis["emphasis"] != "none":
            self.emphasis[segment.material_id] = parts, emphasis

    def export(self):
        doc = json.loads(self.script.dumps())
        for material in doc["materials"]["texts"]:
            if material["id"] not in self.emphasis:
                continue
            parts, style = self.emphasis[material["id"]]
            body = json.loads(material["content"])
            base, = body["styles"]
            body["styles"] = []
            pos = 0
            for i, word in enumerate(parts):
                if not word:
                    continue
                span = deepcopy(base)
                span["range"] = [pos, pos + len(word)]
                if i % 2:
                    if style["emphasis"] == "color":
                        span["fill"]["content"]["solid"]["color"] = _rgb(style["accent"])
                    else:
                        span["bold"] = True
                body["styles"].append(span)
                pos += len(word)
            material["content"] = json.dumps(body, ensure_ascii=False)
        return doc


def _video(tl, m, out):
    speech = tl.material(m["source"], "speech")
    # pyJianYingDraft reports coded dimensions, ignoring the display matrix.
    # Store the displayed size. The MOV itself retains the original rotation,
    # so do not apply another quarter-turn to each timeline segment.
    if m["video"]["rotation"] % 180:
        speech.width, speech.height = speech.height, speech.width
    if (speech.width, speech.height) != tl.canvas:
        raise ValueError("交接口播与原片画布尺寸不一致")
    cursor = 0
    for a, b in m["keep"]:
        end = cursor + b - a
        zoom = m["style"]["zoom"] if any(x <= cursor < y for x, y in m["push"]) else 1.
        tl.add("video", "口播", jy.VideoSegment(
            speech, _span(cursor, end), source_timerange=_span(a, b),
            clip_settings=jy.ClipSettings(scale_x=zoom, scale_y=zoom)))
        cursor = end
    if cursor != m["duration"]:
        raise ValueError("口播保留区间与精剪片时长不一致")
    if m["cover"] and m["style"]["cover_ms"]:
        tl.overlay(_rendered(out, "cover.jpg"), "cover", "封面", 0, m["style"]["cover_ms"])
    for index, photo in enumerate(m["photos"], 1):
        path = _rendered(out, f'clips/{photo["id"]}.mp4')
        tl.overlay(path, f"image_{index:03d}", "设计配图", photo["start"], photo["end"])
    if m["card"]:
        tl.overlay(_rendered(out, "clips/card.mp4"), "card", "清单底版",
                   m["card"]["start"], m["card"]["end"])


def _titles(tl, m):
    s = m["style"]
    tl.text_scale = s.get("draft_text_scale", 1)
    accent, color = s["accent"], s["text_color"]
    x, y = s["name_x"], s["name_y"]
    for a, b in m["windows"]:
        if m["name"]:
            size = _size(m["name"], s["name_size"], 1020 - x, 4)
            tl.text("姓名", m["name"], a, b, x, y, size, accent, left=True, bold=True)
        if m["byline"]:
            size = _size(m["byline"], s["bio_size"], 1020 - x, 2)
            tl.text("简介", m["byline"], a, b, x, y + (_bio_gap(s) if m["name"] else 0),
                    size, color, left=True, bold=True)
    for photo in m["photos"]:
        a, b = photo["start"], photo["end"]
        label, tag = photo.get("photo_label",s["photo_label"]), photo["tag"]
        if label:
            width = min(960, max(173, len(label) * 34 + 36))
            tl.text("图片标识", label, a, b, 54 + width // 2, 185,
                    _size(label, 30, width - 24, 4), color)
        if tag:
            overlap = any(ch["start"] < b and a < ch["end"] for ch in m["chapters"])
            tl.text("配图说明", tag, a, b, 54, s["label_y"] + (86 if overlap else 0),
                    _size(tag, 53, 960, 2), accent, left=True, bold=True)
    n = len(m["chapters"])
    for j, chapter in enumerate(m["chapters"]):
        title = chapter["title"]
        tl.text("分条标题", title, chapter["start"], chapter["end"], 54, s["label_y"],
                _size(title, s["chapter_size"], 960, 2), accent, left=True, bold=True)
        if m["card"]:
            art = bool(s["card_art"])
            y = round(208 + (j + .5) * 1200 / n)
            size = _size(title, min(64, 900 // n), 676 if art else 960)
            tl.text(f"总览第{j + 1}条", title, m["card"]["start"], m["card"]["end"],
                    344 if art else 540, y, size, s["card_color"], left=art,
                    bold=True, card=True)
    for cue in m["cues"]:
        size = _size(cue["text"].replace("*", ""), s["caption_size"], 930)
        tl.text("字幕", cue["text"], cue["start"], cue["end"], 540, cue["y"],
                size, color, emphasis=s)


def _audio(tl, m):
    limit = m["duration"] * 1000
    if m["music"]:
        music = tl.material(m["music"], "music", audio=True)
        duration = min(limit, music.duration)
        bed = jy.AudioSegment(music, jy.Timerange(0, duration), volume=m["style"]["music_volume"])
        bed.add_fade(min(350000, duration // 2), min(2000000, duration // 2))
        tl.add("audio", "配乐", bed)
    # Keep tails on overlapping cues by allocating another lane as needed.
    ends = []
    for i, event in enumerate(sorted(m["effects"], key=lambda e: e["start"]), 1):
        sound = tl.material(event["path"], f"fx_{i:03d}", audio=True)
        start = event["start"] * 1000
        duration = min(sound.duration, limit - start)
        slot = next((j for j, end in enumerate(ends) if end <= start), len(ends))
        if slot == len(ends):
            ends.append(0)
        ends[slot] = start + duration
        track = "音效" if slot == 0 else f"音效{slot + 1}"
        tl.add("audio", track, jy.AudioSegment(
            sound, jy.Timerange(start, duration), volume=event["volume"]))


def _check(path, tl, name, m, documents):
    """Read the finished ZIP back before publishing. Check references, not just CRCs."""
    with ZipFile(path) as archive:
        expected = set(documents) | set(tl.files)
        if sorted(archive.namelist()) != sorted(expected) or archive.testzip() is not None:
            raise ValueError("剪映交接包文件清单或完整性校验失败")
        if any(archive.getinfo(key).file_size != p.stat().st_size for key, p in tl.files.items()):
            raise ValueError("剪映交接素材大小不符")
        doc = json.loads(archive.read(f"{name}/draft_content.json"))
        meta = json.loads(archive.read(f"{name}/draft_meta_info.json"))
    limit = 1000 * m["duration"]
    if (doc["id"] != meta["draft_id"] or meta["draft_name"] != name
            or doc["duration"] != limit or meta["tm_duration"] != limit):
        raise ValueError("草稿标识或时长不一致")
    canvas = doc["canvas_config"]
    if (canvas["width"], canvas["height"]) != tl.canvas or doc["fps"] != float(tl.rate):
        raise ValueError("剪映草稿的画布或帧率与原片不一致")
    mats = doc["materials"]
    if any((v["width"], v["height"]) != tl.canvas for v in mats["videos"]):
        raise ValueError("剪映草稿的画面素材与原片尺寸不一致")
    paths = {item["path"] for item in mats["videos"] + mats["audios"]}
    if paths != {(tl.root / entry).as_posix() for entry in tl.files}:
        raise ValueError("草稿引用与包内素材不一致")
    ids = {v["id"] for k in ("videos", "audios", "texts") for v in mats[k]}
    used, counts = set(), {}
    seen_text = False
    for index, track in enumerate(doc["tracks"]):
        if track["type"] == "text":
            seen_text = True
        if track["type"] == "video" and seen_text:
            raise ValueError("视频图层不能遮盖文字")
        counts[track["name"]] = len(track["segments"])
        last = 0
        for segment in track["segments"]:
            interval = segment["target_timerange"]
            start = interval["start"]
            end = start + interval["duration"]
            if not last <= start < end <= limit or segment["render_index"] != index:
                raise ValueError(f'{track["name"]} 的时间或图层顺序异常')
            used.add(segment["material_id"])
            last = end
    if used != ids:
        raise ValueError("草稿含未引用或缺失的素材")
    expected_counts = {"口播": len(m["keep"]), "字幕": len(m["cues"]),
                       "设计配图": len(m["photos"]), "分条标题": len(m["chapters"]),
                       "封面": int(bool(m["cover"] and m["style"]["cover_ms"])),
                       "清单底版": int(bool(m["card"])), "配乐": int(bool(m["music"])),
                       "姓名": len(m["windows"]) if m["name"] else 0,
                       "简介": len(m["windows"]) if m["byline"] else 0}
    if m["card"]:
        expected_counts.update({f"总览第{i+1}条": 1 for i in range(len(m["chapters"]))})
    for key, count in expected_counts.items():
        if counts.get(key, 0) != count:
            raise ValueError(f"{key}片段数量不一致")
    if sum(n for key, n in counts.items() if key.startswith("音效")) != len(m["effects"]):
        raise ValueError("音效条数不一致")
    return counts


def _instructions(tl, name, m):
    lines = [
        "本包仅供负责本项目的剪辑师使用。包含完整口播原片及可能未采用的对话，请勿转发。",
        f"草稿画布为 {tl.canvas[0]}×{tl.canvas[1]}，帧率为 {tl.rate} fps。"
        "打开后请核对画面方向、分辨率和帧率，导出时再次核对。客户端如不支持原规格，请先报告差异，不得静默降级。",
        f"将压缩包内容直接解压到 {tl.root}，确认素材目录为 {tl.root / tl.prefix}。",
        f"退出剪映专业版，将 {name} 文件夹复制到剪映设置中的草稿目录，保留 media 原位。",
        "再打开剪映。如更换了路径，请在对应项目的素材目录内按文件名重新关联。",
        "已包含的轨道有" + "、".join(tl.script.tracks) + "。",
        "请核对剪点、字号、字重、位置与混音。剪映使用本机字体，观看版的装饰线、角标底色"
        "及混音限幅效果可能有差异。请先在本机试播并小段导出。"
    ]
    if m["video"]["vfr"]:
        lines.append("原片为可变帧率，完整素材保留原有时间戳。剪映时间线使用原片标称帧率。")
    if m["cues"]:
        lines.append("字幕可直接修改，captions.srt 仅供备份，无需重复导入。")
    if m["cover"] and m["style"]["cover_ms"]:
        lines.append("封面含文字，作为一张静态图放在独立轨道上，可整体替换。")
    if m["photos"]:
        lines.append("配图已制成独立无声镜头，可逐段替换。发布前请核实图源及使用许可。")
    if m["card"]:
        lines.append("清单底版和总览各行分轨，分条标题可单独编辑。")
    return ("\r\n".join(lines) + "\r\n").encode("utf-8-sig")


def bundle(m: dict, out: Path, win_root: str):
    """Package only referenced assets, without copying the master or the manifest."""
    root = _windows_root(win_root)
    out = Path(out).resolve(strict=True)
    dest = out / "Windows-Jianying.zip"
    if dest.exists() or dest.is_symlink():
        raise FileExistsError(dest)
    video = m["video"]
    source = probe_video(m["source"])
    rate = Fraction(video["fps"])
    if (rate <= 0 or rate != Fraction(source["fps"])
            or any(source[k] != video[k] for k in ("width", "height", "rotation", "vfr",
                   "bit_depth", "codec", "color_primaries", "transfer", "matrix", "range", "file_size"))):
        raise ValueError("当前口播文件与编排时的原片规格不符，请重新核对素材")
    # pyJianYingDraft 0.3.1 starts with the same template ID on every call.
    # Both draft ID and media folder must be unique across clients and reruns.
    uid = uuid.uuid4()
    name = "SiteCut_" + uid.hex[:12]
    with TemporaryDirectory(dir=out) as tmp:
        # Jianying stores a JSON number. Preserve fractional rates (e.g.
        # 30000/1001) instead of converting to the nearest integer preset.
        fps = rate.numerator if rate.denominator == 1 else float(rate)
        script = jy.DraftFolder(tmp).create_draft(name, video["width"], video["height"], fps=fps)
        tl = _Timeline(script, root, name, video)
        _video(tl, m, out)
        _titles(tl, m)
        _audio(tl, m)
        doc = tl.export()
        doc.update(id=str(uid).upper(), name=name)
        meta_path = Path(tmp) / name / "draft_meta_info.json"
        meta = json.loads(meta_path.read_text(encoding="utf-8"))
        meta.update(draft_id=doc["id"], draft_name=name, tm_duration=m["duration"] * 1000)
        documents = {
            f"{name}/draft_content.json": json.dumps(doc, ensure_ascii=False).encode(),
            f"{name}/draft_meta_info.json": json.dumps(meta, ensure_ascii=False).encode(),
            "交接说明.txt": _instructions(tl, name, m)
        }
        if m["cues"]:
            srt = _rendered(out, "captions.srt").read_text(encoding="utf-8-sig")
            expected = "".join(
                f'{i}\n{_srt_time(c["start"])} --> {_srt_time(c["end"])}\n'
                f'{c["text"].replace("*", "")}\n\n' for i, c in enumerate(m["cues"], 1))
            if srt.strip() != expected.strip():
                raise ValueError("字幕与本次项目不一致，已停止打包")
            documents["captions.srt"] = expected.encode("utf-8")
        for content in documents.values():
            if re.search(rb"(?<!:)/(Users|Volumes|private|tmp|home|var)/", content):
                raise ValueError("交接文档中检测到本机路径，请检查素材与文案")
        staged = Path(tmp) / dest.name
        with ZipFile(staged, "x", ZIP_STORED, strict_timestamps=False) as archive:
            for entry, data in documents.items():
                archive.writestr(entry, data)
            for entry, path in tl.files.items():
                archive.write(path, entry)
        counts = _check(staged, tl, name, m, documents)
        staged.rename(dest)
    return {"draft_name": name, "tracks": counts, "media_count": len(tl.files), "video": video,
            "zip": dest.name}
