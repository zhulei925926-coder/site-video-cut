"""Per-client settings. No runtime state or customer data lives inside the skill."""
import json
import os
from pathlib import Path, PureWindowsPath
import re
import sys
import tempfile
import unicodedata

TEMPLATES = Path(__file__).resolve().parent.parent / "templates"
VERSION = "2.2.0"


def require(ok, message):
    if not ok:
        raise ValueError(message)


def token(s):
    require(isinstance(s, str) and re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,55}", s)
            and not PureWindowsPath(s).is_reserved(), "代号仅用小写英文字母、数字、横线、下划线，不能用系统保留名")
    return s


def local_file(root, relative, suffixes=None):
    """Input must be a regular file under precisely this root, also on Windows."""
    require(isinstance(relative, str) and relative and not PureWindowsPath(relative).drive
            and not re.search(r'[\\:*?"<>|\x00-\x1f]', relative), "请使用以 / 分隔的相对路径")
    cur = root
    for bit in relative.split("/"):
        require(bit not in ("", ".", "..") and not bit.endswith((" ", "."))
                and not PureWindowsPath(bit).is_reserved(), "禁止跨目录、绝对路径或 Windows 保留名")
        cur = safe_child(cur, bit)
    require(cur.is_file(), f"找不到文件 {relative}")
    if suffixes:
        require(cur.suffix.lower() in suffixes, f"不支持此文件类型 {relative}")
    return cur


def safe_child(parent, leaf):
    path = parent / leaf
    require(not path.is_symlink() and path.resolve() == parent.resolve() / leaf,
            f"不允许链接或越界目录 {leaf}")
    return path


def load(path):
    def pairs(items):
        result = {}
        for k, v in items:
            require(k not in result, f"{path.name} 存在重复字段 {k}")
            result[k] = v
        return result
    try:
        return json.loads(path.read_text(encoding="utf-8-sig"), object_pairs_hook=pairs)
    except json.JSONDecodeError as e:
        raise ValueError(f"{path} 第 {e.lineno} 行第 {e.colno} 列 JSON 格式有误") from e


def save(path, data, replace=False):
    content = json.dumps(data, ensure_ascii=False, indent=2, allow_nan=False) + "\n"
    if not replace:
        with path.open("x", encoding="utf-8") as f:
            f.write(content)
        return
    with tempfile.NamedTemporaryFile("w", dir=path.parent, encoding="utf-8", delete=False) as f:
        f.write(content)
    os.replace(f.name, path)


def strict(obj, allowed, label):
    require(isinstance(obj, dict), f"{label} 应使用对象")
    extra = set(obj) - set(allowed)
    require(not extra, f"{label} 未知字段 {sorted(extra)}")


def text(s, maximum=48, empty=False):
    require(isinstance(s, str) and (s.strip() or empty) and len(s) <= maximum
            and not re.search(r"[{}\\\x00-\x1f]", s), f"文字不能为空、含控制符、反斜杠或大括号，最长 {maximum} 字")
    return s


def number(n, lo, hi, integer=False):
    require(type(n) in ((int,) if integer else (int,float)) and lo <= n <= hi,
            f"数值 {n} 应在 {lo} 到 {hi} 之间" + ("且为整数" if integer else ""))
    return n


def _client(base, cid):
    d = safe_child(base, token(cid))
    c = load(local_file(d, "client.json"))
    strict(c, ("schema","id","name","byline","default_style"), "客户")
    require(c["schema"] == 1 and c["id"] == d.name, f"客户编号与目录不符 {d.name}")
    text(c["name"], 20)
    require(not c["name"].strip().startswith("@"), "称呼不能以 @ 开头")
    text(c["byline"], 32, True)
    token(c["default_style"])
    return c


def catalog(base):
    if not base.exists():
        return []
    entries = []
    for path in sorted(base.iterdir()):
        if path.name.startswith(".") or not (path / "client.json").is_file():
            continue
        try:
            entries.append(_client(base, path.name))
        except (ValueError, KeyError, OSError, TypeError) as e:
            entries.append({"id":path.name, "error": f"{path.name}/client.json 档案异常。{e}"})
    return entries


def _key(x):
    return unicodedata.normalize("NFKC", x.strip()).casefold()


def match(base, selector):
    if selector.startswith("@"):
        return _client(base, selector[1:])
    entries = catalog(base)
    key = _key(selector)
    errors = [c for c in entries if "error" in c]
    hit = [c for c in entries if "error" not in c and
           (key == c["id"] or key == _key(c["name"]))]
    for c in errors:
        require(key != c["id"], c["error"])
    if errors and not any(c["id"] == key for c in hit):
        raise ValueError(f'{errors[0]["error"]} 无法排除同名，请用 @客户代号 指定有效客户')
    require(hit, "找不到该客户，请先列出或新建。不会沿用其他客户")
    require(len(hit) == 1, "存在重名，请使用 @客户代号 明确指定")
    return hit[0]


def init_client(base, cid, name, byline):
    c = dict(schema=1, id=token(cid), name=text(name,20),
             byline=text(byline,32,True), default_style="default-v1")
    require(not name.strip().startswith("@"), "称呼不能以 @ 开头")
    for entry in catalog(base):
        require(_key(name) != entry["id"] and _key(entry.get("name","")) != cid,
                "新客户的代号或称呼与其他客户冲突，请换一个")
    base.mkdir(parents=True, exist_ok=True)
    path = safe_child(base, cid)
    path.mkdir()
    for folder in ["assets", "styles", "projects", "outputs"]:
        (path / folder).mkdir()
    save(path/"styles"/"default-v1.json", load(TEMPLATES/"style.json"))
    save(path/"client.json", c)
    return c


def profile(base, client, sid=None):
    d = safe_child(base, token(client["id"]))
    sid = token(sid if sid is not None else client["default_style"])
    style = load(local_file(d, f"styles/{sid}.json"))
    template = load(TEMPLATES/"style.json")
    strict(style, template, "风格")
    require(style["schema"] == 1 and isinstance(style["direction"],dict), "需要第一版风格结构与剪辑说明")
    text(style["title"])
    require(isinstance(style["music"],str) and isinstance(style["sounds"],dict), "配乐需填写文件名或空字符串，音效需使用对象")
    for label, value in style["direction"].items():
        text(label,32)
        text(value,600)
    vis = style["visual"]
    strict(vis, set(template["visual"]) | {"draft_text_scale"}, "视觉")
    require(set(template["visual"]) <= set(vis), "视觉配置不完整，请对照模板")
    number(vis.get("draft_text_scale", 1), 1, 2)
    for key in ("accent","text_color","card_bg","card_color"):
        require(re.fullmatch("#[0-9a-fA-F]{6}", vis[key]), f"{key} 应为 #RRGGBB")
    for key in ("font","serif"):
        for platform in ("windows","mac","linux"):
            require("," not in text(vis[key][platform],64), "字体名称不能含逗号")
    for k in ("show_name","show_bio"):
        require(type(vis[k]) is bool, f"{k} 应为 true 或 false")
    for k in ("name_size","bio_size","chapter_size","caption_size"):
        number(vis[k],20,100,True)
    for k in ("caption_y","card_caption_y","name_y","label_y"):
        number(vis[k],55,1800,True)
    number(vis["name_x"], 32, 956, True)
    number(vis["max_chars"], 1, 24, True)
    number(vis["cover_ms"], 0, 5000, True)
    number(vis["zoom"], 1, 1.5)
    text(vis["photo_label"], 12, True)
    require(vis["emphasis"] in ("bold","color","none"), "无效字幕强调方式")
    number(style["music_volume"],0,2)
    assets = safe_child(d,"assets")
    if style["music"]:
        local_file(assets,style["music"],(".wav",".mp3",".m4a",".aac",".flac"))
    for code, item in style["sounds"].items():
        token(code)
        strict(item, ("file","volume","peak_ms","label"), "音效")
        text(item.get("label",code),56)
        local_file(assets,item["file"],(".wav",))
        number(item["volume"], 0, 5)
        number(item["peak_ms"], 0, 60000)
    return style


def resolved_visual(style):
    vis = dict(style["visual"])
    os_name = "mac" if sys.platform == "darwin" else "windows" if os.name == "nt" else "linux"
    for name in ("font","serif"):
        vis[name] = vis[name][os_name]
    vis.update(music_volume=style["music_volume"],card_art="")
    return vis
