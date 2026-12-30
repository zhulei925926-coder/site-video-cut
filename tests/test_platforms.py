"""Check both WorkBuddy packages without installing dependencies or using client media."""
from pathlib import Path
import re
import subprocess
import sys
from tempfile import TemporaryDirectory
from unittest import TestCase, main, skipUnless
from unittest.mock import patch
from zipfile import ZipFile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
import package_studio as pkg

CONFIG = (pkg.SKILL / "scripts/studio_config.py").read_text(encoding="utf-8")
VERSION = re.search(r'^VERSION = "([\d.]+)"$', CONFIG, re.M)[1]
PREFIX = "site-video-cut/"
PLATFORMS = {"Windows-x64": "Windows", "macOS": "macOS"}


class PlatformBundles(TestCase):
    def setUp(self):
        temp = TemporaryDirectory(prefix="双端 测试 ")
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name).resolve()
        self.out = self.base / "first"
        with patch.object(pkg, "OUT", self.out):
            pkg.build()

    def pack(self, target=""):
        label = target + "-" if target else ""
        return self.out / f"site-video-cut-WorkBuddy-{label}{VERSION}.zip"

    def contents(self, target, names):
        with ZipFile(self.pack(target)) as z:
            self.assertIsNone(z.testzip())
            self.assertCountEqual(z.namelist(), [PREFIX + n for n in names])
            return {n: z.read(PREFIX + n) for n in names}

    def test_platform_archives(self):
        common = self.contents("", pkg.FILES)
        common.pop("SKILL.md")
        extra = {"scripts/setup_platform.py", "references/platform.md"}
        for target, name in PLATFORMS.items():
            with self.subTest(target=target):
                files = self.contents(target, set(pkg.FILES) | extra)
                self.assertEqual({k: files[k] for k in common}, common)
                meta = files["SKILL.md"].decode().split("---\n", 2)[1]
                self.assertRegex(meta, r"(?m)^name: site-video-cut$")
                self.assertRegex(meta, rf"(?m)^display_name: .*{name}")
                self.assertIn(f'version: "{VERSION}"', meta)
                for path in files:
                    self.assertRegex(path, r"^(SKILL\.md|scripts/(\w+\.py|requirements\.txt)|"
                                           r"references/[\w-]+\.md|templates/(style|project)\.json)$")

    def test_reproducible(self):
        other = self.base / "second"
        with patch.object(pkg, "OUT", other):
            pkg.build()
        for target in ("", *PLATFORMS):
            path = self.pack(target)
            self.assertEqual(path.read_bytes(), (other / path.name).read_bytes())

    @skipUnless(sys.platform in ("darwin", "win32"), "Requires macOS or Windows")
    def test_wrong_platform_stops_before_install(self):
        work = self.base / "空 工作区"
        work.mkdir()
        with ZipFile(self.pack("macOS" if sys.platform == "win32" else "Windows-x64")) as z:
            z.extractall(self.base)
        setup = self.base / PREFIX / "scripts/setup_platform.py"
        run = subprocess.run([sys.executable, "-I", "-B", "-X", "utf8", str(setup),
                              "--workspace", str(work), "--install"], cwd=self.base,
                             capture_output=True, encoding="utf-8", timeout=15)
        self.assertNotEqual(run.returncode, 0)
        self.assertIn("系统不匹配", run.stdout + run.stderr)
        self.assertEqual(list(work.iterdir()), [])


if __name__ == "__main__":
    main()
