"""Generate a multi-track Windows draft for a locked talking-head cut."""
from pathlib import Path, PureWindowsPath
from argparse import ArgumentParser
from zipfile import ZipFile, ZIP_STORED
import shutil
import json
import uuid
from fractions import Fraction
import pyJianYingDraft as jy
from cut import load, save
from studio_plan import probe_video


def span(start,end):
    return jy.Timerange(start*1000,(end-start)*1000)


def bundle(plan_path, config, folder, root):
    plan, cfg=load(plan_path),load(config)
    source = (plan_path.parent/plan["source"]).resolve(strict=True)
    video = probe_video(source)
    w,h = video["width"],video["height"]
    rate = Fraction(video["fps"])
    if plan.get("inserts") or w*16 != h*9:
        raise ValueError("此旧版访谈排版只支持无配画的 9:16 口播时间线。请使用多客户版处理其他画幅")
    if any(plan.get("source_spec",video).get(k) != video[k] for k in ("width","height","fps","file_size","bit_depth")):
        raise ValueError("主片规格与计划不符，请重新核对原片")
    if not root.is_absolute():
        raise ValueError("请指定 Windows 解压位置")
    work=folder/"handoff"
    media=work/"media"
    media.mkdir(parents=True)
    name="SiteCut_"+uuid.uuid4().hex[:8]
    script=jy.DraftFolder(str(work)).create_draft(name,w,h,
                 fps=rate.numerator if rate.denominator==1 else float(rate))
    kinds=[("video","口播"),("video","封面"),("text","字幕"),("text","姓名"),("text","简介")]
    if cfg.get("music"):
        kinds.append(("audio","配乐"))
    if cfg.get("ticks"):
        kinds.append(("audio","音效"))
    script.append_tracks([jy.TrackSpec(getattr(jy.TrackType,k),n) for k,n in kinds])

    def asset(src,code):
        path=media/(code+src.suffix.lower())
        shutil.copyfile(src,path)
        return str(path)
    src=jy.VideoMaterial(asset(source,"speech"))
    src.width, src.height = w,h
    total=0
    for a,b in plan["keep"]:
        end=total+b-a
        zoom=1.1 if any(x<=total<y for x,y in cfg.get("push",[])) else 1.
        script.add_segment(jy.VideoSegment(src,span(total,end),source_timerange=span(a,b),
            clip_settings=jy.ClipSettings(scale_x=zoom,scale_y=zoom)),"口播")
        total=end
    script.add_segment(jy.VideoSegment(asset(folder/"cover.jpg","cover"),span(0,100)),"封面")
    def text_track(line,track,start,end,x,y,size,gold=False):
        s=jy.TextSegment(line.replace("*",""),span(start,end),
            style=jy.TextStyle(size=size,align=1,bold=gold,color=(1.,.84,.34) if gold else (1.,1.,1.)),
            clip_settings=jy.ClipSettings(transform_x=x,transform_y=y),
            border=jy.TextBorder(width=14,alpha=.74),shadow=jy.TextShadow(alpha=.65,distance=3))
        script.add_segment(s,track)
        return s.material_id
    emphasis={}
    for i,(a,line) in enumerate(cfg["cues"]):
        b=cfg["cues"][i+1][0] if i+1<len(cfg["cues"]) else total
        ident=text_track(line,"字幕",a,b,0,-.337,5.4)
        if "*" in line:
            emphasis[ident]=line.split("*")
    if cfg.get("name"):
        text_track(cfg["name"],"姓名",100,total,-.765,-.065,3.8,True)
    if cfg.get("byline"):
        text_track(cfg["byline"],"简介",100,total,-.69,-.123,3.1)
    if cfg.get("music"):
        bed=jy.AudioMaterial(asset(config.parent/cfg["music"],"music"))
        audio=jy.AudioSegment(bed,span(0,min(total,bed.duration//1000)),volume=.44)
        audio.add_fade("0.35s","2s")
        script.add_segment(audio,"配乐")
    if cfg.get("ticks"):
        fx=jy.AudioMaterial(asset(config.parent/cfg["fx"],"click"))
        for a in cfg["ticks"]:
            script.add_segment(jy.AudioSegment(fx,span(a,min(a+fx.duration//1000,total)),volume=.32),"音效")
    script.save()
    draft=work/name/"draft_content.json"
    doc=load(draft)
    for t in doc["materials"]["texts"]:
        if t['id'] not in emphasis:
            continue
        body=json.loads(t['content'])
        style=body['styles'][0]
        body['styles']=[]
        pos=0
        for i,word in enumerate(emphasis[t["id"]]):
            if not word: continue
            end=pos+len(word)
            body["styles"].append(dict(style,range=[pos,end],bold=bool(i%2)))
            pos=end
        t['content']=json.dumps(body,ensure_ascii=False)
    for group in ["videos","audios"]:
        for m in doc["materials"][group]:
            target=Path(m["path"])
            assert target.is_file() and target.parent==media
            m["path"]=(root/"media"/target.name).as_posix()
    save(draft,doc)
    meta=work/name/"draft_meta_info.json"
    data=load(meta)
    data.update(draft_id=doc["id"],draft_name=name,tm_duration=total*1000)
    save(meta,data)
    shutil.copyfile(folder/"captions.srt",work/"captions.srt")
    (work/"交接说明.txt").write_text(
        f"解压到 {root}，确认 {root}\\media\\speech{source.suffix.lower()} 存在。\n退出剪映专业版，将 {name} 整个文件夹复制到设置中指定的草稿目录。"
        "\n保留 media 原位，若改用其他路径请在剪映内重连同名文件。\n口播、封面、字幕、姓名、简介、配乐和音效可分轨调整。"
        "\n请核对字幕字重、位置及音量。字幕已放在时间线上，无需重复导入 SRT。\n工作副本含未采用的对话，仅供内部剪辑使用。",
        encoding="utf-8-sig")
    with ZipFile(folder/"Windows-Jianying.zip","x",ZIP_STORED) as zipout:
        for item in work.rglob("*"):
            if item.is_file() and not item.name.startswith("."):
                zipout.write(item,item.relative_to(work))
    print(name,[(t['name'],len(t["segments"])) for t in doc["tracks"]])


if __name__=="__main__":
    p=ArgumentParser()
    for name in ["plan","config","folder"]: p.add_argument(name,type=Path)
    p.add_argument("win_root",type=PureWindowsPath)
    args=p.parse_args()
    bundle(args.plan.resolve(),args.config.resolve(),args.folder.resolve(),args.win_root)
