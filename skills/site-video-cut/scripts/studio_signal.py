"""One full decode of the delivered mix. No source edits or proxy exports."""
from collections import deque
from pathlib import Path
import re
import subprocess

from imageio_ffmpeg import get_ffmpeg_exe


# Read a row per decoded video frame, not one every N seconds. Measuring on a
# small limited-range luma grid keeps this inexpensive on 4K/60 material.
_VIDEO = ("scale=160:160:flags=neighbor:out_range=tv,format=yuv420p,"
          "blackframe=amount=0:threshold=23")
_AUDIO = "silencedetect=n=-50dB:d=0.02,ebur128=peak=true:framelog=info"
_NUM = r"[-+]?[0-9.]+(?:e[-+]?\d+)?"
_FRAME = re.compile(r"\[.*?blackframe[^\]]*\]\s+frame:(\d+)\s+pblack:(\d+).*?\bt:(" + _NUM + ")")
_SILENCE = re.compile(r"\[.*?silencedetect[^\]]*\]\s+silence_end:\s*(" + _NUM +
                      r")\s*\|\s*silence_duration:\s*(" + _NUM + ")")
_BUCKET = re.compile(r"\[.*?ebur128[^\]]*\]\s+t:\s*(" + _NUM + r").*?FTPK:\s*(.*?)\s+dBFS")
_LOUDNESS = re.compile(r"\s*I:\s*(" + _NUM + r")\s+LUFS")
_PEAK = re.compile(r"\s*Peak:\s*(-inf|" + _NUM + r")\s+dBFS")


def _measure(lines, duration_ms):
    dark, quiet = [], []
    frames = solid = 0
    first_dark = loudness = peak = peak_at = None
    top_bucket = float("-inf")
    in_summary = False
    missing_frame = False
    for line in lines:
        frame = _FRAME.match(line)
        if frame:
            index, percent, pts = frame.groups()
            missing_frame |= int(index) != frames
            frames += 1
            solid += int(percent) == 100
            t = max(0, round(float(pts) * 1000))
            if int(percent) >= 98:
                if first_dark is None:
                    first_dark = t
            elif first_dark is not None:
                if t - first_dark >= 250:
                    dark.append([first_dark, t])
                first_dark = None
            continue
        gap = _SILENCE.match(line)
        if gap:
            end, length = (round(float(x) * 1000) for x in gap.groups())
            a, b = max(0, end - length), min(duration_ms, end)
            if b - a >= 1500:
                quiet.append([a, b])
            continue
        bucket = _BUCKET.match(line)
        if bucket:
            value = max(float(v) for v in bucket[2].split())
            if value > top_bucket:
                top_bucket = value
                # FFmpeg's FTPK refers to the preceding 100 ms, all channels.
                peak_at = max(0, round(float(bucket[1]) * 1000) - 100)
            continue
        if "ebur128" in line and "Summary:" in line:
            in_summary = True
        elif in_summary:
            if match := _LOUDNESS.match(line):
                loudness = float(match[1])
            if match := _PEAK.match(line):
                peak = float(match[1])

    if not frames or missing_frame:
        raise ValueError("未取得连续的逐帧检测数据，请检查 FFmpeg 的 blackframe 输出")
    if first_dark is not None and (duration_ms - first_dark >= 250 or first_dark == 0):
        dark.append([first_dark, duration_ms])

    issues = []

    def flag(item, detail, at=None, level="review"):
        issues.append(dict(level=level, item=item, detail=detail, at_ms=at))

    if solid == frames:
        flag("全片近黑", f"{frames} 帧的亮度采样点全部近黑。检查主轨和遮罩后重出。", 0, "block")
    else:
        for a, b in dark:
            flag("持续黑场", f"约 {(b-a)/1000:.2f} 秒画面近黑。检查是否误留空帧或转场过长。", a)

    # R128 reports -70 even when no 400 ms block cleared the gate. Infinite
    # peaks must not become invalid JSON numbers or fake numeric readings.
    muted = peak == float("-inf")
    if loudness is not None and (loudness <= -70 or duration_ms < 400):
        loudness = None
    if peak != top_bucket:
        peak_at = None  # E.g. the highest peak was in the final partial block.
    if muted:
        peak = peak_at = None
        quiet = [[0, duration_ms]]
        flag("全片静音", "成片混音没有检测到声音。检查口播轨、静音开关和导出设置。", 0, "block")
    else:
        for a, b in quiet:
            flag("持续低电平", f"混音连续 {(b-a)/1000:.2f} 秒低于 -50 dB。复听停顿、漏字或断音。", a)
        if peak is None:
            flag("真峰值未测得", "检查 FFmpeg 的 ebur128 真峰值支持，复听有无削波。")
        elif peak > -1:
            flag("真峰值余量不足", f"最高约 {peak:.1f} dBTP。复听爆音和失真，必要时调整限幅。", peak_at)
        if loudness is None:
            flag("综合响度未测得", "片段可能过短、过轻或测量不完整。请另行复听成片。")
        elif loudness < -23 or loudness > -10:
            flag("混音响度需复听", f"综合响度 {loudness:.1f} LUFS。请按发布场景复听音量和人声可辨度。")
    metrics = dict(decoded_frames=frames, black_ms=dark, silence_ms=quiet,
                   integrated_lufs=loudness, true_peak_dbtp=peak, peak_at_ms=peak_at)
    return dict(metrics=metrics, issues=issues)


def inspect_signals(movie: Path, duration_ms: int, samples=None) -> dict:
    """Check the actual MP4, not a render plan. All times refer to the mix."""
    if type(duration_ms) is not int or duration_ms <= 0:
        raise ValueError("成片时长必须是正整数毫秒")
    # Keep the two meters in one filter graph. FFmpeg emits a single FTPK
    # line across several writes. Independent filter workers can interleave
    # those writes with blackframe rows. Video decoding stays multithreaded.
    video = _VIDEO
    outputs = ["-map", "[v]", "-map", "[a]", "-f", "null", "-"]
    if samples:
        frames, file = samples
        if not frames or len(frames)>500 or sorted(set(frames))!=frames:
            raise ValueError("采样帧号无效")
        video += ",select='" + "+".join(f"eq(n,{int(i)})" for i in frames) + "'"
        outputs = ["-map", "[v]", "-fps_mode", "passthrough", "-c:v", "rawvideo", "-threads", "1",
                   "-f", "rawvideo", "-n", str(file), "-map", "[a]", "-f", "null", "-"]
    cmd = [get_ffmpeg_exe(), "-hide_banner", "-nostdin", "-nostats", "-v", "info",
           "-xerror", "-abort_on", "empty_output_stream", "-i", str(Path(movie).resolve()),
           "-filter_complex_threads", "1", "-filter_complex",
           f"[0:v:0]{video}[v];[0:a:0]{_AUDIO}[a]", *outputs]
    tail = deque(maxlen=5)

    def stream(pipe):
        for line in pipe:
            tail.append(line.strip()[:220])
            yield line

    try:
        with subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
                              encoding="utf-8", errors="replace") as ff:
            try:
                result = _measure(stream(ff.stderr), duration_ms)
            except (ValueError, OverflowError) as exc:
                if ff.poll() is None:
                    ff.kill()
                raise ValueError("成片解码或信号检测失败。" + str(exc) + " " + " ".join(tail)) from exc
            if ff.wait():
                raise ValueError("成片完整解码失败。" + " ".join(tail))
            return result
    except OSError as exc:
        raise ValueError(f"无法启动成片信号检测。{exc}") from exc
