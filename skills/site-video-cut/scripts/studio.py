"""Portable entry point. Requires an explicit customer root, never a remembered account."""
import argparse
from contextlib import redirect_stdout
from datetime import datetime
from fractions import Fraction
from importlib import import_module
from importlib.metadata import version
import json
import io
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import uuid
from zipfile import ZipFile, ZIP_DEFLATED, BadZipFile

from studio_config import (VERSION,TEMPLATES,catalog,init_client,load,match,profile,
                           require,safe_child,save,text,token,local_file)
from studio_plan import compile_plan,project_dir,read_project,project_source,probe_video,summary


def report(obj):
    print(json.dumps(obj, ensure_ascii=False,indent=2,default=str))


def doctor():
    packages = {}
    require(sys.version_info >= (3,9),"请使用 Python 3.9 或更高版本")
    for pkg, module in [("imageio-ffmpeg","imageio_ffmpeg"),("pymediainfo","pymediainfo"),
                        ("pyJianYingDraft","pyJianYingDraft"),("Pillow","PIL.Image"),("numpy","numpy")]:
        import_module(module)
        packages[pkg] = version(pkg)
    import imageio_ffmpeg
    from pymediainfo import MediaInfo
    require(MediaInfo.can_parse(),"无法加载 MediaInfo 库")
    ff=imageio_ffmpeg.get_ffmpeg_exe()
    for option,required in [("-filters",["ass","overlay","zoompan","scale","format","blackframe","ebur128","silencedetect","alimiter","select","fps"]),
                            ("-encoders",["libx264","aac","pcm_s24le"]), ("-bsfs",["h264_metadata"])]:
        available=subprocess.check_output([ff,"-hide_banner",option],stderr=subprocess.STDOUT).decode("utf-8","replace").split()
        require(set(required)<=set(available),f"FFmpeg 缺少组件 {set(required)-set(available)}")
    return dict(version=VERSION,system=sys.platform,python=sys.version.split()[0],
                packages=packages,ffmpeg=imageio_ffmpeg.get_ffmpeg_version(),status="本地依赖通过。剪映与宿主的调用需另测")


def create_project(base,c,pid,source,sid):
    d=project_dir(base,c,pid)
    sid=token(sid or c["default_style"])
    profile(base,c,sid)
    source=source.expanduser().resolve(strict=True)
    require(source.is_file() and source.suffix.lower() in (".mp4",".mov",".m4v"),
            "请指定本地口播原片，不要使用降分辨率或降帧的代理文件")
    if base in source.parents:
        require(source.is_relative_to(base/c["id"]),"不能从其他客户目录导入素材")
    d.parent.mkdir(exist_ok=True)
    require(not d.exists(),"该项目已存在，请改用新编号")
    tpl=load(TEMPLATES/"project.json")
    tpl.update(client=c["id"], project=pid, style_id=sid, source="speech"+source.suffix.lower())
    with tempfile.TemporaryDirectory(dir=d.parent) as temp:
        stage=Path(temp)/pid
        (stage/"media").mkdir(parents=True)
        shutil.copyfile(source,stage/"media"/tpl["source"])
        _, tpl["source_spec"] = project_source(stage,tpl)
        save(stage/"project.json",tpl)
        stage.rename(d)
    return {"project":d/"project.json","style_id":sid,"video":tpl["source_spec"],
            "next":"核对原片规格后填写 keep、字幕及分镜。scan 可生成静音初筛建议"}


def export_styles(base, c):
    """Private transfer only. Include referenced customer audio, never past edits."""
    home=base/c["id"]
    styles=safe_child(home,"styles")
    assets=safe_child(home,"assets")
    files={local_file(home,"client.json")}
    ids={p.stem for p in styles.glob("*.json")} | {c["default_style"]}
    for sid in sorted(ids):
        data=profile(base,c,sid)
        files.add(local_file(styles, sid+".json"))
        if data["music"]:
            files.add(local_file(assets,data["music"]))
        for sound in data["sounds"].values():
            files.add(local_file(assets,sound["file"]))
    dest=safe_child(home,"exports")
    dest.mkdir(exist_ok=True)
    filename=f'{c["id"]}-private-styles-{datetime.now():%Y%m%d-%H%M%S}-{uuid.uuid4().hex[:6]}.zip'
    with tempfile.TemporaryDirectory(dir=dest) as tmp:
        stage=Path(tmp)/filename
        with ZipFile(stage,"x",ZIP_DEFLATED,strict_timestamps=False) as out:
            for path in sorted(files):
                out.write(path,path.relative_to(base).as_posix())
        with ZipFile(stage) as check:
            require(check.testzip() is None and len(check.namelist())==len(files),"私有档案包校验失败")
        stage.rename(dest/filename)
    return {"private":dest/filename,"styles":sorted(ids),"files":len(files),
            "note":"含客户身份、风格和引用的音频，只供内部使用。请单独解压到新客户根目录"}


def master(m, temp):
    """Decode each take independently and losslessly remux the chosen ranges.

    Seeking through discontinuous HEVC GOPs with one decoder can reuse stale
    reference pictures. A fresh decoder per cut avoids that. Round cumulative
    time so fractional frame periods never accumulate a frame per cut.
    """
    from imageio_ffmpeg import get_ffmpeg_exe
    ff=get_ffmpeg_exe()
    temp = Path(temp).resolve(strict=True)
    def run(*args):
        subprocess.run([ff,"-hide_banner","-nostdin","-v","error","-xerror","-n",*map(str,args)],cwd=temp,check=True)
    spec = m["video"]
    fps = Fraction(spec["fps"])
    # x264 can omit the default limited-range flag when no other colour
    # tags exist. Explicitly preserve it for range-only camera material.
    flags = (["-bsf:v","h264_metadata=video_full_range_flag=0"]
             if spec["range"]=="tv" and not spec["color_primaries"] else [])
    movie=temp/"master.mov"
    with tempfile.TemporaryDirectory(dir=temp) as scratch:
        elapsed = cursor = 0
        shots, voice = [], []
        from pymediainfo import MediaInfo
        for i,(a,b) in enumerate(m["keep"]):
            elapsed += b-a
            end = round(elapsed * fps / 1000)
            count, seconds = end-cursor, (b-a)/1000
            require(count > 0, f"第 {i+1} 段不足一帧，请调整剪点")
            cursor = end
            clip, pcm = f"v{i}.mov", f"a{i}.wav"
            run("-ss",a/1000,"-threads",4,"-i",m["source"],"-map","0:v:0","-map_metadata",-1,
                "-vf",f"trim=duration={seconds:.3f},setpts=PTS-STARTPTS,fps={fps}:start_time=0,"
                      f"tpad=stop_mode=clone:stop=2,trim=end_frame={count},setpts=N,setsar=1",
                "-r",fps,"-fps_mode","cfr","-c:v","libx264","-threads",4,"-preset","ultrafast",
                "-g",max(1,round(fps)), "-qp",0,*flags,Path(scratch)/clip,
                "-map","0:a:0","-map_metadata",-1,"-af",f"aresample=48000,apad,atrim=duration={seconds:.3f},"
                f"afade=t=in:d=0.006,afade=t=out:st={seconds-.006:.6f}:d=0.006",
                "-c:a","pcm_s24le",Path(scratch)/pcm)
            tracks = MediaInfo.parse(str(Path(scratch)/clip)).video_tracks
            require(tracks and int(tracks[0].frame_count or 0)==count, f"第 {i+1} 段的帧数有误")
            shots.append(f"file '{clip}'\nduration {float(count/fps):.9f}\n")
            voice.append(f"file '{pcm}'\nduration {seconds:.3f}\n")
        cuts, speech = Path(scratch)/"cuts.txt", Path(scratch)/"voice.txt"
        cuts.write_text("".join(shots),encoding="utf-8")
        speech.write_text("".join(voice),encoding="utf-8")
        run("-f","concat","-auto_convert",0,"-i",cuts,"-f","concat","-i",speech,
            "-map","0:v:0","-map","1:a:0","-map_metadata",-1,"-c","copy",movie)
    _verify_video(movie,m)
    return str(movie)


def _verify_video(movie, m):
    spec=m["video"]
    actual=probe_video(movie)
    for key in ("width","height","fps","bit_depth","color_primaries","transfer","matrix","range"):
        if spec[key] != "":
            require(actual[key]==spec[key],
                    f"导出规格变化 {key} 应为 {spec[key]}，实际 {actual[key]}。已停止交付")
    require(not actual["rotation"] and not actual["vfr"],"导出方向或时间基准有误")
    return actual


def validate_result(m,out):
    from pymediainfo import MediaInfo
    from imageio_ffmpeg import get_ffmpeg_exe
    movie=out/"mix.mp4"
    actual=_verify_video(movie,m)
    info=MediaInfo.parse(str(movie))
    v=info.video_tracks[0]
    require(int(v.frame_count)==round(m["duration"] * Fraction(m["video"]["fps"]) / 1000) and
            abs(int(info.audio_tracks[0].duration)-m["duration"])<=38, "成片尺寸、帧数或音频时长有误")
    subprocess.run([get_ffmpeg_exe(),"-v","error","-xerror","-i",str(movie),"-f","null","-"],check=True)
    return actual


def _settings(base,c,project):
    plan=read_project(base,c,project)
    return dict(version=VERSION,client=c,style=profile(base,c,plan["style_id"]),plan=plan)


def audit(base,c,args):
    """Never combine an old render with another client's or a changed timeline."""
    from studio_qc import inspect_delivery,finish
    parent=safe_child(safe_child(base/c["id"],"outputs"),token(args.project))
    run=token(args.run)
    require(run.startswith(("render-","blocked-")), "请用本片 render- 或 blocked- 开头的目录名")
    out=safe_child(parent,run)
    settings=load(local_file(out,"settings.json"))
    report=load(local_file(out,"report.json"))
    current=_settings(base,c,args.project)
    require(all(report[k]==v for k,v in (("client",c["id"]),("project",args.project),
            ("style_id",current["plan"]["style_id"]))) and settings["plan"]==current["plan"] and
            settings["style"]==current["style"] and
            all(settings["client"][k]==c[k] for k in ("name","id","byline")),
            "输出快照与当前项目、身份或所用风格不符，请在独立目录恢复当期版本后复核")
    m=compile_plan(base,c,args.project)
    result=inspect_delivery(m,out,report.get("draft",{}),direction=settings["style"]["direction"])
    original=(report.get("output_video") or {}).get("sha256")
    if original and result.get("actual") and result["actual"]["sha256"]!=original:
        result["issues"].append(dict(level="block",item="成片版本",detail="当前 MP4 与当次输出文件不同，请找回原版或核实返修版本。",at_ms=None))
    target=out/("audit-"+datetime.now().strftime("%Y%m%d-%H%M%S")+"-"+uuid.uuid4().hex[:6])
    target.mkdir()
    return dict(output=target,run=run,qc=finish(result,target,out/"mix.mp4"))


def output(base,c,args):
    snapshot=_settings(base,c,args.project)
    m=compile_plan(base,c,args.project)
    metrics=summary(m)
    if args.action in ("check","preview"):
        from studio_qc import editorial
        metrics["preflight"]=editorial(m)["issues"]
    if args.action=="check":
        return metrics
    if args.action=="render":
        require(not m["rights_pending"],f"请先核实配图使用范围 {m['rights_pending']}")
        from studio_draft import _windows_root
        drive=base.drive if sys.platform=="win32" and len(base.drive)==2 else "D:"
        root=_windows_root(args.win_root or f"{drive}/SiteCut/{m['client']}/{m['project']}").as_posix()
        if args.draft_root is not None:
            from import_jianying import local, place
            require(args.draft_root.is_absolute(), "请指定本机剪映设置里的草稿目录完整路径")
            draft_root = local(args.draft_root)
            require(draft_root.is_dir() and not draft_root.is_relative_to(base)
                    and not draft_root.is_relative_to(Path(__file__).resolve().parents[1]),
                    "请选择工作区之外已有的本机剪映草稿目录")
    parent = safe_child(safe_child(base/c["id"],"outputs"),m["project"])
    parent.mkdir(exist_ok=True,parents=True)
    run_id=args.action+"-"+datetime.now().strftime("%Y%m%d-%H%M%S")+"-"+uuid.uuid4().hex[:6]
    end=parent/run_id
    with tempfile.TemporaryDirectory(dir=parent) as tmp:
        stage=Path(tmp)/"out"
        stage.mkdir()
        if args.action=="preview":
            from studio_preview import write_preview
            write_preview(m,c,profile(base,c,m["style_id"]),stage/"分镜预览.html")
        else:
            from studio_render import render
            from studio_draft import bundle
            m["master"]=master(m,Path(tmp))
            render(m,stage)
            from studio_qc import inspect_delivery,finish
            metrics["draft"]=bundle(m,stage,root)
            result=inspect_delivery(m,stage,metrics["draft"],fresh=True,direction=snapshot["style"]["direction"])
            if snapshot!=_settings(base,match(base,"@"+c["id"]),args.project):
                result["issues"].append(dict(level="block",item="版本变化",detail="导出期间项目或风格发生变更，请核对版本。",at_ms=None))
            metrics["output_video"]=result.get("actual")
            metrics["qc"]=finish(result,stage,stage/"mix.mp4")
            if metrics["qc"]["blocked"]:
                end=parent/run_id.replace("render-","blocked-",1)
        save(stage/"report.json",metrics)
        save(stage/"settings.json",snapshot)
        stage.rename(end)
    metrics["output"]=end
    if metrics.get("qc",{}).get("blocked"):
        metrics["stop"]="自检未通过，文件仅供排查，已禁止自动写入剪映。请查看交付自检.md"
        return metrics
    if args.action == "render" and args.draft_root is not None:
        # Keep a valid render and package even if writing to Jianying fails.
        try:
            metrics["local_draft"] = place(end / metrics["draft"]["zip"], draft_root)
        except (BadZipFile, OSError, ValueError, KeyError, TypeError, AttributeError, RuntimeError) as exc:
            raise RuntimeError(f"已保留成片和交接包 {end}。本地草稿写入未通过，请单独重试导入。{exc}") from exc
    return metrics


def main(argv=None):
    cmd=argparse.ArgumentParser(description="客户管理、分镜预览和竖屏口播交付")
    cmd.add_argument("--root",type=Path,help="客户根目录，独立于技能安装位置")
    sub=cmd.add_subparsers(dest="action",required=True)
    sub.add_parser("doctor")
    sub.add_parser("list")
    p=sub.add_parser("init")
    p.add_argument("id"); p.add_argument("name"); p.add_argument("--bio",default="")
    for mode in ("show","styles","export-styles","copy-style","set-default","new","scan","check","preview","render","audit"):
        p=sub.add_parser(mode)
        p.add_argument("client",help="客户代号或唯一显示名")
        if mode in ("show","copy-style","new"):
            p.add_argument("--style")
        if mode in ("copy-style","set-default"):
            p.add_argument("target")
        if mode=="copy-style":
            p.add_argument("--title",required=True)
        if mode in ("new","scan","check","preview","render","audit"):
            p.add_argument("project")
        if mode=="new":
            p.add_argument("source",type=Path)
        if mode=="audit":
            p.add_argument("--run",required=True,help="项目输出中的 render- 或 blocked- 目录名")
        if mode=="render":
            p.add_argument("--win-root")
            p.add_argument("--draft-root", type=Path,
                           help="同时写入本机剪映设置中已核实的草稿目录。请先退出剪映")
    args=cmd.parse_args(argv)
    mode=args.action
    if mode=="doctor":
        return doctor()
    if args.root is None:
        cmd.error("请在命令名前指定 --root 客户根目录")
    base=args.root.expanduser().resolve()
    skill=Path(__file__).resolve().parents[1]
    require(not base.is_relative_to(skill),"客户目录不能位于技能包内")
    if mode=="list":
        return catalog(base)
    if mode=="init":
        return init_client(base,args.id,args.name,args.bio)
    c=match(base,args.client)
    home=base/c["id"]
    if mode=="audit":
        return audit(base,c,args)
    if mode=="export-styles":
        return export_styles(base,c)
    if mode=="styles":
        rows=[]
        for path in sorted(safe_child(home,"styles").glob("*.json")):
            sid=path.stem
            item={"id":sid,"default":sid==c["default_style"]}
            try:
                item["title"]=profile(base,c,sid)["title"]
            except (ValueError,KeyError,OSError,TypeError,AttributeError) as e:
                item["error"]=str(e)
            rows.append(item)
        return rows
    if mode=="show":
        return {"client":c,"style_id":args.style or c["default_style"],"style":profile(base,c,args.style)}
    if mode=="copy-style":
        target=token(args.target)
        data=profile(base,c,args.style)
        data["title"]=text(args.title)
        save(home/"styles"/(target+".json"),data)
        return {"created":target,"default":c["default_style"]}
    if mode=="set-default":
        profile(base,c,args.target)
        c["default_style"]=args.target
        save(home/"client.json",c,True)
        return c
    if mode=="new":
        return create_project(base,c,args.project,args.source,args.style)
    if mode=="scan":
        from cut import scan
        d=project_dir(base,c,args.project)
        src,spec=project_source(d,read_project(base,c,args.project))
        with tempfile.TemporaryDirectory() as tmp:
            tmpfile=Path(tmp)/"scan.json"
            with redirect_stdout(io.StringIO()):
                scan(Path(src),tmpfile,-38,.85,.18)
            details=load(tmpfile)
        return {"duration":spec["duration_ms"],"video":spec,"suggested_keep":details["keep"],"note":"仅为初筛，不会改写项目"}
    return output(base,c,args)


if __name__=="__main__":
    for port in (sys.stdout,sys.stderr):
        if hasattr(port,"reconfigure"):
            port.reconfigure(encoding="utf-8")
    try:
        result=main()
        report(result)
        if isinstance(result,dict) and result.get("qc",{}).get("blocked"):
            sys.exit(2)
    except (ValueError,KeyError,OSError,TypeError,AttributeError,IndexError,RuntimeError,subprocess.CalledProcessError,ImportError) as e:
        print(f"操作停止。{e}",file=sys.stderr)
        sys.exit(1)
