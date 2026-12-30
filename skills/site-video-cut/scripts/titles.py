"""Style Chinese captions for the viewing copy. Keep Jianying captions editable."""
import argparse
import json
import re
import subprocess
from pathlib import Path
import imageio_ffmpeg

HEADER = """[Script Info]
ScriptType: v4.00+
PlayResX: 1080
PlayResY: 1920
WrapStyle: 2
ScaledBorderAndShadow: yes
[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Speech,Heiti SC,66,&H00FFFFFF,&H00000000,&H20130F0C,&H80000000,-1,0,0,0,100,100,1,0,1,4,3,2,35,35,436,1
Style: Topic,Heiti SC,46,&H0098E1FF,&H00000000,&H20130F0C,&H90000000,-1,0,0,0,100,100,2,0,1,3,2,2,30,30,535,1
[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""


def timecode(ms):
    return f"{ms//3600000}:{ms//60000%60:02}:{ms//1000%60:02}.{ms//10%100:02}"


def clean(text):
    return re.sub(r"[{}\\\r\n]", "", text)


def style(base, labels, highlights):
    srt = (base/"captions.srt").read_text(encoding="utf-8")
    events = []
    for entry in srt.strip().split("\n\n"):
        _, timing, text = entry.split("\n",2)
        start, end = [timecode(((int(h)*60+int(m))*60+int(s))*1000+int(ms))
                      for h,m,s,ms in re.findall(r"(\d+):(\d+):(\d+),(\d+)",timing)]
        text = clean(text)
        size = min(66, int(936/max(1,len(text)))-1)
        if size < 42:
            raise ValueError("请把长字幕分成短句")
        for word in highlights:
            if word in text:
                text = text.replace(word, r"{\c&H98E1FF&}"+word+r"{\c&HFFFFFF&}")
                break
        events.append(f"Dialogue: 0,{start},{end},Speech,,0,0,0,,{{\\fs{size}}}{text}\n")
    for a,b,label in labels:
        events.append(f"Dialogue: 1,{timecode(a)},{timecode(b)},Topic,,0,0,0,,{{\\fad(130,150)}}{clean(label)}\n")
    (base/"titles.ass").write_text(HEADER+"".join(events),encoding="utf-8")


if __name__ == "__main__":
    cli = argparse.ArgumentParser()
    cli.add_argument("folder",type=Path)
    cli.add_argument("--style",type=Path)
    cli.add_argument("--sample",type=float)
    args = cli.parse_args()
    opts = json.loads(args.style.read_text(encoding="utf-8")) if args.style else {}
    style(args.folder,opts.get("topics",[]),opts.get("keywords",[]))
    cmd = [imageio_ffmpeg.get_ffmpeg_exe(),"-nostdin","-v","error","-n"]
    cmd += ["-i","preview.mp4","-map","0:v:0","-sn"]
    if args.sample is not None:
        cmd += ["-vf","ass=titles.ass","-ss",str(args.sample),"-frames:v","1","-update","1",f"frame-{args.sample}.png"]
    else:
        from studio_plan import probe_video
        from studio_render import _color_filter, _encode
        from studio import _verify_video
        video=probe_video(args.folder/"preview.mp4")
        cmd += ["-vf","ass=titles.ass,"+_color_filter(video),"-map","0:a:0",*_encode(video),"-c:a","copy",
                "-movflags","+faststart+write_colr","captioned.mp4"]
    subprocess.run(cmd,cwd=args.folder,check=True)
    if args.sample is None:
        _verify_video(args.folder/"captioned.mp4",dict(video=video))
        from studio_qc import legacy_qc
        legacy_qc(args.folder/"captioned.mp4",video,video["duration_ms"])
