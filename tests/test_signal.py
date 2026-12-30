"""Offline checks against actual encoded MP4s, including Chinese file names."""
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from unittest import TestCase, main

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "skills/site-video-cut/scripts"))
from studio_signal import _measure, get_ffmpeg_exe, inspect_signals


class Signals(TestCase):
    def setUp(self):
        tmp = TemporaryDirectory(prefix="声音 画面 ")
        self.addCleanup(tmp.cleanup)
        self.movie = Path(tmp.name) / "质检 片段.mp4"

    def make(self, seconds=1, color="gray", effect="", audio="sine", gain=""):
        video = f"color={color}:s=256x144:r=25:d={seconds}" + effect
        cmd = [get_ffmpeg_exe(), "-nostdin", "-v", "error", "-f", "lavfi", "-i", video]
        if audio:
            cmd.extend(["-f", "lavfi", "-i", f"{audio}=r=48000:d={seconds}" + gain])
        subprocess.run(cmd + ["-c:v", "libx264", "-c:a", "aac", "-movflags", "+faststart",
                              str(self.movie)], check=True)

    def test_normal(self):
        self.make()
        result = inspect_signals(self.movie, 1000)
        self.assertFalse(result["issues"])
        m = result["metrics"]
        self.assertEqual(m["decoded_frames"], 25)
        self.assertTrue(-23 < m["integrated_lufs"] < -18)
        self.assertTrue(-22 < m["true_peak_dbtp"] < -10)

    def test_muted_and_black(self):
        self.make(color="black", audio="anullsrc")
        result = inspect_signals(self.movie, 1000)
        self.assertEqual({x["item"] for x in result["issues"] if x["level"] == "block"},
                         {"全片静音", "全片近黑"})
        self.assertEqual(result["metrics"]["silence_ms"], [[0, 1000]])
        self.assertEqual(result["metrics"]["black_ms"], [[0, 1000]])
        self.assertIsNone(result["metrics"]["true_peak_dbtp"])
        json.dumps(result, allow_nan=False)

    def test_timed_intervals(self):
        # Ignore a single near-black frame. Catch two longer gaps including EOF.
        self.make(4, effect=",drawbox=c=black:t=fill:enable='eq(n,1)+between(n,10,24)+gte(n,90)'",
                  gain=",volume=0:enable='between(t,1,3)'")
        result = inspect_signals(self.movie, 4000)
        self.assertTrue(all(x["level"] == "review" for x in result["issues"]))
        self.assertEqual(result["metrics"]["black_ms"], [[400, 1000], [3600, 4000]])
        a, b = result["metrics"]["silence_ms"][0]
        self.assertAlmostEqual(a, 1000, delta=65)
        self.assertAlmostEqual(b, 3000, delta=65)
        self.assertEqual([x["at_ms"] for x in result["issues"] if x["item"] == "持续黑场"],
                         [400, 3600])

    def test_peak_in_middle(self):
        self.make(2, gain=",volume=12:enable='between(t,1,1.2)'")
        result = inspect_signals(self.movie, 2000)
        i, = [x for x in result["issues"] if x["item"] == "真峰值余量不足"]
        self.assertEqual(i["level"], "review")
        self.assertTrue(900 <= i["at_ms"] <= 1300)

    def test_missing_audio(self):
        self.make(audio="")
        with self.assertRaises(ValueError):
            inspect_signals(self.movie, 1000)

    def test_corrupt_file(self):
        self.make(2)
        data = self.movie.read_bytes()
        self.movie.write_bytes(data[:len(data) // 2])
        with self.assertRaises(ValueError):
            inspect_signals(self.movie, 2000)

    def test_missing_or_incomplete_measurement(self):
        row = "[Parsed_blackframe_2 @ ff] frame:0 pblack:0 pts:0 t:0.000000"
        with self.assertRaises(ValueError):
            _measure([row, row.replace("frame:0", "frame:2")], 1000)
        result = _measure([row], 1000)
        self.assertEqual({x["item"] for x in result["issues"]}, {"综合响度未测得", "真峰值未测得"})


if __name__ == "__main__":
    main()
