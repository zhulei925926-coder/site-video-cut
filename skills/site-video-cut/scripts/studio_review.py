"""Local, read-only review sheet. Text from the project is always escaped."""
from html import escape
import os
from pathlib import Path
from urllib.parse import quote

from studio_qc import clock


CHECKS = [
    ("内容", "先连续看完。对回原片的否定、数字、条件、最后一次更正和承诺，确认开头说的问题在结尾有回应。"),
    ("剪辑", "逐个复听剪点前后，查吞字、重复、气口和跳切。最长字幕、总览、署名、片尾用手机尺寸再看一遍。"),
    ("空间和质感", "先遮字幕看图能否说明台词，再核对原图和实际裁切。检查材质色调、空间尺度、杂线、浅色水印、出处与使用范围。"),
    ("声音", "耳机、手机各听一次，核对人声与口型、背景音乐是否清楚但不盖字，逐个听主响声与动作。波形对齐不能证明选对了音效。"),
    ("剪映", "记录系统、版本、字体和缺失素材。在目标机打开草稿，改字幕、换图、导出短段并核实原片规格。"),
]


def _spec(v):
    if not v:
        return "未能读取"
    mode="可变" if v["vfr"] else "恒定"
    return (f'{v["width"]} × {v["height"]} · {v["fps"]} fps（{mode}）· '
            f'{v["bit_depth"]} 位 · {v["color_primaries"] or "色彩未标记"} · {v["codec"]}')


def _evidence(q):
    yield "原片",_spec(q["source"])
    yield "观看版",_spec(q.get("actual"))
    if q["source"]["vfr"]:
        yield "帧率", "原片保留可变时间戳，观看版按标称帧率合成。"
    if q.get("signal"):
        data=q["signal"]
        yield "解码", f'{data["decoded_frames"]} 帧 · 近黑 {len(data["black_ms"])} 段 · 长静音 {len(data["silence_ms"])} 段'
        yield "声音", (f'{data["integrated_lufs"] if data["integrated_lufs"] is not None else "未测得"} LUFS · '
                     f'{data["true_peak_dbtp"] if data["true_peak_dbtp"] is not None else "未测得"} dBTP')
        if data.get("image_checks"):
            checks=data["image_checks"]
            yield "成片配图",f'已逐一抽比 {len(checks)} 个入点帧与对应的无字镜头，{sum(x["review"] for x in checks)} 处差异较大。'
    if q.get("mix"):
        d=q["mix"]
        hits=d.get("voice_samples",[])
        if hits:
            yield "原声抽比",f'{len(hits)} 处有效，最大偏移 {max(abs(x["offset_ms"]) for x in hits):g} ms。仅核对波形。'
        if d.get("music_gain_estimate") is not None:
            yield "配乐",f'设定倍率 {d["music_gain_target"]}，混音波形估计 {d["music_gain_estimate"]}。听感需复听。'
        if d.get("effects"):
            yield "音效",f'{len(d["effects"])} 处素材主峰与画面入点比较，最大偏差 {max(abs(x["offset_ms"]) for x in d["effects"]):g} ms。'
    if q.get("draft") and "matched_files" in q["draft"]:
        d=q["draft"]
        yield "剪映文件",f'{len(d["tracks"])} 轨 · {d["segments"]} 段 · {d["matched_files"]}/{d["media_count"]} 份媒体一致。{d["media_check"]}。'
    if q.get("counts"):
        c=q["counts"]
        yield "时间线",f'{c["keep"]} 段原声 · {c["cues"]} 条字幕 · {c["photos"]} 张配图 · {c["chapters"]} 条标题 · {c["effects"]} 处音效'


def _safe_md(value):
    # Never turn a review note or a source credit into an embedded resource.
    return escape(str(value)).replace("[","&#91;").replace("]","&#93;").replace("\n"," ")


def write_review(q, folder, movie):
    s=q["summary"]
    title=f'{q["client"]} / {q["project"]} · {q["style_id"]}'
    summary=f'{s["label"]}　{ s["blocked"] } 项阻断 · { s["review"] } 项待核'
    evidence=list(_evidence(q))
    disclaimer="仅供内部复核。机器检查不能代替看完整片、核实授权和剪映实机试片。"
    lines=["# "+_safe_md(title),"","**"+summary+"**","",disclaimer,"","## 需要处理的时间点",""]
    cards=[]
    def row(level,at,category,detail,filter_key):
        time=clock(at)
        lines.append(f"- {time}　**{_safe_md(category)}**　{_safe_md(detail)}")
        cards.append(f'<button class="{level}" data-group="{filter_key}" data-ms="{int(at or 0)}">'
                     f'<time>{time}</time><span><b>{escape(category)}</b>{escape(detail)}</span></button>')
    for i in q["issues"]:
        level=i["level"]
        tag="阻断" if level=="block" else "待核"
        row(level,i["at_ms"],tag+" · "+i["item"],i["detail"],"issues")
    if not q["issues"]:
        lines.append("未触发自动警报。仍需审片。")
    lines+=["","## 实测记录",""]+[f"- **{k}**　{_safe_md(v)}" for k,v in evidence]
    lines+=["","## 审片师复核",""]+[f"- [ ] **{k}**　{v}" for k,v in CHECKS]
    lines+=["","## 按镜头回看",""]
    for shot in q["shots"]:
        details=" · ".join(filter(None,(shot["name"],shot["words"],shot["sound"])))
        key="cuts" if shot["kind"]=="剪点" else "shots"
        row("shot",shot["at_ms"],shot["kind"]+" · 至 "+clock(shot["end_ms"]),details,key)
    direction=list(q["direction"].items())
    if direction:
        lines+=["","## 本次风格标准",""]+[f"- **{_safe_md(k)}**　{_safe_md(v)}" for k,v in direction]
    (folder/s["report"]).write_text("\n".join(lines)+"\n",encoding="utf-8-sig")
    def dl(pairs):
        return "".join("<dt>"+escape(k)+"</dt><dd>"+escape(v)+"</dd>" for k,v in pairs)
    href=quote(Path(os.path.relpath(movie,folder)).as_posix(),safe="/")
    page=f"""<!doctype html><html lang="zh-CN"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'; script-src 'unsafe-inline'; media-src 'self' file:">
<title>交付自检 · {escape(title)}</title>
<style>
*{{box-sizing:border-box}}body{{background:#f7f5f0;color:#20312d;font:15px/1.62 system-ui,'Microsoft YaHei',sans-serif;margin:0 auto;padding:20px 4vw;max-width:1420px}}
header{{display:flex;align-items:center;justify-content:space-between;flex-wrap:wrap;gap:8px;border-bottom:1px solid #cfcaba;padding:0 0 16px;margin-bottom:22px}}
h1{{font:600 25px 'Songti SC',serif;margin:0}}small,time{{font:13px ui-monospace,monospace}}header strong{{color:{"#9b3025" if s["blocked"] else "#8a5510"}}}
main{{display:grid;grid-template-columns:minmax(300px,39%) 1fr;gap:4vw}}aside{{position:sticky;top:12px;align-self:start}}
video{{display:block;background:#18201e;width:100%;height:min(64vh,740px);border-radius:7px}}p,dd{{margin:6px 0;color:#475850}}a{{color:#215a4e}}
details{{padding:12px 0;border-bottom:1px solid #d4d1c9}}summary,button{{cursor:pointer}}summary,dt{{font-weight:bold}}dt{{margin-top:9px}}
nav{{display:flex;gap:6px;position:sticky;top:0;background:#f7f5f0;padding:8px 0;z-index:1;flex-wrap:wrap}}
button{{font:inherit;color:inherit;border:0;background:none}}nav button{{border:1px solid #cbcbbf;border-radius:25px;padding:5px 15px}}
nav button.active{{background:#1e4f43;color:white;border-color:transparent}}article button{{display:grid;grid-template-columns:96px auto;align-items:start;text-align:left;width:100%;border-bottom:1px solid #dedbd2;padding:15px 8px;overflow-wrap:anywhere}}
article button[hidden]{{display:none}}article button:hover,article button.active{{background:#e9e8dd}}b{{display:block;margin-bottom:3px}}time{{padding-top:6px;color:#59655f}}.block b{{color:#a32f20}}.review b{{color:#8e541a}}
@media(max-width:760px){{main{{display:block}}aside{{position:static}}video{{height:45vh}}header{{margin-bottom:10px}}body{{padding:14px}}article button{{grid-template-columns:87px auto}}}}
</style>
<header><div><small>内部审片　/　{clock(q['duration_ms'])}　/　v{q['version']}</small><h1>{escape(title)}</h1></div><strong>{summary}</strong></header>
<main><aside><video controls preload="metadata" playsinline src="{href}"></video>
<p id="hint">点右侧条目，从该处前半秒回看。若浏览器不支持该编码，用本机播放器按时间码核对。</p>
<small><a href="{href}">打开原观看版</a>　·　<a href="{quote(s['report'])}">文字报告</a></small></aside>
<section><dl>{dl(evidence)}</dl><details><summary>审片师复核要求</summary><dl>{dl(CHECKS)}</dl></details>
<details><summary>本次风格标准</summary><dl>{dl(direction)}</dl></details>
<p>{disclaimer}</p><nav><button class="active" data-show="all">全部</button><button data-show="issues">问题</button>
<button data-show="shots">配图与文字</button><button data-show="cuts">剪点</button></nav><article>{''.join(cards)}</article></section></main>
<script>
const v=document.querySelector('video'), rows=[...document.querySelectorAll('article button')], tabs=[...document.querySelectorAll('nav button')];
for(const t of tabs){{const group=t.dataset.show, n=rows.filter(r=>group==='all'||r.dataset.group===group).length;
t.append(' '+n);t.disabled=!n;t.onclick=()=>{{tabs.forEach(b=>b.classList.toggle('active',b===t));rows.forEach(r=>r.hidden=group!=='all'&&r.dataset.group!==group)}}}}
for(const r of rows)r.onclick=()=>{{rows.forEach(b=>b.classList.toggle('active',b===r));v.currentTime=Math.max(0,+r.dataset.ms/1000-.5);
v.play().catch(()=>{{document.querySelector('#hint').textContent='请在本机播放器跳至 '+r.querySelector('time').textContent+' 核对。'}});if(innerWidth<761)v.scrollIntoView()}}
</script></html>"""
    (folder/s["page"]).write_text(page,encoding="utf-8")
