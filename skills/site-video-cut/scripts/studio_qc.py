"""Release checks for the actual artifacts. A technical pass never approves content."""
from fractions import Fraction
from hashlib import sha256
from pathlib import Path
import re
from tempfile import TemporaryDirectory

from PIL import Image
from pymediainfo import MediaInfo

from studio_ass import _size, _bio_gap, frame, write_tracks
from studio_config import VERSION, local_file, require, save
from studio_plan import probe_video
from studio_signal import inspect_signals
from studio_listen import inspect_mix


def clock(ms):
    if ms is None:
        return "全片"
    return f"{ms//60000:02}:{ms//1000%60:02}.{ms%1000:03}"


def _issue(issues, item, detail, at=None, level="review"):
    issues.append(dict(level=level, item=item, detail=detail, at_ms=at))


def _cue(m, row):
    return "　".join(c["text"].replace("*","") for c in m["cues"]
                    if min(c["end"],row["end"])-max(c["start"],row["start"]) >= 33)


def editorial(m):
    """Warnings are evidence for a review, not replacements for an editor."""
    issues, shots = [], []
    s, v, cues = m["style"], m["video"], m["cues"]
    def warn(*args):
        _issue(issues,*args)
    for note in m["review"]:
        match = re.match(r"(\d+):(\d\d)", note)
        at = int(match[1])*60000 + int(match[2])*1000 if match else None
        warn("项目待核", note, at)
    if not cues:
        warn("未配置字幕", "确认是否有意省略字幕，核实文字可读性和口播完整性。",0)
    last = s["cover_ms"] if m["cover"] else 0
    for cue in cues:
        a,b,raw = cue["start"],cue["end"],cue["text"].replace("*","")
        if a-last>=2500:
            warn("字幕空档", f"至 {clock(a)} 没有字幕，复听是否漏句。",last)
        last = b
        if frame(a,v["fps"])==frame(b,v["fps"]):
            warn("字幕时间", f"「{raw}」不足一个实际显示帧。",a,"block")
        n = len(re.sub(r"[\s，。！？、,.!?]","",raw))
        if b-a<350 or n*1000/(b-a)>8:
            warn("字幕阅读速度",f"「{raw}」{n} 字仅有 {(b-a)/1000:.2f} 秒，按气口分句或延长。",a)
        fitted = _size(raw,s["caption_size"],930)
        if fitted < s["caption_size"]*.78 or fitted<44:
            warn("字幕缩小",f"「{raw}」设计字号 {fitted}，目标 {s['caption_size']}，在手机上检查长句。",a)
        if cue["y"] + fitted/2 > 1728 or cue["y"] - fitted/2 < 96:
            warn("字幕安全区", f"「{raw}」靠近画面边缘，检查平台遮挡。",a)
        if (m["name"] or m["byline"]) and any(x<b and a<y for x,y in m["windows"]):
            lines = []
            if m["name"]:
                lines.append((s["name_y"],s["name_size"]))
            if m["byline"]:
                lines.append((s["name_y"]+(_bio_gap(s) if m["name"] else 0),s["bio_size"]))
            if any(abs(cue["y"]-y) < (h+fitted)/2+8 for y,h in lines):
                warn("字幕与署名",f"「{raw}」可能与署名同高，检查文字遮挡。",a)
        if re.search(r"(?:准备|领取|整理|送你|分享).{0,10}(?:清单|手册|资料)|(?:清单|手册)",raw):
            if not any(x["start"]<b and a<x["end"] for x in m["photos"]+([m["card"]] if m["card"] else [])):
                warn("资料画面",f"「{raw}」没有同步资料图。核对语境，确有资料时配真实封面或标明示意。",a)
    if cues and m["duration"]-last >=2500:
        warn("片尾字幕空档","复听最后一句和结尾。",last)
    n = len(m["chapters"])
    digits = {k:i for i,k in enumerate("零一二三四五六七八九十")}
    digits["两"]=2
    for cue in cues:
        found = re.search(r"(?:下面|这|记住|分享|总结|有|给你|^)([一二两三四五六七八九十]|\d{1,2})(?:条规律|个建议|句话|个要点|个方法|个技巧|条建议|大原则|个原则)", cue["text"].replace("*",""))
        if found and int(digits.get(found[1], found[1]))!=n:
            warn("枚举数量",f"口播提到「{found[0]}」，分条标题有 {n} 个。按语境核对数量与顺序。",cue["start"])
    if n>=2 and not m["card"]:
        warn("分条总览","已有分条，未见总览。按本期口播和客户要求核实。",m["chapters"][0]["start"])
    if m["card"]:
        card=m["card"]
        if not s["card_art"]:
            warn("总览版式","使用了基础文字底版。核对客户是否需要配图和层次。",card["start"])
        if card["end"]-card["start"] < 650*n:
            warn("总览停留","逐条扫读时间不足，考虑缩短标题或延长。",card["start"])
    fx = {f["id"]:f["label"] for f in m["effects"]}
    for row in m["photos"]+m["chapters"]+([m["card"]] if m["card"] else []):
        a,b,key = row["start"],row["end"],row["id"]
        item=dict(at_ms=a,end_ms=b,id=key,words=_cue(m,row),sound=fx.get(key,""))
        if "path" in row:
            item.update(kind="配图",name=Path(row["path"]).name)
            if key in m["rights_pending"]:
                warn("用图范围",f'{key} · {item["name"]} 的使用范围未核实。核实或更换后再交付。',a,"block")
            with Image.open(row["path"]) as im:
                x,y = im.size
                if im.getexif().get(274,1) in (5,6,7,8):
                    x,y = y,x
            ratio = max(v["width"]/x, v["height"]*row["height"]/1920/y)
            item.update(pixel_size=[x,y],scale=round(ratio,2))
            if ratio>1.5:
                warn("配图清晰度", f"{key} 原图 {x}×{y}，铺入画面约放大 {ratio:.1f} 倍。核对裁切后细节或找大图。", a)
            if b-a<500:
                warn("短镜头",f"{key} 只出现 {b-a} 毫秒，复看主体能否辨认。",a)
        elif "title" in row:
            item.update(kind="分条",name=row["title"])
        else:
            item.update(kind="总览",name=" · ".join(c["title"] for c in m["chapters"]))
        shots.append(item)
    if m["music"] and not s["music_volume"]:
        warn("配乐音量","已选音乐但音量为零，确认是否有意静音。",0)
    if cues:
        longest=max(cues,key=lambda c:len(c["text"].replace("*","")))
        shots.append(dict(kind="最长字幕",name="检查换行、脸部和侧边留白",words=longest["text"].replace("*",""),
                          at_ms=longest["start"],end_ms=longest["end"],sound=""))
    cursor=0
    for i,(a,b) in enumerate(m["keep"]):
        if i:
            shots.append(dict(kind="剪点",name=f"原片 {clock(m['keep'][i-1][1])} → {clock(a)}",
                              at_ms=cursor, end_ms=min(m["duration"],cursor+800),words="听断句、气口和删减处的原意",sound=""))
        cursor+=b-a
    return dict(issues=issues,shots=sorted(shots,key=lambda r:r["at_ms"]))


def _movie(m, path):
    actual = probe_video(path)
    meta = MediaInfo.parse(str(path))
    video=m["video"]
    for key in ("width","height","fps","bit_depth","color_primaries","transfer","matrix","range"):
        require(not video[key] or actual[key]==video[key],
                f"成片 {key} 应为 {video[key]}，实测 {actual[key]}。从相机原片恢复规格。")
    require(not actual["rotation"] and not actual["vfr"],"成片方向或时间基准异常")
    expected=round(m["duration"]*Fraction(video["fps"])/1000)
    require(int(meta.video_tracks[0].frame_count or 0)==expected,"容器记录的总帧数不符")
    require(abs(actual["duration_ms"]-m["duration"])<=max(2,510/float(Fraction(video["fps"]))+1),
            "成片画面时长与计划不符")
    audio=int(meta.audio_tracks[0].duration or 0)
    require(abs(audio-m["duration"])<=38,"音频时长与计划相差超过 38 毫秒")
    digest=sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda:stream.read(2*1024*1024), b""):
            digest.update(chunk)
    actual.update(frames=expected,audio_ms=audio,sha256=digest.hexdigest())
    return actual


def _text_tracks(m,out,issues):
    with TemporaryDirectory() as tmp:
        write_tracks(m,Path(tmp))
        for file in ("captions.srt","interview.ass"):
            a=local_file(out,file).read_text(encoding="utf-8-sig")
            b=(Path(tmp)/file).read_text(encoding="utf-8-sig")
            if a!=b:
                left,right=a.splitlines(),b.splitlines()
                i=next((j for j,(x,y) in enumerate(zip(left,right)) if x!=y),min(len(left),len(right)))
                _issue(issues,"字幕与排版",f"{file} 第 {i+1} 行起与计划不同。核实是否有人工改字、字体替换或时间调整。",
                       None,"block" if file.endswith("srt") else "review")
    with Image.open(local_file(out,"cover.jpg")) as image:
        require(image.size==(m["video"]["width"],m["video"]["height"]),"封面尺寸与源片不符")
        image.verify()


def _run(result,name,work):
    try:
        return work()
    except Exception as exc:
        # QC must fail closed. Preserve other evidence even when a file is unreadable.
        _issue(result["issues"],name,f"未通过。{type(exc).__name__} {str(exc)[:480]}。核对后重新自检。",None,"block")
        return None


def _extract(result,name,key,work):
    group=_run(result,name,work)
    if group is not None:
        result["issues"].extend(group["issues"])
        result[key]=group["metrics"]


def inspect_delivery(m,out,draft,*,fresh=False,movie_name="mix.mp4",direction=None):
    from studio_qc_draft import inspect_draft
    result=dict(version=VERSION,client=m["client"],project=m["project"],style_id=m["style_id"],
                duration_ms=m["duration"],source=m["video"],movie=movie_name,
                direction=direction or {},issues=[],shots=[],counts={k:len(m[k]) for k in
                  ("keep","cues","photos","chapters","effects")})
    pre=_run(result,"内容与版式",lambda:editorial(m))
    if pre:
        result.update(shots=pre["shots"])
        result["issues"].extend(pre["issues"])
    _run(result,"封面与文字轨",lambda:_text_tracks(m,out,result["issues"]))
    path=_run(result,"观看版文件",lambda:local_file(out,movie_name,(".mp4",)))
    if path:
        result["actual"]=_run(result,"成片规格",lambda:_movie(m,path))
        _extract(result,"成片解码","signal",lambda:_screen(m,out,path))
        if "signal" in result and result["signal"]["decoded_frames"]!=round(m["duration"]*Fraction(m["video"]["fps"])/1000):
            _issue(result["issues"],"实测帧数","逐帧解码数量与计划不一致，核对输出是否截断。",None,"block")
        _extract(result,"混音与原声抽比","mix",lambda:inspect_mix(m,path))
    _extract(result,"剪映交接","draft",lambda:inspect_draft(m,out,draft,fresh=fresh))
    return result


def finish(result, folder, movie):
    from studio_review import write_review
    problems=result["issues"]
    require(all(i["level"] in ("block","review") for i in problems),"未知检查状态")
    problems.sort(key=lambda i:(i["level"]!="block",i["at_ms"] if i["at_ms"] is not None else -1))
    blocks=sum(row["level"]=="block" for row in problems)
    summary=dict(status="blocked" if blocks else "needs_review",
                 label="暂停交付" if blocks else "待审片",blocked=blocks,
                 review=len(problems)-blocks,manual_approved=False,
                 report="交付自检.md",page="审片.html")
    result["summary"]=summary
    save(folder/"qc.json",result)
    write_review(result,folder,movie)
    return summary


def legacy_qc(movie, source, duration):
    """Signal checks on actual legacy output. Do not claim a modern draft check."""
    movie=Path(movie).resolve(strict=True)
    result=dict(version=VERSION,client="旧流程",project=movie.stem,style_id="单独核实",duration_ms=duration,
                source=source,movie=movie.name,issues=[],shots=[],direction={},counts={})
    result["actual"]=_run(result,"成片规格",lambda:_movie(dict(video=source,duration=duration),movie))
    _extract(result,"成片解码","signal",lambda:inspect_signals(movie,duration))
    if result.get("actual") and result.get("signal") and result["signal"]["decoded_frames"]!=result["actual"]["frames"]:
        _issue(result["issues"],"实测帧数","逐帧解码数量与计划不一致，请核实片尾。",None,"block")
    _issue(result["issues"],"旧流程范围","本次只查成片信号与源规格，单独核对配图、字幕、混音与剪映轨道。")
    dest=movie.parent/("自检-"+movie.stem)
    dest.mkdir()
    summary=finish(result,dest,movie)
    require(not summary["blocked"],f"成片暂停交付，详见 {dest}")


def _screen(m, out, path):
    """Reuse the full decode to compare each insert's first frame against its clip."""
    from imageio_ffmpeg import get_ffmpeg_exe
    import numpy as np
    import subprocess
    fps=m["video"]["fps"]
    shots=[(row["start"],row["id"]) for row in m["photos"]]
    if m["card"]:
        shots.append((m["card"]["start"],"card"))
    shots.sort()
    if not shots or len(shots)>500:
        group=inspect_signals(path,m["duration"])
        if shots:
            _issue(group["issues"],"配图入点","镜头超过 500，未做首帧比对，须分段复看。")
        return group
    frames=[frame(a,fps) for a,_ in shots]
    with TemporaryDirectory() as tmp:
        probe=Path(tmp)/"frames.yuv"
        group=inspect_signals(path,m["duration"],(frames,probe))
        size=160*160*3//2
        require(probe.stat().st_size==size*len(shots),"配图入点采样帧数与计划不符")
        checks=group["metrics"]["image_checks"]=[]
        with probe.open("rb") as f:
            for a,key in shots:
                sample=f.read(size)
                clip=local_file(out,f"clips/{key}.mp4")
                ref=subprocess.check_output([get_ffmpeg_exe(),"-v","error","-nostdin","-xerror",
                    "-threads","2","-i",str(clip),"-map","0:v:0","-frames:v","1","-vf",
                    "scale=160:160:flags=neighbor:out_range=tv,format=yuv420p",
                    "-threads","1","-f","rawvideo","-"])
                require(len(ref)==size,"无法解码对应配图 "+key)
                # The mixed frame also has labels, subtitles and sometimes chapter titles.
                # Small differences do not prove an exact match or actual readability.
                diff=np.abs(np.frombuffer(ref,"u1").astype(int)-np.frombuffer(sample,"u1"))
                ratio=float(np.mean(diff>24))
                checks.append(dict(at_ms=a,id=key,difference=round(ratio,4),review=ratio>.12))
                if ratio>.12:
                    _issue(group["issues"],"配图入点",f"{key} 首帧与预期镜头有 {ratio:.0%} 的采样值差异较大，请排查错图、延迟和文字遮挡。",a)
        return group
