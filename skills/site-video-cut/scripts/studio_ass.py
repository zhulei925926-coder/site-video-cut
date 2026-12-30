"""Subtitle and overlay tracks. Positions use the customer's design grid."""
from fractions import Fraction
from pathlib import Path


def layout(video):
    """Keep type square on any canvas, with a 1920-unit logical height."""
    width = round(video["width"] * 1920 / video["height"])
    return width, min(1.0, width / 1080)


def frame(ms, fps):
    return round(ms * Fraction(fps) / 1000)


def _ass_time(ms, fps):
    # libass works in centiseconds. Round down *after* finding the target frame,
    # so that a title never appears a frame later than the corresponding clip.
    cs = frame(ms, fps) * 100 // Fraction(fps)
    return f"{cs//360000}:{cs//6000%60:02}:{cs//100%60:02}.{cs%100:02}"


def _srt_time(ms):
    return f"{ms//3600000:02}:{ms//60000%60:02}:{ms//1000%60:02},{ms%1000:03}"


def _bgr(rgb):
    return (rgb[5:7] + rgb[3:5] + rgb[1:3]).upper()


def _plain(text):
    # Avoid interpreting user text as an ASS override or a forced line break.
    return text.translate(str.maketrans({"\\": "＼", "{": "｛", "}": "｝",
                                        "\n": " ", "\r": " "}))


def _header(style, width):
    font = style["font"].replace(",", " ")
    serif = style["serif"].replace(",", " ")
    accent, text = _bgr(style["accent"]), _bgr(style["text_color"])
    return f"""[Script Info]
ScriptType: v4.00+
PlayResX: {width}
PlayResY: 1920
WrapStyle: 2
ScaledBorderAndShadow: yes
[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Speech,{font},65,&H00{text},&H00000000,&H43030303,&H60000000,0,0,0,0,100,100,0,0,1,2,3,5,0,0,0,1
Style: Name,{font},43,&H00{accent},&H00000000,&H35000000,&H64000000,-1,0,0,0,100,100,2,0,1,2,3,4,0,0,0,1
Style: Bio,{serif},35,&H00{text},&H00000000,&H51000000,&H64000000,-1,0,0,0,95,108,4,0,1,1.6,2,4,0,0,0,1
Style: Title,{serif},112,&H00{accent},&H00000000,&H49000000,&H42000000,-1,0,0,0,95,112,6,0,1,2,6,5,0,0,0,1
[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""


def _size(text, desired, width, spacing=0):
    return max(1, min(desired, width // max(1, len(text)) - spacing))


def _bio_gap(s):
    # Keep both rows separate when increasing the identity sizes.
    return max(61, (s["name_size"] + s["bio_size"] + 1) // 2 + 15)


def write_tracks(m: dict, out: Path):
    s = m["style"]
    width, scale = layout(m["video"])
    fps = m["video"]["fps"]
    center = width // 2
    def unit(value):
        return max(1, round(value * scale))

    accent = _bgr(s["accent"])
    text_color = _bgr(s["text_color"])
    events, srt = [_header(s, width)], []

    def add(a, b, style, text, z=0):
        events.append(f"Dialogue: {z},{_ass_time(a, fps)},{_ass_time(b, fps)},{style},,0,0,0,,{text}\n")

    def box(a, b, x, y, w, h, color, alpha="00"):
        x, w = unit(x), unit(w)
        body = (r"{\an7\pos(%d,%d)\bord0\shad0\1c&H%s&\1a&H%s&\p1}"
                "m 0 0 l %d 0 %d %d 0 %d" % (x, y, color, alpha, w, w, h, h))
        add(a, b, "Speech", body, 2)

    for i, cue in enumerate(m["cues"], 1):
        a, b = cue["start"], cue["end"]
        clean = cue["text"].replace("*", "")
        srt.append(f"{i}\n{_srt_time(a)} --> {_srt_time(b)}\n{clean}\n\n")
        parts = _plain(cue["text"]).split("*")
        size = _size(clean, s["caption_size"], 930)
        pos = r"{\pos(%d,%d)\fs%d}" % (center, cue["y"], unit(size))
        opening, closing = {
            "none": ("", ""),
            "bold": (r"{\b1}", r"{\b0}"),
            "color": (r"{\c&H%s&}" % accent, r"{\c&H%s&}" % text_color),
        }[s["emphasis"]]
        body = "".join(opening + t + closing if k % 2 else t
                       for k, t in enumerate(parts))
        add(a, b, "Speech", pos + body)
        if s["emphasis"] == "bold" and len(parts) > 1:
            # Preserve glyph positions even when the selected face lacks a bold weight.
            strong = "".join(((r"{\alpha&H00&\b1\3c&H%s&\bord1.4\shad0}" % text_color)
                              if k % 2 else r"{\alpha&HFF&\b0\bord2\shad3}") + t
                             for k, t in enumerate(parts))
            add(a, b, "Speech", pos + strong, 1)

    for j, line in enumerate(m["cover"]):
        size = _size(line, 116, 940, 6)
        color = text_color if j else accent
        add(0, s["cover_ms"], "Title", r"{\pos(%d,%d)\fs%d\c&H%s&}" %
            (center, 1100 + j * 168, unit(size), color) + _plain(line), 6)

    x, y = s["name_x"], s["name_y"]
    for a, b in m["windows"]:
        if not (m["name"] or m["byline"]):
            break
        both = m["name"] and m["byline"]
        gap = _bio_gap(s) if both else 0
        top = max(28, (s["name_size"] if m["name"] else s["bio_size"]) // 2 + 1)
        bottom = gap + max(22, s["bio_size"] // 2 + 3) if both else top
        box(a, b, x - 23, y - top, 5, top + bottom, accent, "08")
        if m["name"]:
            size = _size(m["name"], s["name_size"], 1020 - x, 4)
            add(a, b, "Name", r"{\pos(%d,%d)\fs%d\fsp4\bord2.3\shad3}" %
                (unit(x), y, unit(size)) + _plain(m["name"]), 3)
        if m["byline"]:
            size = _size(m["byline"], s["bio_size"], 1020 - x, 2)
            add(a, b, "Bio", r"{\pos(%d,%d)\fs%d\fsp2\bord2.6\shad3}" %
                (unit(x), y + gap, unit(size)) + _plain(m["byline"]), 3)

    for photo in m["photos"]:
        a, b = photo["start"], photo["end"]
        label = photo.get("photo_label",s["photo_label"])
        if label:
            w = min(960, max(173, len(label) * 34 + 36))
            box(a, b, 54, 159, w, 53, "181510", "68")
            add(a, b, "Speech", r"{\an5\pos(%d,185)\fs%d\fsp4\bord0.5\shad0}" %
                (unit(54 + w // 2), unit(_size(label, 30, w - 24, 4))) + _plain(label), 3)
        overlap = any(c["start"] < b and a < c["end"] for c in m["chapters"])
        y = s["label_y"] + (86 if overlap else 0)
        tag = photo["tag"]
        if tag:
            add(a, b, "Name", r"{\an4\pos(%d,%d)\fs%d\bord2.6\shad3}" %
                (unit(54), y, unit(_size(tag, 53, 960, 2))) + _plain(tag), 3)
        if photo["ratio"]:
            bars = [(57, 263, "D0E0F0"), (325, 131, "516884"), (461, 44, "3D80F9")]
            for k, (bx, bw, color) in enumerate(bars):
                box(a, b, bx, y + 51, bw, 12, color, "00" if k < photo["ratio"] else "98")

    n = len(m["chapters"])
    for j, ch in enumerate(m["chapters"]):
        line = _plain(ch["title"])
        size = _size(line, s["chapter_size"], 960, 2)
        add(ch["start"], ch["end"], "Name", r"{\an4\pos(%d,%d)\fs%d\bord2.5\shad3\fsp2}" %
            (unit(54), s["label_y"], unit(size)) + line, 4)
        if m["card"]:
            art = s["card_art"]
            x, align, available = (center - unit(196), 4, 676) if art else (center, 5, 960)
            y = round(960 + scale * (208 + (j + 0.5) * 1200 / n - 960))
            size = unit(_size(line, min(64, 900 // n), available))
            pos = (r"{\an%d\pos(%d,%d)\fs%d\fscx94\fscy100\fsp0\bord0\shad0\c&H%s&\b1}"
                   % (align, x, y, size, _bgr(s["card_color"])))
            add(m["card"]["start"], m["card"]["end"], "Bio", pos + line, 4)

    (out / "interview.ass").write_text("".join(events), encoding="utf-8")
    (out / "captions.srt").write_text("".join(srt), encoding="utf-8")
