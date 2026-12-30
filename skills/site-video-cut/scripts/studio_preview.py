"""Portable client review sheet. Embeds only small whole-image previews."""
import base64
import io
import re
from fractions import Fraction
from html import escape
from pathlib import Path
from urllib.parse import urlsplit

from PIL import Image, ImageOps


def _time(ms):
    return f"{ms // 60000:02}:{ms // 1000 % 60:02}.{ms % 1000:03}"


def _period(item):
    return f'<time>{_time(item["start"])} – {_time(item["end"])}</time>'


def _thumb(path):
    with Image.open(path) as source:
        source.thumbnail((920, 920), Image.Resampling.LANCZOS)
        pic = ImageOps.exif_transpose(source).convert("RGB")
        buf = io.BytesIO()
        pic.save(buf, "JPEG", quality=85, optimize=True)
    return "data:image/jpeg;base64," + base64.b64encode(buf.getvalue()).decode("ascii")


def _source(text):
    # Source links are for explicit navigation only. No remote image or asset loads.
    try:
        url = urlsplit(text)
        if url.scheme in ("http", "https") and url.hostname and not url.username:
            return (f'<a href="{escape(text)}" rel="noreferrer noopener" target="_blank" '
                    f'title="{escape(text)}">图源 · {escape(url.hostname)} ↗</a>')
    except ValueError:
        pass
    return "图源 · " + escape(text)


def _speech(raw):
    return "".join(f"<strong>{escape(s)}</strong>" if i % 2 else escape(s)
                   for i, s in enumerate(raw.split("*")))


def _lines(photo, cues):
    # Exclude the few milliseconds by which a cut may straddle its adjacent cue.
    hits = [(min(photo["end"], c["end"]) - max(photo["start"], c["start"]), c)
            for c in cues if c["start"] < photo["end"] and c["end"] > photo["start"]]
    if not hits:
        return '<span class="muted">这段没有口播字幕</span>'
    lines = [c for overlap, c in hits if overlap >= 33] or [max(hits, key=lambda hit: hit[0])[1]]
    return "　".join(_speech(c["text"]) for c in lines)


def _shot(photo, no, m, fx):
    tag = photo["tag"] or ("全屏配图" if photo["height"] == 1920 else "配图")
    status = '<span class="alert">使用范围待核</span>' if photo["id"] in m["rights_pending"] else ""
    sound = "无单独音效"
    if fx:
        sound = f'{escape(fx.get("label") or fx["code"])} · {_time(fx["start"])} 起'
    label = f'{no:02}　{escape(tag)}　{escape(photo.get("photo_label", ""))}'
    return f"""<article id="shot-{no}" data-fx="{int(bool(fx))}" data-pending="{int(bool(status))}">
<button class="picture" aria-label="放大 {label}"><img loading="lazy" alt="{label}" src="{_thumb(photo['path'])}"></button>
<div class="copy"><div class="row">{_period(photo)}{status}</div>
<h3>{label}</h3><p>{_lines(photo, m['cues'])}</p>
<footer><span>{sound}</span>{_source(photo['credit'])}</footer></div></article>"""


def _notes(m):
    notes = []
    for note in m["review"]:
        match = re.match(r"(\d+):(\d{2})", note)
        jump = ""
        if match:
            t = (int(match[1]) * 60 + int(match[2])) * 1000
            # Review notes are usually second-precision. Prefer a phrase beginning
            # within that second over the tail of the preceding sentence.
            i = next((i for i, c in enumerate(m["cues"]) if t <= c["start"] < t + 1000), None)
            if i is None:
                i = next((i for i, c in enumerate(m["cues"]) if c["start"] <= t < c["end"]), None)
            if i is not None:
                jump = f'<a href="#cue-{i}">看口播 ↗</a>'
        notes.append(f"<li><span>{escape(note)}</span>{jump}</li>")
    for i, p in enumerate(m["photos"], 1):
        if p["id"] in m["rights_pending"]:
            notes.append(f'<li><span>核对第 {i:02} 张照片的使用范围　{escape(p["tag"])}</span>'
                         f'<a href="#shot-{i}">看配图 ↗</a></li>')
    return '<ul class="notes">' + "".join(notes) + "</ul>" if notes else "<p>当前未记录待核项。</p>"


def _style(m, style):
    v = m["style"]
    source = m["video"]
    rate = Fraction(source["fps"])
    spec = f'{source["width"]} × {source["height"]} · {rate} 帧/秒'
    if source["vfr"]:
        spec += "（原片为可变帧率，显示标称值）"
    identity = " · ".join(filter(None, (m["name"], m["byline"]))) or "不展示"
    emphasis = {"bold": "重点加粗", "color": "重点着色", "none": "无重点标记"}[v["emphasis"]]
    items = [
        ("源片规格", spec),
        ("出镜署名", identity),
        ("封面文字", "　".join(m["cover"]) or "使用首帧"),
        ("字幕", f'{v["font"]} · 版式字号 {v["caption_size"]} · {emphasis}'),
        ("配图标识", v["photo_label"] or "不展示"),
        ("声音", (f'配乐音量 {v["music_volume"]:.0%}' if m["music"] else "无配乐")
         + f' · {len(m["effects"])} 处音效'),
    ]
    info = "".join(f"<dt>{label}</dt><dd>{escape(value)}</dd>" for label, value in items)
    rules = "".join(f"<dt>{escape(key)}</dt><dd>{escape(str(value))}</dd>"
                    for key, value in style["direction"].items())
    cue = next((c for c in m["cues"] if "*" in c["text"]), next(iter(m["cues"]), None))
    sample = ""
    if cue or m["name"] or m["byline"]:
        sample = (f'<div class="sample {v["emphasis"]}" style="--accent:{v["accent"]};color:{v["text_color"]}">'
                  f'<b>{escape(m["name"])}</b> {escape(m["byline"])}'
                  f'<p>{_speech(cue["text"]) if cue else ""}</p></div>')
    return (f'<h2>{escape(style["title"])}</h2>{sample}<dl>{info}</dl>'
            + (f"<h2>客户剪辑偏好</h2><dl>{rules}</dl>" if rules else ""))


def write_preview(m: dict, client: dict, style: dict, dest: Path):
    """Write an offline HTML file, refusing to replace a previous version."""
    photos, cues, chapters = m["photos"], m["cues"], m["chapters"]
    fx = {item["id"]: item for item in m["effects"]}
    cards = "".join(_shot(p, i, m, fx.get(p["id"])) for i, p in enumerate(photos, 1))
    pending = len(m["review"]) + len(m["rights_pending"])
    title = "　".join(m["cover"]) or style["title"]
    links = (("board", f"配图分镜 {len(photos)}"), ("words", f"口播与章节 {len(cues)}"),
             ("review", f"待核项 {pending}"), ("style", "客户风格"))
    nav = "".join(f'<a href="#{key}">{label}</a>' for key, label in links)
    def fx_title(event):
        sound = fx.get(event.get("id"))
        if not sound:
            return ""
        return f'<span class="muted">{escape(sound.get("label") or sound["code"])} · {_time(sound["start"])} 起</span>'
    overview = f'<div class="row">清单总览 {_period(m["card"])}{fx_title(m["card"])}</div>' if m["card"] else ""
    chapter_list = ""
    for chapter in chapters:
        label = escape(chapter["title"])
        index = next((i for i, c in enumerate(cues)
                      if c["start"] < chapter["end"] and c["end"] > chapter["start"]), None)
        if index is not None:
            label = f'<a href="#cue-{index}">{label} ↓</a>'
        chapter_list += f'<li>{_period(chapter)}<b>{label}</b>{fx_title(chapter)}</li>'
    dialogue = "".join(f'<li id="cue-{i}">{_period(c)}<span>{_speech(c["text"])}</span></li>'
                       for i, c in enumerate(cues))
    if not cards:
        cards = '<p>本片未安排配图。可在「口播与章节」中核对台词。</p>'
    doc = f"""<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; img-src data:; style-src 'unsafe-inline'; script-src 'unsafe-inline'; base-uri 'none'; form-action 'none'">
<title>{escape(client["name"])} · {escape(title)}</title><style>{_CSS}</style></head>
<body><main><header><div class="row"><b>客户风格与单片分镜</b><span>{escape(client["name"])}　/　{escape(m["project"])}</span></div>
<h1>{escape(title)}</h1><div class="row"><span>片长 <time>{_time(m["duration"])}</time>　·　{len(chapters)} 个章节</span>
<a href="#review">{"查看 " + str(pending) + " 项待核内容 ↗" if pending else "暂无待核项"}</a></div></header>
<nav aria-label="内容切换">{nav}</nav>
<section id="board"><div class="row tools"><span>缩略图展示完整原图，成片的竖屏裁切可能不同。</span>
<div class="filter" {'' if photos else 'hidden'}><input type="search" aria-label="搜索分镜" placeholder="搜口播、标题或时间">
<select aria-label="筛选配图"><option value="all">全部配图</option><option value="pending">使用范围待核</option>
<option value="fx">有配图音效</option></select></div></div><div class="grid">{cards}</div>
<p id="empty" hidden>没有符合条件的配图，请更改筛选条件。</p></section>
<section id="words"><h2>章节与口播</h2>{overview}<ul>{chapter_list}</ul>
<h2>逐句字幕</h2><ul>{dialogue}</ul>{'' if dialogue else '<p>本片未设置字幕。</p>'}</section>
<section id="review"><h2>交付前待核</h2>{_notes(m)}</section>
<section id="style">{_style(m,style)}</section>
<dialog aria-label="配图放大预览"><button autofocus>关闭 ×</button><img alt=""></dialog>
</main><script>{_JS}</script></body></html>"""
    with Path(dest).open("x", encoding="utf-8") as file:
        file.write(doc)


_CSS = """
*{box-sizing:border-box}
:root{--paper:#f6f5f0;--ink:#192d29;--muted:#596864;--line:#d8ddd6;--link:#17644e}
body{margin:0;background:var(--paper);color:var(--ink);font:16px/1.65 -apple-system,"PingFang SC","Microsoft YaHei",sans-serif;overflow-wrap:anywhere}
main{width:min(1240px,92%);margin:auto;padding-bottom:8vh}
a{color:var(--link);text-decoration:none}a:hover{text-decoration:underline}
button,input,select{font:inherit;color:inherit}button,select{cursor:pointer}
[hidden]{display:none!important}button:focus-visible,a:focus-visible{outline:3px solid #b66e1c;outline-offset:3px}
.row,footer,.filter{display:flex;justify-content:space-between;align-items:center;gap:8px;flex-wrap:wrap}
header{padding:32px 0 22px}header .row,.tools,footer,.muted{color:var(--muted);font-size:14px}
header b{font-weight:600;letter-spacing:.12em}
h1,h2{font-family:"Songti SC","STSong","SimSun",serif}
h1{font-size:clamp(27px,4vw,52px);line-height:1.3;margin:25px 0 18px;text-wrap:balance}
h2{margin:32px 0 16px;font-size:26px}h3{font-size:20px;margin:9px 0 5px;line-height:1.5}
time{font:14px/1.6 ui-monospace,"SFMono-Regular",Consolas,monospace;white-space:nowrap;font-variant-numeric:tabular-nums}
nav{position:sticky;top:0;z-index:2;display:flex;gap:clamp(15px,4vw,48px);background:var(--paper);border-block:1px solid var(--line);overflow:auto;scrollbar-width:thin}
nav a{color:var(--muted);white-space:nowrap;padding:14px 0 11px;border-bottom:3px solid transparent;font-size:15px}
nav a[aria-current]{color:var(--ink);font-weight:650;border-color:var(--link)}
nav a:hover{text-decoration:none;color:var(--link)}
section,article,li{scroll-margin-top:72px}
section:not(#board){max-width:860px;margin:auto}
.tools{margin:20px 0}.filter{gap:6px}
input,select{background:white;border:1px solid var(--line);border-radius:6px;padding:8px 10px;max-width:100%}
input{width:190px}select{width:145px}
.grid{display:grid;gap:22px;grid-template-columns:repeat(3,minmax(0,1fr))}
article{display:flex;flex-direction:column;background:#fff;border:1px solid #e0e2db;border-radius:9px;overflow:hidden}
.picture{width:100%;padding:0;border:0;background:#e9e9e3;cursor:zoom-in}
.picture:focus-visible{outline-offset:-4px}
.picture img{display:block;width:100%;height:clamp(265px,26vw,332px);object-fit:contain}
.copy{display:flex;flex-direction:column;padding:18px 20px;flex:1}
.copy time{color:var(--link);font-size:13px}.alert{color:#983b13;font-size:13px;font-weight:600}
.copy p{margin:0 0 22px;color:#44514d}.copy strong,li strong{color:var(--ink);font-weight:650}
footer{border-top:1px solid #eef0ed;padding-top:13px;font-size:13px;margin-top:auto}
ul,dl{padding:0;margin:0 0 32px}li{display:flex;gap:22px;border-bottom:1px solid var(--line);padding:13px 0;align-items:baseline}
li time,dt{color:var(--muted)}.notes li{justify-content:space-between;gap:12px}.notes a{flex:none}
li:target,article:target{outline:2px solid #52937b;outline-offset:4px;background:#f5fbf6}
dl{display:grid;grid-template-columns:140px 1fr}dd,dt{margin:0;padding:13px 0;border-bottom:1px solid var(--line)}
.sample{padding:24px;background:#22312e;border-radius:9px;font-size:14px;text-shadow:0 1px 3px #111}
.sample b{color:var(--accent);font-size:20px;border-left:3px solid;padding-left:12px;margin-right:8px}
.sample b:empty,.sample p:empty{display:none}.sample p{text-align:center;font-size:22px;margin:20px 0 2px}
.sample.color strong{color:var(--accent);font-weight:inherit}.sample.none strong{font-weight:inherit}
dialog{border:none;padding:0;background:#15231f;max-width:96vw;max-height:96vh;border-radius:8px}
dialog::backdrop{background:#0a1511db}dialog img{display:block;max-width:94vw;max-height:88vh;object-fit:contain}
dialog button{position:absolute;top:10px;right:10px;padding:6px 15px;border-radius:24px;border:none;color:white;background:#122520d9}
@media(max-width:980px){.grid{grid-template-columns:repeat(2,minmax(0,1fr))}.tools{gap:13px}}
@media(max-width:670px){
.grid{grid-template-columns:minmax(0,1fr);gap:15px}.picture img{height:clamp(260px,85vw,410px)}
header{padding:21px 0 14px}header .row{font-size:13px}h1{margin:18px 0 14px}
nav{gap:18px}nav a{font-size:14px}
.filter{width:100%;display:grid;grid-template-columns:minmax(0,1fr) 133px}
input,select{width:100%}li{flex-wrap:wrap;gap:4px}li time{width:100%}dl{grid-template-columns:90px 1fr}
}
@media print{nav,dialog,.filter{display:none!important}section[hidden]{display:block!important}
.grid{grid-template-columns:1fr 1fr}article,li{break-inside:avoid}.picture img{height:190px}main{width:100%}}
"""

_JS = """
const all = query => [...document.querySelectorAll(query)];
const input = document.querySelector('input'), select = document.querySelector('select');
const cards = all('article'), dialog = document.querySelector('dialog');
function filter() {
  const keyword = input.value.trim().toLowerCase();
  for (const card of cards) {
    card.hidden = !card.textContent.toLowerCase().includes(keyword)
      || (select.value !== 'all' && card.dataset[select.value] !== '1');
  }
  document.getElementById('empty').hidden = !cards.length || cards.some(card => !card.hidden);
}
function route() {
  const id = location.hash.slice(1);
  const target = document.getElementById(id) || document.getElementById('board');
  const panel = target.closest('section') || document.getElementById('board');
  for (const item of all('section')) item.hidden = item !== panel;
  for (const link of all('nav a')) {
    if (link.hash === '#' + panel.id) link.setAttribute('aria-current','page');
    else link.removeAttribute('aria-current');
  }
  if (target.matches('article') && target.hidden) {
    input.value = ''; select.value = 'all'; filter();
  }
  if (id) target.scrollIntoView({block:'start'});
}
input.addEventListener('input',filter);
select.addEventListener('change',filter);
for (const button of all('.picture')) {
  button.onclick = () => {
    const img = dialog.querySelector('img');
    img.src = button.firstChild.src;
    img.alt = button.firstChild.alt;
    dialog.showModal();
  };
}
dialog.onclick = () => dialog.close();
window.addEventListener('hashchange',route);
route();
"""
