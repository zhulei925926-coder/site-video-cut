"""End-to-end QC failures must keep evidence and must not install the draft."""
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from unittest import TestCase, main
from unittest.mock import patch

import numpy as np
from PIL import Image

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"skills/site-video-cut/scripts"))
import studio
from studio_qc import legacy_qc
from studio_listen import _match, inspect_mix
from studio_smoke import ffmpeg
from studio_config import save,load


class Delivery(TestCase):
    def setUp(self):
        scratch=TemporaryDirectory(prefix="审核 有空格 ")
        self.addCleanup(scratch.cleanup)
        self.base=Path(scratch.name).resolve()
        self.root=self.base/"客户"

    def run_cli(self,*args):
        return studio.main(["--root",str(self.root),*map(str,args)])

    def setup_project(self, muted=False):
        movie=self.base/"测试样片.mp4"
        src="anullsrc=d=2:r=48000" if muted else "anoisesrc=d=2:r=48000:a=0.2:seed=77"
        ffmpeg("-f","lavfi","-i","color=gray:s=360x640:r=25:d=2",
               "-f","lavfi","-i",src,"-c:v","libx264","-c:a","aac",movie)
        self.run_cli("init","test","演示")
        path=self.run_cli("new","test","ep",movie)["project"]
        plan=load(path)
        Image.new("RGB",(128,256),"red").save(path.parent/"media/example.png")
        plan.update(keep=[[0,900],[1100,2000]], cues=[[0,900,"两条规律"],[900,1800,"清单"]],
                    review=["00:01 检查 <script>1</script>"],
                    photos=[dict(id="photo",file="example.png",start=200,end=780,photo_label="清单示意",
                                 credit="合成",watermark_free=True,use_checked=True)])
        save(path,plan,True)
        return path

    def test_real_render_and_reaudit(self):
        path=self.setup_project()
        check=self.run_cli("check","@test","ep")
        self.assertEqual({i["item"] for i in check["preflight"]},
                         {"项目待核","配图清晰度","枚举数量","资料画面"})
        result=self.run_cli("render","test","ep")
        folder=result["output"]
        self.assertTrue(folder.name.startswith("render-"),result["qc"])
        report=load(folder/"qc.json")
        self.assertFalse(report["summary"]["manual_approved"])
        self.assertEqual(report["signal"]["decoded_frames"],45)
        self.assertEqual(report["draft"]["matched_files"],2)
        self.assertFalse(report["signal"]["image_checks"][0]["review"])
        self.assertEqual(len(report["mix"]["voice_samples"]),2)
        self.assertIn("清单示意",(folder/"interview.ass").read_text(encoding="utf-8"))
        page=(folder/"审片.html").read_text(encoding="utf-8")
        self.assertIn('src="mix.mp4"',page)
        self.assertNotIn("<script>1</script>",page)
        self.assertIn("&lt;script&gt;",page)
        original=(folder/"qc.json").read_bytes()
        def again():
            return self.run_cli("audit","@test","ep","--run",folder.name)
        with patch("studio.master",side_effect=AssertionError("不要重剪")):
            audited=again()
            self.assertEqual(audited["qc"]["blocked"],0)
            self.assertIn('src="../mix.mp4"',(audited["output"]/"审片.html").read_text(encoding="utf-8"))
            (folder/"captions.srt").write_text("错版",encoding="utf-8")
            second=again()
            self.assertEqual(second["qc"]["blocked"],1)
            self.assertNotEqual(second["output"],audited["output"])
            self.assertEqual((folder/"qc.json").read_bytes(),original)
            (folder/"mix.mp4").unlink()
            self.assertGreaterEqual(again()["qc"]["blocked"],2)
        plan=load(path)
        plan["cues"][0][2]="别的台词"
        save(path,plan,True)
        with self.assertRaisesRegex(ValueError,"快照"):
            again()
        with self.assertRaises(ValueError):
            self.run_cli("audit","@test","ep","--run","../outside")

    def test_silence_blocks_auto_import(self):
        self.setup_project(muted=True)
        target=self.base/"草稿"
        target.mkdir()
        res=self.run_cli("render","test","ep","--draft-root",target)
        self.assertTrue(res["output"].name.startswith("blocked-"))
        self.assertFalse(list(target.iterdir()))
        self.assertNotIn("local_draft",res)
        self.assertIn("全片静音",(res["output"]/"交付自检.md").read_text(encoding="utf-8-sig"))

    def test_actual_misalignment(self):
        sample=np.random.default_rng(1).normal(0,.1,16000).astype(np.float32)
        delayed=np.r_[np.zeros(640),sample[:-640]]
        m=dict(keep=[[0,2000]],duration=2000,video=dict(fps="30/1"),source="original",
               music="",photos=[],chapters=[],card=None,effects=[])
        with patch("studio_listen._pcm",side_effect=[delayed,sample]):
            result=inspect_mix(m,"output")
        self.assertEqual(result["metrics"]["voice_samples"][0]["offset_ms"],80)
        self.assertTrue(any(i["level"]=="block" and i["item"]=="原声偏移" for i in result["issues"]))
        self.assertIsNone(_match(np.zeros(1000),sample,0))

    def test_changed_movie(self):
        self.setup_project()
        result=self.run_cli("render","test","ep")
        out=result["output"]
        movie=out/"mix.mp4"
        replacement=out/"new.mp4"
        ffmpeg("-i",movie,"-vf","drawbox=0:0:iw:ih:blue:t=fill","-c:v","libx264","-c:a","copy",replacement)
        replacement.replace(movie)
        second=self.run_cli("audit","test","ep","--run",out.name)
        problems=load(second["output"]/"qc.json")["issues"]
        self.assertTrue({"成片版本","配图入点"}<={i["item"] for i in problems})

    def test_invalid_windows_path_rejected_before_render(self):
        self.setup_project()
        with patch("studio.master",side_effect=AssertionError("应先检查路径")):
            with self.assertRaisesRegex(ValueError,"短路径"):
                self.run_cli("render","test","ep","--win-root","C:/"+"Users/test/Desktop/demo")

    def test_legacy_probe(self):
        path=self.setup_project()
        movie=path.parent/"media"/load(path)["source"]
        legacy_qc(movie,load(path)["source_spec"],2000)
        self.assertEqual(load(movie.parent/"自检-speech/qc.json")["signal"]["decoded_frames"],50)

    def test_denied_photo(self):
        path=self.setup_project()
        plan=load(path)
        plan["photos"][0]["use_checked"]=False
        save(path,plan,True)
        alert=next(x for x in self.run_cli("check","test","ep")["preflight"] if x["item"]=="用图范围")
        self.assertEqual([alert["level"],alert["at_ms"]],["block",200])
        with self.assertRaisesRegex(ValueError,"使用范围"):
            self.run_cli("render","test","ep")


if __name__=="__main__":
    main()
