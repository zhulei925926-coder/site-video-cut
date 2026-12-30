"""Run with python3 -B tests/test_import_jianying.py. Uses temporary fixtures only."""
import json
from pathlib import Path
import stat
import tempfile
import unittest
from zipfile import ZipFile, ZipInfo

import sys
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "skills/site-video-cut/scripts"))
from import_jianying import place


class ImportTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        directory = Path(temp.name).resolve()
        self.archive = directory / "Windows-Jianying.zip"
        self.root = directory / "已确认的草稿目录"
        self.root.mkdir()
        (self.root / "old").mkdir()

    def package(self, legacy=False, duration=1000, stray=False):
        name = "SiteCut_1234abcd" if legacy else "SiteCut_1234abcdaaaa"
        media = ("media/" if legacy else "media/" + name + "/") + "speech.mp4"
        mat = dict(id="m", duration=1000, path="D:/SiteCut/Project/" + media)
        span = dict(start=0, duration=1000)
        segment = dict(material_id="m", source_timerange=span, target_timerange=span)
        track = dict(type="video", name="口播", segments=[segment])
        doc = dict(id="first", duration=duration, tracks=[track], materials=dict(videos=[mat], audios=[]))
        if stray:
            doc["static_cover_image_path"] = "D:/unrelated/image.png"
        with ZipFile(self.archive, "w") as z:
            z.writestr(name + "/draft_content.json", json.dumps(doc))
            z.writestr(name + "/draft_meta_info.json", json.dumps(
                dict(draft_name=name, draft_id="first", tm_duration=duration)))
            z.writestr(media, b"dummy for path test")

    def test_layouts_and_duplicate(self):
        for legacy in [True, False]:
            self.package(legacy)
            before = self.archive.read_bytes()
            check = place(self.archive, self.root, True)
            dest = Path(check["folder"])
            self.assertFalse(dest.exists())
            result = place(self.archive, self.root)
            self.assertEqual(result["tracks"], {"口播": 1})
            data = json.loads((dest / "draft_content.json").read_bytes())
            video = Path(data["materials"]["videos"][0]["path"])
            self.assertEqual(video, dest / "media/speech.mp4")
            self.assertEqual(video.read_bytes(), b"dummy for path test")
            with self.assertRaises(FileExistsError):
                place(self.archive, self.root)
            self.assertEqual(before, self.archive.read_bytes())

    def test_reject_bad_entries(self):
        link = ZipInfo("media/cover.jpg")
        link.external_attr = (stat.S_IFLNK | 0o777) << 16
        for bad in ("../bad", "media/../bad", "media/CON.mp4", "/escape", link):
            self.package()
            with ZipFile(self.archive, "a") as z:
                z.writestr(bad, b"invalid")
            with self.assertRaises(ValueError):
                place(self.archive, self.root)
            self.assertEqual(list(self.root.iterdir()), [self.root / "old"])

    def test_invalid_timeline_or_external_reference(self):
        for options in (dict(duration=500), dict(duration=2000), dict(stray=True)):
            self.package(**options)
            with self.assertRaises(ValueError):
                place(self.archive, self.root)
        self.assertEqual(list(self.root.iterdir()), [self.root / "old"])

    def test_linked_root(self):
        self.package()
        link = self.root.parent / "alias"
        try:
            link.symlink_to(self.root, target_is_directory=True)
        except OSError:
            self.skipTest("This account cannot create directory links")
        with self.assertRaises(ValueError):
            place(self.archive, link)


if __name__ == "__main__":
    unittest.main()
