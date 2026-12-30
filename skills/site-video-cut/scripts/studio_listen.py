"""Compare the final mix with the actual takes, music and effect files, locally."""
from fractions import Fraction
from pathlib import Path
import subprocess

import imageio_ffmpeg
import numpy as np


def _pcm(path, end_ms, hz=8000):
    data = subprocess.check_output([
        imageio_ffmpeg.get_ffmpeg_exe(), "-nostdin", "-v", "error", "-xerror",
        "-i", str(path), "-map", "0:a:0", "-t", str(end_ms / 1000),
        "-ac", "1", "-ar", str(hz), "-f", "f32le", "-"])
    return np.frombuffer(data, dtype="<f4")


def _match(sample, mix, pos, pad=1600):
    """Normalized correlation at 8 kHz. Only trust a distinct maximum."""
    size = len(sample)
    if size < 800 or np.std(sample) < 0.0006:
        return None
    pos0 = max(0, pos-pad)
    area = mix[pos0:pos+size+pad].astype(float)
    if len(area) < size:
        return None
    sig = sample.astype(float) - np.mean(sample, dtype=float)
    energy = float(np.sum(sig*sig))
    n = 1 << (len(area)+size-1).bit_length()
    dots = np.fft.irfft(np.fft.rfft(area,n) * np.fft.rfft(sig[::-1],n),n)[size-1:len(area)]
    sums = np.cumsum(np.r_[0.,area*area])
    score = dots / np.sqrt(np.maximum(1.e-18, energy * (sums[size:] - sums[:-size])))
    i = int(np.argmax(score))
    rival = max(np.max(score[:max(0,i-80)], initial=0), np.max(score[i+81:], initial=0))
    return dict(at_ms=pos//8, offset_ms=(i+pos0-pos)/8, correlation=round(float(score[i]),3),
                distinct=bool(score[i] > .5 and score[i]-rival > .08))


def _gain(signal, mix):
    # Projection estimates presence, not perceived loudness or identity.
    v = signal.astype(float)
    e = np.sum(v*v)
    return None if e < 1.e-7 else round(float(np.sum(mix * v) / e),3)


def inspect_mix(m, movie):
    results, issues = {}, []
    def note(item, detail, at=None, level="review"):
        issues.append(dict(item=item,detail=detail,at_ms=at,level=level))

    duration = m["duration"]
    if m["keep"][-1][1] > 1200000 or len(m["keep"]) > 500:
        note("声轨抽比", "长素材未做波形抽比。请按剪点对照原片复听。")
        return dict(metrics=results,issues=issues)
    mix = _pcm(movie, duration)
    raw = _pcm(m["source"], m["keep"][-1][1])
    reference = np.zeros(duration*8,dtype=np.float32)
    pos, matched, unclear = 0, [], []
    for a,b in m["keep"]:
        chunk = raw[a*8:b*8]
        reference[pos:pos+len(chunk)] = chunk
        # One representative window per take, at least one every ten seconds.
        n = 1+(b-a-1)//10000
        for j in range(n):
            left, right = len(chunk)*j//n, len(chunk)*(j+1)//n
            size = min(6400, right-left-320)
            if size < 800:
                unclear.append((pos+left)//8)
                continue
            starts = np.linspace(left+160,right-size-160,5,dtype=int)
            start = int(max(starts, key=lambda i:np.std(chunk[i:i+size])))
            probe = _match(chunk[start:start+size], mix, pos+start)
            if not probe or not probe["distinct"]:
                unclear.append((pos+start)//8)
            else:
                matched.append(probe)
        pos += (b-a)*8
    results.update(voice_samples=matched, inconclusive_ms=unclear)
    tol = max(40, float(1000/Fraction(m["video"]["fps"])))
    for hit in matched:
        if abs(hit["offset_ms"]) > tol:
            note("原声偏移",f'成片相对保留原声偏移 {hit["offset_ms"]:+g} ms，'
                 '请核对该段剪点和口型。',hit["at_ms"],"block" if hit["correlation"]>.8 else "review")
    if unclear:
        note("原声抽比",f'{len(unclear)} 个窗口太短、静音或波形无法唯一匹配，请听原声确认。',unclear[0])
    length = min(len(mix),len(reference))
    residual = mix[:length] - reference[:length]
    if m["music"] and m["style"]["music_volume"]>0:
        bed = _pcm(m["music"], duration)[:length].copy()
        gain = m["style"]["music_volume"]
        for arr, fade in [(bed,2800),(bed[::-1],16000)]:
            size = min(fade,len(bed)//2)
            arr[:size] *= np.linspace(0,1,size)
        detected = _gain(bed, residual[:len(bed)])
        results.update(music_gain_estimate=detected, music_gain_target=gain)
        if detected is None or not .45*gain <= detected <= 1.75*gain:
            note("配乐实听","混音中未能确认设定的配乐强度，请确认是否缺失、被压低或过响。",0)
        if length-len(bed)>8000:
            note("配乐提前结束","配乐比片尾短一秒以上，确认结尾留白是否符合本片。",len(bed)//8)
        residual[:len(bed)] -= bed * gain
    by_id = {e["id"]:e for e in m["photos"]+m["chapters"]+([m["card"]] if m["card"] else [])}
    fx_checks, cache = [], {}
    fps = Fraction(m["video"]["fps"])
    for fx in m["effects"]:
        path = Path(fx["path"])
        if path not in cache:
            cache[path] = _pcm(path, 4000, 48000), _pcm(path, 4000)
        pcm, filtered = cache[path]
        target = by_id[fx["id"]]["start"]
        on_screen = float(round(target * fps / 1000)*1000/fps)
        if not len(pcm) or np.max(np.abs(pcm))<.0001:
            note("音效无声", f'{fx["id"]} 的音效开头未检测到有效信号，检查音源。',target)
            continue
        delta = round(fx["start"]+int(np.argmax(np.abs(pcm)))/48-on_screen,2)
        if abs(delta)>max(25,1000/float(fps)):
            note("音效峰值", f'{fx["id"]} 的{fx["label"]}素材峰值与画面入点相差 {delta:+g} ms，'
                 '复听主响声并核对 peak_ms。',target)
        i=fx["start"]*8
        clip = filtered[:len(residual[i:])]
        gain = _gain(clip,residual[i:i+len(clip)])
        if gain is None or gain<.20*fx["volume"]:
            note("音效实听",f'{fx["id"]} 未可靠检出{fx["label"]}，请听换图前后，确认音量与动作。',target)
        fx_checks.append(dict(id=fx["id"],at_ms=target,label=fx["label"],offset_ms=delta,
                              gain_target=fx["volume"],gain_estimate=gain))
    results["effects"]=fx_checks
    return dict(metrics=results,issues=issues)
