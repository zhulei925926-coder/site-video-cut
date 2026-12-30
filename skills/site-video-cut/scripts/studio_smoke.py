"""Run the complete two-client workflow with disposable, generated media."""
import io
import json
from contextlib import redirect_stdout
from pathlib import Path
from random import Random
import struct
import subprocess
import sys
from tempfile import TemporaryDirectory
import wave
from zipfile import ZipFile

sys.dont_write_bytecode = True

import imageio_ffmpeg
from PIL import Image

import studio
from studio_config import load, require, save


def ffmpeg(*args):
    return subprocess.check_output([imageio_ffmpeg.get_ffmpeg_exe(), "-nostdin", "-v",
                                    "error", "-n", *map(str, args)])


def transient(path):
    # A short decaying burst of noise, followed by silence. No music or voices.
    rng = Random(10)
    samples = [round(rng.uniform(-16000, 16000) * (1 - i / 960)) for i in range(960)]
    with wave.open(str(path), "wb") as sound:
        sound.setparams((1, 2, 48000, 0, "NONE", ""))
        sound.writeframes(struct.pack("<960h", *samples) + bytes(7680))


def check_movie(path, color, with_fx):
    # Sample a small patch away from titles during the full-screen insert.
    rgb = ffmpeg("-ss", "1.2", "-i", path, "-frames:v", 1, "-vf",
                 "crop=32:32:500:700,scale=1:1", "-pix_fmt", "rgb24", "-f", "rawvideo", "-")
    require(len(rgb) == 3 and all(abs(a-b) < 12 for a, b in zip(rgb, color)),
            "成片配图颜色与当前客户不一致")
    audio = ffmpeg("-i", path, "-vn", "-ac", 1, "-ar", 48000, "-f", "s16le", "-")
    peaks = [abs(s) for s, in struct.iter_unpack("<h", audio)]
    require(len(peaks) >= 48000 * 2, "成片音轨过短")
    if with_fx:
        require(max(peaks) > 500 and 0.96 <= peaks.index(max(peaks)) / 48000 <= 1.05,
                "甲的音效缺失或时间不符")
    else:
        require(50 < max(peaks) < 400, "乙的测试音缺失或混入了其他音效")


def check_draft(out, result, source, cid, caption, name, other):
    first = cid == "a"
    draft = result["draft"]
    folder = draft["draft_name"]
    prefix = f"media/{folder}/"
    with ZipFile(out / draft["zip"]) as archive:
        doc = json.loads(archive.read(folder + "/draft_content.json"))
        require(archive.read(prefix + "speech.mp4") == source.read_bytes(),
                "草稿口播素材不符")
        require(archive.read(prefix + "image_001.mp4") == (out / "clips/pic.mp4").read_bytes(),
                "草稿配图与本次渲染不一致")
        require(caption in archive.read("captions.srt").decode("utf-8"), "交接字幕不符")
    tracks = {t["name"] for t in doc["tracks"]}
    require({"口播", "字幕", "设计配图"} <= tracks, "缺少基本轨道")
    special = {"姓名", "简介", "清单底版", "分条标题", "总览第1条", "音效"}
    require(tracks & special == (special if first else set()), "客户专用轨道不符")
    mats = doc["materials"]
    for item in mats["videos"] + mats["audios"]:
        require(item["path"].startswith(f"D:/SiteCut/{cid}/demo/{prefix}"), "交接路径串用")
    require(len(mats["audios"]) == int(first), "草稿音效数量不符")
    bodies = [json.loads(t["content"]) for t in mats["texts"]]
    lines = [b["text"] for b in bodies]
    require(caption in lines and (name in lines) == first and other not in lines,
            "草稿署名或字幕串用")
    if first:
        styles = bodies[lines.index(caption)]["styles"]
        require(any(s.get("bold") and s["range"] == [2, 4] for s in styles),
                "草稿局部加粗未生效")
    return doc["id"]


def exercise(root, cid, name, other, color):
    def run(*args):
        return studio.main(["--root", str(root), *map(str, args)])

    first = cid == "a"
    home = root / cid
    source = root.parent / f"色块 {cid}.mp4"
    bg = "gray" if first else "black"
    ffmpeg("-f", "lavfi", "-i", f"color=c={bg}:s=1080x1920:r=30:d=2.5",
           "-f", "lavfi", "-i", "sine=frequency=200:sample_rate=48000:duration=2.5,volume=0.04",
           "-c:v", "libx264", "-threads", 4, "-preset", "ultrafast",
           "-pix_fmt", "yuv420p", "-c:a", "aac", source)
    style_file = home / "styles/default-v1.json"
    style = load(style_file)
    if first:
        transient(home / "assets/瞬态.wav")
        style["visual"].update(emphasis="bold")
        style["sounds"] = {"tick": dict(file="瞬态.wav", peak_ms=0, volume=0.8)}
    else:
        style["visual"].update(show_name=False, show_bio=False, accent="#88DDEE",
                               emphasis="color", caption_size=48)
    save(style_file, style, replace=True)
    # Both clients intentionally share the same project, style and file names.
    plan_file = Path(run("new", cid, "demo", source)["project"])
    require(plan_file == home / "projects/demo/project.json", "项目目录错误")
    plan = load(plan_file)
    try:
        scan = run("scan", cid, "demo")
    except ValueError as exc:
        # Silence detection should not invent any speech for this synthetic clip.
        if "整条被判为静音" not in str(exc):
            raise
    else:
        require(scan["duration"] == 2500 and not scan["suggested_keep"], "静音初筛异常")
    require(load(plan_file) == plan, "初筛改写了项目")
    Image.new("RGB", (540, 960), color).save(plan_file.parent / "media/配图.png")
    photo = dict(id="pic", file="配图.png", start=1000, end=1600, credit="自检生成的纯色图",
                 watermark_free=True, use_checked=True)
    cue = "甲看*红色*" if first else "乙看*蓝色*"
    plan.update(keep=[[0, 2500]], cover=["色块测试"], cues=[[1000, 1600, cue]], photos=[photo])
    if first:
        photo["sound"] = "tick"
        plan.update(card=dict(id="list", start=300, end=900),
                    chapters=[dict(id="one", title="甲的章节", start=1000, end=2000)])
    save(plan_file, plan, replace=True)
    checked = run("check", cid, "demo")
    require(checked["name"] == (name if first else "") and checked["duration"] == 2500
            and checked["counts"]["effects"] == int(first) and not checked["music"]
            and checked["accent"] == style["visual"]["accent"], "检查结果与客户配置不符")
    preview = Path(run("preview", cid, "demo")["output"])
    html = (preview / "分镜预览.html").read_text(encoding="utf-8")
    require(name in html and other not in html and "data:image/jpeg;base64," in html,
            "分镜客户或配图不符")
    draft_root = root.parent / "临时草稿"
    draft_root.mkdir(exist_ok=True)
    result = run("render", cid, "demo", "--draft-root", draft_root, "--win-root", f"D:/SiteCut/{cid}/demo")
    require(result["qc"]["status"]=="needs_review", "自检阻断了正常测试片")
    local = result["local_draft"]
    path = Path(local["folder"])
    require(local["written"] and path.parent == draft_root and local["tracks"] == result["draft"]["tracks"],
            "本机草稿目录或轨道数错误")
    stored = load(path / "draft_content.json")
    references = stored["materials"]["videos"] + stored["materials"]["audios"]
    require(stored["duration"] == 2500000 and all(Path(x["path"]).parent == path / "media"
            and Path(x["path"]).is_file() for x in references), "本机草稿素材异常")
    out = Path(result["output"])
    require(out.parent == preview.parent == home / "outputs/demo", "输出目录串用")
    require(load(out/"qc.json")["signal"]["decoded_frames"]==75 and
            (out/"交付自检.md").is_file() and (out/"审片.html").is_file(), "交付缺少自检结果")
    settings = load(out / "settings.json")
    require(settings["client"]["id"] == cid and settings["plan"] == plan
            and settings["style"] == style, "输出配置与本次项目不一致")
    ass = (out / "interview.ass").read_text(encoding="utf-8")
    require((name in ass) == first and other not in ass, "成片署名串用")
    check_movie(out / "mix.mp4", color, first)
    return check_draft(out, result, source, cid, cue.replace("*", ""), name, other)


def main():
    with TemporaryDirectory(prefix="剪辑 自检 ") as temp, redirect_stdout(io.StringIO()):
        root = Path(temp).resolve() / "客户"
        names = ["虚构甲", "虚构乙"]
        for cid, name in zip(("a", "b"), names):
            studio.main(["--root", str(root), "init", cid, name, "--bio", "自检简介"])
        a = exercise(root, "a", *names, (218, 48, 60))
        b = exercise(root, "b", *reversed(names), (41, 88, 211))
        require(a != b, "两份草稿标识重复")
    return {"status": "ok", "clients": 2, "previews": 2, "movies": 2, "drafts": 2, "local_drafts": 2,
            "duration_ms_each": 2500, "temporary_files_removed": True}


if __name__ == "__main__":
    print(json.dumps(main()))
