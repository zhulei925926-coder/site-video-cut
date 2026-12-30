"""Version a locked 9:16 interview cut using a project-specific cue sheet."""
import argparse
import json
import subprocess

from pathlib import Path
import imageio_ffmpeg
from studio_plan import probe_video
from studio_render import _color_filter, _encode, _overlay
from studio import _verify_video
from cut import srt_time, load
from titles import timecode, clean

HEADER = """[Script Info]
ScriptType: v4.00+
PlayResX: 1080
PlayResY: 1920
WrapStyle: 2
ScaledBorderAndShadow: yes
[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Speech,Heiti SC,65,&H00FFFFFF,&H00000000,&H43030303,&H60000000,0,0,0,0,100,100,0,0,1,2,3,5,0,0,0,1
Style: Name,Heiti SC,43,&H006CD9FF,&H00000000,&H35000000,&H64000000,-1,0,0,0,100,100,2,0,1,2,3,4,0,0,0,1
Style: Bio,Songti SC,35,&H00FFFFFF,&H00000000,&H51000000,&H64000000,-1,0,0,0,95,108,4,0,1,1.6,2,4,0,0,0,1
Style: Title,Songti SC,112,&H0082DFFF,&H00000000,&H49000000,&H42000000,-1,0,0,0,95,112,6,0,1,2,6,5,0,0,0,1
[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""


def event(a,b,kind,body,z=0):
    return f"Dialogue: {z},{timecode(a)},{timecode(b)},{kind},,0,0,0,,{body}\n"


def captions(opts, out, length):
    events, srt = [], []
    cues = opts["cues"]
    for i,(a,line) in enumerate(cues):
        b = cues[i+1][0] if i+1 < len(cues) else length
        if not (100 <= a < b <= length) or line.count("*")%2:
            raise ValueError(f"Invalid cue {i+1}")
        parts = clean(line).split("*")
        text = "".join(parts)
        if len(text)>15 or not text:
            raise ValueError(f"Split long cue {i+1}")
        srt.append(f"{i+1}\n{srt_time(a)} --> {srt_time(b)}\n{text}\n\n")
        size = min(61,int(930/len(text)))
        at = r"{\pos(540,1284)\fs%d}"%size
        body = "".join((r"{\b1}"+s+r"{\b0}") if k%2 else s for k,s in enumerate(parts))
        events.append(event(a,b,"Speech",at+body))
        if len(parts)>1:
            # A second white edge on the accented glyphs keeps the regular strokes light.
            strong = "".join((r"{\alpha&H00&\b1\3c&HFFFFFF&\bord1.40\shad0}"+s)
                         if k%2 else (r"{\alpha&HFF&\b0\bord2\shad3}"+s)
                         for k,s in enumerate(parts))
            events.append(event(a,b,"Speech",at+strong,1))
    for y,name,style in [(1022,"name","Name"),(1076,"byline","Bio")]:
        if opts.get(name):
            events.append(event(100,length,style,r"{\pos(60,%d)}"%y+clean(opts[name])))
    for i,line in enumerate(opts["cover"]):
        events.append(event(0,100,"Title",r"{\pos(540,%d)\fs%d%s}"%(
            1100+i*168,min(116,920//len(line)),r"\c&HFFFFFF&" if i else "")+clean(line)))
    (out/"interview.ass").write_text(HEADER+"".join(events),encoding="utf8")
    (out/"captions.srt").write_text("".join(srt),encoding="utf8")


def run(directory,*args):
    subprocess.run([imageio_ffmpeg.get_ffmpeg_exe(),"-nostdin","-v","error","-n",*map(str,args)],
                   cwd=directory,check=True)


def render(src, config, out, check):
    opts=load(config)
    video=probe_video(src)
    w,h=video["width"],video["height"]
    length=video["duration_ms"]
    if w*16!=h*9:
        raise ValueError("此旧版访谈排版只支持 9:16 主片，请使用多客户版处理其他画幅")
    out.mkdir(exist_ok=True,parents=True)
    captions(opts,out,length)
    if check:
        for t in check:
            run(out,"-ss",t,"-i",src,"-vf",f"setpts=PTS+{t}/TB,drawbox=c=black@0.5:t=fill:enable='lt(t,0.1)',ass=interview.ass,scale=432:768",
                "-frames:v",1,"-update",1,f"check-{t}.png")
        return
    # Apply framing underneath the subtitles.  Keep the original audio and all cut boundaries.
    gate="+".join(f"gte(t,{a/1000})*lt(t,{b/1000})" for a,b in opts.get("push",[]))
    framing=(f"[0:v]split=2[base][detail];[detail]scale={round(w*.55)*2}:{round(h*.55)*2},crop={w}:{h},setsar=1[zoom];"
             f"[base][zoom]{_overlay(video)}:enable='{gate}'," if gate else "[0:v]")
    graph=framing+"drawbox=c=black@0.5:t=fill:enable='lt(t,0.1)',ass=interview.ass,"+_color_filter(video)+"[v]"
    run(out,"-i",src,"-filter_complex",graph,"-map","[v]","-map","0:a:0",
        *_encode(video),"-c:a","copy","-movflags","+faststart+write_colr","voice.mp4")
    _verify_video(out/"voice.mp4",dict(video=video))
    run(out,"-i","voice.mp4","-frames:v",1,"-q:v",2,"-update",1,"cover.jpg")
    if opts.get("music"):
        music=(config.parent/opts["music"]).resolve(strict=True)
        dur=length/1000
        signals=["[0:a]aresample=48000[voice]",
                 f"[1:a]aresample=48000,atrim=0:{dur},volume=0.44,afade=t=in:d=0.35,afade=t=out:st={dur-2}:d=2[bed]"]
        mix="[voice][bed]"
        inputs=["-i","voice.mp4","-i",music]
        ticks=opts.get("ticks",[])
        if ticks:
            effect=(config.parent/opts["fx"]).resolve(strict=True)
            inputs+=["-i",effect]
            signals.append(f"[2:a]aresample=48000,volume=0.32,asplit={len(ticks)}"+"".join(f"[e{i}]" for i in range(len(ticks))))
            for i,t in enumerate(ticks):
                signals.append(f"[e{i}]adelay={t}:all=1[t{i}]")
                mix+=f"[t{i}]"
        signals.append(mix+f"amix=inputs={len(ticks)+2}:duration=first:normalize=0,alimiter=limit=0.93:level=false:latency=1,atrim=0:{dur}[a]")
        run(out,*inputs,"-filter_complex",";".join(signals),"-map","0:v:0","-map","[a]",
            "-c:v","copy","-c:a","aac","-b:a","192k","-movflags","+faststart","mix.mp4")
        _verify_video(out/"mix.mp4",dict(video=video))
    from studio_qc import legacy_qc
    legacy_qc(out/("mix.mp4" if opts.get("music") else "voice.mp4"),video,length)


if __name__=="__main__":
    p=argparse.ArgumentParser()
    for arg in ("video","config","output"):
        p.add_argument(arg,type=Path)
    p.add_argument("--check",nargs="+",type=float)
    args=p.parse_args()
    render(args.video.resolve(),args.config.resolve(),args.output.resolve(),args.check)
