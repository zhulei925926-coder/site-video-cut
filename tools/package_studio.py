"""Make deterministic, source-only archives. Never enumerate private workspaces."""
from pathlib import Path
import ast
import json
import re
from tempfile import TemporaryDirectory
from zipfile import ZipFile, ZipInfo, ZIP_DEFLATED

ROOT = Path(__file__).resolve().parent.parent
SKILL = ROOT / "skills/site-video-cut"
OUT = ROOT / "发布包"
SCRIPTS = ("cut", "titles", "interview", "interview_draft", "studio",
           "studio_config", "studio_plan", "studio_ass", "studio_preview",
           "studio_render", "studio_draft", "studio_smoke", "import_jianying",
           "studio_review","studio_signal","studio_listen","studio_qc","studio_qc_draft")
FILES = ["SKILL.md", "scripts/requirements.txt", "templates/style.json",
         "templates/project.json","references/legacy.md","references/projects.md",
         "references/portable.md","references/review.md"] + ["scripts/" + name + ".py" for name in SCRIPTS]


def read(base, name):
    path = base / name
    if path.resolve(strict=True) != path:
        raise ValueError(f"打包入口不能是链接 {path}")
    s = path.read_text(encoding="utf-8")
    if any(marker in s for marker in ("/"+"Users/", "/private/"+"tmp/",
                                         "C:"+"\\Users\\", str(Path.home())+"/")):
        raise ValueError(f"请检查 {name} 中的本机路径")
    if name.endswith(".py"):
        ast.parse(s, filename=name)
    if name.endswith(".json"):
        json.loads(s)
    return s


def write_archive(filename, files):
    dest = OUT / filename
    with TemporaryDirectory(dir=OUT) as tmp:
        stage = Path(tmp) / filename
        with ZipFile(stage, "x") as z:
            for path, content in sorted(files.items()):
                info = ZipInfo(path)
                info.create_system = 3
                info.external_attr = 0o100644 << 16
                z.writestr(info, content.encode("utf-8"), compress_type=ZIP_DEFLATED)
        with ZipFile(stage) as z:
            if z.testzip() or set(z.namelist()) != set(files):
                raise ValueError("打包校验失败")
        if dest.exists() and dest.read_bytes() != stage.read_bytes():
            raise FileExistsError(f"此版本已有不同的包，请先升级版本号或移走旧包 {dest}")
        if not dest.exists():
            stage.rename(dest)
    print(f"{dest.name}  {len(files)} files")


def build():
    skill = {name:read(SKILL, name) for name in FILES}
    version = re.search(r'^VERSION = "([0-9]+\.[0-9]+\.[0-9]+)"$',
                        skill["scripts/studio_config.py"], re.M)[1]
    wb = dict(skill)
    _, meta, body = skill["SKILL.md"].split("---\n", 2)
    extra = f"""display_name: 多客户口播剪辑
display_name_en: Multi-client video editing and review
description_zh: 管理不同客户的剪辑风格，审阅口播配图和字幕，生成 MP4 及剪映专业版草稿，按时间码自检并复核已有成片。
description_en: Manage editing styles by client, review a storyboard, and export and audit an MP4 and a Jianying draft.
version: "{version}"
author: "site-video-cut"
examples_zh:
  - "新建客户小林，用白字和青色重点词，先不配乐。"
  - "用当前客户的默认风格生成分镜预览，列出缺图。"
  - "复检指定的成片和剪映交接包，按时间码列出问题，不重新剪片。"
"""
    wb["SKILL.md"] = "---\n" + meta + extra + "---\n" + body
    skill["agents/openai.yaml"] = read(SKILL, "agents/openai.yaml")
    source = {"skills/site-video-cut/" + k:v for k,v in skill.items()}
    for name in ("README.md",".gitignore","tools/package_studio.py","tests/test_studio.py",
                 "tests/test_import_jianying.py","tests/test_signal.py","tests/test_qc_draft.py","tests/test_delivery.py"):
        source[name] = read(ROOT,name)
    OUT.mkdir(exist_ok=True)
    write_archive(f"site-video-cut-WorkBuddy-{version}.zip",
                  {"site-video-cut/"+k:v for k,v in wb.items()})
    write_archive(f"site-video-cut-GitHub-{version}.zip", source)


if __name__ == "__main__":
    build()
