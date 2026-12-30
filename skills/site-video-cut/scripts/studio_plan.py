"""Compile one self-contained customer project. No imports of past edits."""
from fractions import Fraction
from pathlib import Path

from studio_config import (local_file, load, token, text, number, require, strict,
                           profile, resolved_visual, safe_child, TEMPLATES)


def project_dir(root, client, pid):
    home = safe_child(root, token(client["id"]))
    return safe_child(safe_child(home, "projects"), token(pid))


def _rate(track):
    """Use the declared playback rate, never a default or a rounded integer."""
    try:
        if track.framerate_num and track.framerate_den:
            value = Fraction(int(track.framerate_num), int(track.framerate_den))
        else:
            value = Fraction(str(track.frame_rate))
    except (ValueError, ZeroDivisionError, TypeError) as exc:
        raise ValueError("无法读取原片帧率，已停止以免误降帧") from exc
    require(value > 0, "原片帧率无效")
    return value


def _color(value, choices):
    if not value or value in ("Unknown", "Unspecified"):
        return ""
    require(value in choices, f"无法原样处理色彩标记 {value}，已停止以免改变画质")
    return choices[value]


def probe_video(path, require_audio=True):
    """Describe display dimensions and the exact nominal timeline rate.

    Phone footage can have a display matrix and variable frame times. Keep
    the original file intact and use its nominal rate on the editing grid.
    """
    from pymediainfo import MediaInfo
    info = MediaInfo.parse(str(path))
    require(info.video_tracks and (not require_audio or info.audio_tracks), "源文件须有画面和口播音轨")
    track = info.video_tracks[0]
    width, height = int(track.width or 0), int(track.height or 0)
    angle = float(track.rotation or 0) % 360
    require(width > 0 and height > 0 and width % 2 == height % 2 == 0,
            "原片尺寸缺失或为奇数，不能在不改尺寸的情况下按 4:2:0 输出")
    require(angle in (0,90,180,270), "原片旋转角度无法无损转正，请先核对拍摄方向")
    require(float(track.pixel_aspect_ratio or 1) == 1, "暂不支持非方形像素，已停止以免拉伸")
    require(track.scan_type not in ("Interlaced","MBAFF"), "暂不支持隔行素材，已停止以免改变场序")
    fps = _rate(track)
    depth = int(track.bit_depth or 0)
    require(depth in (8,10) and track.chroma_subsampling == "4:2:0",
            f"暂不支持 {depth or '未知'} 位 {track.chroma_subsampling or '未知色度'}，已停止以免损失色彩")
    require(not track.hdr_format and track.transfer_characteristics not in ("HLG","PQ","SMPTE ST 2084"),
            "检测到 HDR 或动态元数据，当前不能保真合成，已停止以免转为 SDR")
    duration = int(track.duration or info.general_tracks[0].duration or 0)
    require(duration > 0, "无法读取原片时长")
    swap = angle in (90,270)
    colors = {"BT.709":"bt709","BT.470 System B/G":"bt470bg","BT.601 NTSC":"smpte170m",
              "BT.601 PAL":"bt470bg","BT.2020":"bt2020","SMPTE 170M":"smpte170m"}
    return dict(width=height if swap else width, height=width if swap else height,
                coded_width=width, coded_height=height, rotation=int(angle),
                fps=f"{fps.numerator}/{fps.denominator}", vfr=track.frame_rate_mode=="VFR",
                average_fps=round(int(track.frame_count)*1000/duration,5) if track.frame_count else None,
                bit_depth=depth, bit_rate=int(track.bit_rate or 0),
                codec={"AVC":"h264","HEVC":"hevc"}.get(track.format, str(track.format).lower()),
                color_primaries=_color(track.color_primaries,colors),
                transfer=_color(track.transfer_characteristics,{"BT.709":"bt709","BT.601":"smpte170m",
                                "BT.2020 (10-bit)":"bt2020-10","sRGB/sYCC":"iec61966-2-1"}),
                matrix=_color(track.matrix_coefficients,{"BT.709":"bt709","BT.601":"smpte170m",
                              "BT.2020 non-constant":"bt2020nc","BT.470 System B/G":"bt470bg"}),
                range=_color(track.color_range,{"Full":"pc","Limited":"tv"}),
                duration_ms=duration, file_size=Path(path).stat().st_size)


def project_source(d, settings):
    path = local_file(safe_child(d,"media"), settings["source"], (".mp4",".mov",".m4v"))
    spec = probe_video(path)
    if "source_spec" in settings:
        saved = settings["source_spec"]
        require(isinstance(saved,dict) and all(saved.get(k)==spec[k] for k in spec
                if k not in ("average_fps", "bit_rate")),
                "源片与建项目时的规格或文件大小不同，请找回原片。不得用低画质代理替代原片交付")
    return str(path), spec


def segments(items, end):
    previous = 0
    for a,b in items:
        require(type(a) is int and type(b) is int and previous <= a < b <= end and b-a >= 40,
                f"时间段 {a}–{b} 需按毫秒排序，不能重叠、短于 40 毫秒或超出 {end}")
        previous = b
    return items


def read_project(root, client, pid):
    d = project_dir(root,client,pid)
    task = load(local_file(d,"project.json"))
    strict(task, list(load(TEMPLATES/"project.json")) + ["music","music_volume","show_identity","sound_enabled","source_spec"], "单片")
    require(task["schema"] == 1 and task["client"] == client["id"] and task["project"] == pid,
            "单片编号或所属客户与当前目录不一致")
    return task


def compile_plan(root, client, pid):
    d = project_dir(root,client,pid)
    media = safe_child(d,"media")
    assets = safe_child(d.parent.parent,"assets")
    task = read_project(root,client,pid)
    sid = token(task["style_id"])
    style = profile(root,client,sid)
    vis = resolved_visual(style)
    src, video = project_source(d,task)
    length = video["duration_ms"]
    fps = Fraction(video["fps"])
    keep = segments(task["keep"],length)
    require(keep, "尚未确定保留片段。先核对口播，再填写 keep")
    boundaries = [0]
    for a,b in keep:
        boundaries.append(boundaries[-1]+b-a)
    dur = boundaries[-1]
    push = segments(task["push"],dur)
    require(all(a in boundaries and b in boundaries for a,b in push), "推近时段必须对齐口播剪点")
    cover = task["cover"]
    require(isinstance(cover,list) and len(cover)<=2, "封面最多两行")
    for label in cover:
        text(label,18)
    intro = vis["cover_ms"] if cover else 0
    require(not cover or 40<=intro<dur, "封面至少显示 40 毫秒且短于成片")
    require(isinstance(task["review"],list), "review 应为待复核项列表")
    notes = [text(s,220) for s in task["review"]]
    visible = task.get("show_identity", True)
    sound_enabled = task.get("sound_enabled", True)
    require(type(visible) is bool and type(sound_enabled) is bool, "单片开关需用布尔值")
    music = task.get("music",style["music"])
    music = str(local_file(assets,music,(".wav",".mp3",".m4a",".aac",".flac"))) if music else ""
    vis["music_volume"] = number(task.get("music_volume",style["music_volume"]),0,2)
    photos, chapters, effects, reserved = [],[],[],set()
    rights = []
    def attach(event):
        key = token(event["id"])
        require(key not in reserved, f"镜头或章节代号重复 {key}")
        reserved.add(key)
        segments([[event["start"],event["end"]]], dur)
        require(event["start"] >= intro,"镜头、章节和总览不得覆盖封面")
        code = event.get("sound","")
        if not code or not sound_enabled:
            return
        require(code in style["sounds"], f"本客户未定义音效 {code}")
        s = style["sounds"][code]
        pos = round(round(event["start"] * fps / 1000) * 1000 / fps - s["peak_ms"])
        require(pos>=0, f"{key} 音效前导时间不足")
        volume = number(event.get("volume",s["volume"]),0,5)
        if volume:
            effects.append(dict(id=key, start=pos, code=code, label=s.get("label",code), volume=volume,
                                path=str(local_file(assets,s["file"],(".wav",)))))
    common = ("id","start","end","sound","volume")
    for obj in task["chapters"]:
        strict(obj,common+("title",),"章节")
        attach(obj)
        chapters.append(dict(id=obj["id"],start=obj["start"],end=obj["end"],title=text(obj["title"],18)))
    segments([(c["start"],c["end"]) for c in chapters],dur)
    card = task["card"]
    if card is not None:
        strict(card,common+("art",),"清单")
        attach(card)
        require(1<=len(chapters)<=10, "单页清单需要 1 至 10 条章节")
        if card.get("art"):
            vis["card_art"] = str(local_file(media,card["art"],(".png",)))
        card = dict(id=card["id"],start=card["start"], end=card["end"])
        require(all(c["end"]<=card["start"] or c["start"]>=card["end"] for c in chapters),
                "清单不应与分条标题同时出现")
    for obj in task["photos"]:
        strict(obj,common+("file","height","focus","tag","ratio","photo_label","credit","watermark_free","use_checked"),"配图")
        attach(obj)
        require(obj["id"] != "card", "card 保留给总览底版")
        require(obj.get("watermark_free") is True, f'{obj["id"]} 未通过原图无水印核对，不能进入预览或成片')
        require(obj.get("credit","").strip(), "请在 credit 记录图源")
        if obj.get("use_checked") is not True:
            rights.append(obj["id"])
        h = number(obj.get("height",1920),400,1920,True)
        require(h%2 == 0, "图片高度必须为偶数")
        img = local_file(media,obj["file"],(".jpg",".jpeg",".png"))
        from PIL import Image
        with Image.open(img) as im:
            im.verify()
        photos.append(dict(id=obj["id"], start=obj["start"],end=obj["end"],path=str(img),
                           height=h,focus=number(obj.get("focus",.5),0,1),
                           tag=text(obj.get("tag",""),18,True),
                           photo_label=text(obj.get("photo_label",vis["photo_label"]),12,True),
                           ratio=number(obj.get("ratio",0),0,3,True),credit=text(obj["credit"],1024)))
    segments([(r["start"],r["end"]) for r in photos],dur)
    covers = sorted([[r["start"],r["end"]] for r in photos+([card] if card else [])])
    windows, cursor = [],intro
    for a,b in segments(covers,dur):
        if a>cursor:
            windows.append([cursor,a])
        cursor=b
    if cursor<dur:
        windows.append([cursor,dur])
    cues=[]
    for line in task["cues"]:
        require(3<=len(line)<=4,"字幕格式为 [开始毫秒,结束毫秒,文字,可选纵坐标]")
        a,b,raw=line[:3]
        segments([[a,b]],dur)
        text(raw,96)
        require(a>=intro and raw.count("*")%2==0 and "**" not in raw and
                0<len(raw.replace("*","").strip())<=vis["max_chars"], f"字幕长度、标记或封面时间冲突 {raw}")
        low = card and card["start"]<b and a<card["end"]
        y=vis["card_caption_y"] if low else vis["caption_y"]
        if len(line)==4:
            y=number(line[3],55,1800,True)
        require(not low or y>=1490, "清单时段字幕需在底版下方")
        cues.append(dict(start=a,end=b,text=raw,y=y))
    segments([(r["start"],r["end"]) for r in cues],dur)
    return dict(client=client["id"],style_id=sid,project=pid,
                name=client["name"] if visible and vis["show_name"] else "",
                byline=client["byline"] if visible and vis["show_bio"] else "",
                source=src,video=video,duration=dur,keep=keep,push=push,style=vis,cues=cues,cover=cover,
                windows=windows,chapters=chapters,card=card,photos=photos,music=music,
                effects=sorted(effects,key=lambda e:e["start"]),review=notes,rights_pending=rights)


def summary(m):
    return {**{k:m[k] for k in ("client","style_id","project","name","byline","duration","review","rights_pending","video")},
            "counts":{k:len(m[k]) for k in ("keep","cues","photos","chapters","effects")},
            "font":m["style"]["font"],"accent":m["style"]["accent"],
            "music":bool(m["music"]),"card":bool(m["card"])}
