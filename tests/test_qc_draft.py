"""Exercise the checker against a real disposable bundle and plausible edit mistakes."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import sys
import unittest
from zipfile import ZipFile

from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "skills/site-video-cut/scripts"))
import studio
from studio_ass import write_tracks
from studio_config import load, match, save
from studio_draft import bundle
from studio_plan import compile_plan
from studio_qc_draft import inspect_draft
from studio_smoke import ffmpeg, transient


class DraftQC(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name).resolve()
        base = root / "客户"
        self.out = root / "样本"
        (self.out / "clips").mkdir(parents=True)
        source = root / "口播.mp4"
        ffmpeg("-f", "lavfi", "-i", "color=blue:s=270x480:r=30000/1001:d=2",
               "-f", "lavfi", "-i", "anullsrc=r=48000:cl=stereo:d=2",
               "-c:v", "libx264", "-threads", 2, "-c:a", "aac", source)
        studio.main(["--root", str(base), "init", "author", "老师", "--bio", "讲解"])
        home = base / "author"
        path = home / "styles/default-v1.json"
        style = load(path)
        style["visual"].update(draft_text_scale=1.8, emphasis="bold")
        style["sounds"] = {"one": dict(file="声.wav", peak_ms=10, volume=.85)}
        for name in ("声.wav", "背景.wav"):
            transient(home / "assets" / name)
        style["music"] = "背景.wav"
        save(path, style, True)
        path = studio.main(["--root", str(base), "new", "author", "demo", str(source)])["project"]
        plan = load(path)
        image = Image.new("RGB", (270, 480), "yellow")
        image.save(path.parent / "media/图.png")
        image.save(self.out / "cover.jpg")
        for name in ("img", "card"):
            ffmpeg("-f", "lavfi", "-i", "color=yellow:s=270x480:r=30000/1001:d=0.4",
                   "-c:v", "libx264", self.out / "clips" / (name+".mp4"))
        plan.update(keep=[[0, 500], [900, 1900]], push=[[500, 1500]], cover=["测试"],
                    card=dict(id="list", start=200, end=600),
                    chapters=[dict(id="ch", start=700, end=1200, title="步骤", sound="one")],
                    photos=[dict(id="img", file="图.png", start=700, end=1100, tag="示范",
                                 sound="one", volume=.25, credit="自制", watermark_free=True, use_checked=True)],
                    cues=[[700, 1220, "重点*内容*"]])
        save(path, plan, True)
        self.m = compile_plan(base, match(base, "@author"), "demo")
        write_tracks(self.m, self.out)
        self.draft = bundle(self.m, self.out, "E:/授课/剪映")
        self.file = self.out / self.draft["zip"]
        with ZipFile(self.file) as archive:
            self.original = {k: archive.read(k) for k in archive.namelist()}
        self.docname = self.draft["draft_name"] + "/draft_content.json"
        self.doc = json.loads(self.original[self.docname])

    def check_modified(self, replace=None):
        members = dict(self.original)
        members[self.docname] = json.dumps(self.doc).encode()
        members.update(replace or {})
        with ZipFile(self.file, "w") as z:
            for k, v in members.items():
                if v is not None:
                    z.writestr(k, v)
        return inspect_draft(self.m, self.out, self.draft)["issues"]

    def segment(self, name, index=0):
        return next(t for t in self.doc["tracks"] if t["name"] == name)["segments"][index]

    def test_real_zip_fractional_fps_and_simultaneous_effects(self):
        before = self.file.read_bytes()
        for fresh in (True, False):
            result = inspect_draft(self.m, self.out, self.draft, fresh=fresh)
            self.assertEqual(result["issues"], [])
            metrics = result["metrics"]
            self.assertEqual(metrics["fps"], 30000/1001)
            self.assertEqual(metrics["matched_files"], len(self.original)-4)
            self.assertIn("音效2", metrics["tracks"])
        self.assertEqual(self.file.read_bytes(), before)

    def test_wrong_canvas_and_rounded_rate(self):
        self.doc["canvas_config"].update(width=1080, height=1920)
        self.doc["fps"] = 30
        issues = self.check_modified()
        self.assertEqual({x["item"] for x in issues}, {"剪映画布", "剪映帧率"})

    def test_wrong_cut_photo_fx_and_caption_even_with_same_counts(self):
        self.segment("口播", 1)["source_timerange"]["start"] -= 14000
        self.segment("设计配图")["target_timerange"]["start"] += 40000
        self.segment("音效2")["volume"] = 0
        self.segment("音效")["target_timerange"]["start"] += 30000
        self.segment("配乐")["volume"] = 1.5
        caption = self.segment("字幕")["material_id"]
        entry = next(t for t in self.doc["materials"]["texts"] if t["id"] == caption)
        body = json.loads(entry["content"])
        body["text"] = "错误文字"
        body["styles"][0]["size"] = 1.0
        entry["content"] = json.dumps(body)
        issues = self.check_modified({"captions.srt": b"wrong"})
        self.assertEqual({x["item"] for x in issues},
                         {"剪映口播", "剪映设计配图", "剪映音效", "剪映配乐", "剪映字幕", "交接字幕"})
        self.assertTrue(all(x["level"] == "block" for x in issues))
        self.assertEqual(next(x["at_ms"] for x in issues if x["item"] == "剪映口播"), 500)
        self.assertIn("字幕字号", next(x["detail"] for x in issues if x["item"] == "剪映字幕"))

    def test_missing_or_replaced_original(self):
        key = next(k for k in self.original if k.endswith("/speech.mp4"))
        self.assertEqual(self.check_modified({key: None})[0]["level"], "block")
        self.assertEqual(self.check_modified({key: bytes(len(self.original[key]))})[0]["item"], "剪映素材")
        self.assertEqual(inspect_draft(self.m, self.out, self.draft, fresh=True)["issues"][0]["level"], "block")

    def test_per_shot_label_is_reviewed_without_mutating_the_plan(self):
        key = self.segment("图片标识")["material_id"]
        label = next(t for t in self.doc["materials"]["texts"] if t["id"] == key)
        body = json.loads(label["content"])
        body["text"] = "清单示意"
        label["content"] = json.dumps(body)
        result, = self.check_modified()
        self.assertEqual((result["level"], result["at_ms"]), ("review", 700))
        self.assertIn("清单示意", result["detail"])
        self.m["photos"][0]["photo_label"] = "清单示意"
        self.assertEqual(self.check_modified(), [])

    def test_path_and_corrupt_archive(self):
        self.doc["materials"]["videos"][0]["path"] = "D:/unrelated/speech.mp4"
        self.assertEqual(self.check_modified()[0]["level"], "block")
        self.file.write_bytes(b"not a zip")
        self.assertEqual(inspect_draft(self.m, self.out, self.draft)["issues"][0]["level"], "block")


if __name__ == "__main__":
    unittest.main()
