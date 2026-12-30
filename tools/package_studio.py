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


def platform_package(wb, version, target):
    """Keep the import name and editing engine identical across machines."""
    win = target == "win32"
    label = "Windows x64" if win else "macOS"
    launcher = "py -3.12" if win else "python3"
    exe = ".sitecut-win/Scripts/python.exe" if win else ".sitecut-mac/bin/python"
    runtime = ("Windows x64 用 64 位 Python 3.12，已装 3.11 则用 py -3.11。没有 py 启动器时用核实过的 64 位 python。"
               if win else "Mac mini 等 Apple 芯片的 Mac 选原生 arm64 Python，Intel 机型选 x86_64。建议 Python 3.11 或 3.12。")
    editing = ("用工作区所在的本地盘符，给交接包选独立短路径。使用系统的微软雅黑和宋体或客户指定的 Windows 字体。"
               if win else "本机写入草稿时用剪映设置里的 macOS 绝对路径。包名 Windows-Jianying.zip 也可用于本机，导入器会重建本机媒体路径。仅跨机交接才需关心对方盘符。")
    setup = read(ROOT, "tools/setup_platform.py")
    for key, value in (("TARGET", target), ("VERSION", version)):
        old = f'{key} = "unpackaged"'
        if setup.count(old) != 1:
            raise ValueError(f"平台模板缺少唯一的 {key}")
        setup = setup.replace(old, f'{key} = "{value}"')
    ast.parse(setup)
    files = dict(wb)
    files["scripts/setup_platform.py"] = setup
    files["references/platform.md"] = f"""# {label} 本机准备 · {version}

{runtime} 不拷贝其他电脑的虚拟环境。用已获准的本地工作区和当前技能的绝对路径，替换下方两个占位路径。

首次安装依赖或明确要求准备环境时执行以下命令。只检查时去掉 --install，要离线试剪则改用 --smoke。

    {launcher} -I -B -X utf8 "技能目录/scripts/setup_platform.py" --workspace "工作区完整路径" --install

准备程序只在工作区创建独立环境，检查依赖并用临时素材试剪两条短片。安装需要联网。没有脚本权限或失败时保留报错，不要改系统 Python 或换用其他客户的环境。已单独配置好依赖的用户可以直接用原环境运行 doctor 和 studio_smoke.py。

检查 doctor.system 为 {target}，doctor.version 为 {version}。只有 smoke.status 为 ok 才可报告双客户试剪通过。后续用结果中的 python_exe 和 studio 路径，运行时保留 -B -X utf8。默认解释器相对于工作区为 {exe}。以工作区的「客户」为根目录，不写入技能目录。

{editing} 不把模板里的盘符当作本机路径。交付标准见 @references/review.md。导入草稿前读 @references/portable.md。试剪只写临时目录，不能证明 WorkBuddy 调用或剪映实机打开、改字、导出已通过。
"""
    _, meta, body = wb["SKILL.md"].split("---\n", 2)
    meta = meta.replace("Windows 剪映专业版", "本机剪映专业版").replace(
        "display_name: 多客户口播剪辑", f"display_name: 多客户口播剪辑 · {label}").replace(
        "display_name_en: Multi-client video editing and review", f"display_name_en: Multi-client video editing for {label}").replace(
        "新建客户小林，用白字和青色重点词，先不配乐。", "准备本机剪辑环境并做双客户试剪，不使用真实素材。")
    entry = f"""# 多客户口播剪辑 · {label}

本包适用于 {label}。首次使用、换机、准备依赖或做环境检查时，先读 @references/platform.md，使用其中的本机命令和独立解释器。确认本地系统与包匹配。只检查时不要联网安装。两种平台共用项目、风格和审片规则。"""
    files["SKILL.md"] = "---\n" + meta + "---\n" + body.replace("# 多客户口播剪辑", entry, 1)
    return {"site-video-cut/" + name: data for name, data in files.items()}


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
                 "tools/setup_platform.py","tests/test_platforms.py",".github/workflows/platform-check.yml",
                 "tests/test_import_jianying.py","tests/test_signal.py","tests/test_qc_draft.py","tests/test_delivery.py"):
        source[name] = read(ROOT,name)
    OUT.mkdir(exist_ok=True)
    write_archive(f"site-video-cut-WorkBuddy-{version}.zip",
                  {"site-video-cut/"+k:v for k,v in wb.items()})
    for target, label in (("win32", "Windows-x64"), ("darwin", "macOS")):
        write_archive(f"site-video-cut-WorkBuddy-{label}-{version}.zip",
                      platform_package(wb, version, target))
    write_archive(f"site-video-cut-GitHub-{version}-platforms.zip", source)


if __name__ == "__main__":
    build()
