"""First run for a single WorkBuddy platform. Requires only the standard library."""
import argparse
import json
import os
from pathlib import Path
import platform
import stat
import subprocess
import sys

# The packager replaces these two constants inside the platform ZIP.
TARGET = "unpackaged"
VERSION = "unpackaged"
SCRIPTS = Path(__file__).resolve().parent


def require(condition, message):
    if not condition:
        raise ValueError(message)


def environment(root, install):
    win = TARGET == "win32"
    require(TARGET in ("win32", "darwin") and TARGET == sys.platform,
            "系统不匹配。请按本机系统重新选择 Windows x64 或 macOS 版技能。")
    require(sys.version_info >= (3, 9) and sys.maxsize > 2**32,
            "请先安装 64 位 Python，推荐 3.11 或 3.12。")
    machine = platform.machine().lower()
    require(machine in (("amd64", "x86_64") if win else ("arm64", "x86_64")),
            "请使用 Windows x64 或 Mac 的原生 64 位 Python。")
    require(root.is_absolute() and root.is_dir(), "请指定已有工作区的完整路径。")
    root = root.resolve(strict=True)
    require(root != root.parent and not root.is_relative_to(SCRIPTS.parent),
            "请使用技能安装目录之外的独立工作区，勿选磁盘根目录。")
    env = root / (".sitecut-win" if win else ".sitecut-mac")
    marker = env / "sitecut.json"
    exe = env / ("Scripts/python.exe" if win else "bin/python")
    signature = {"tool": "site-video-cut", "version": VERSION, "system": TARGET,
                 "location": str(root), "machine": machine}
    if not os.path.lexists(env):
        require(install, "此工作区没有本机环境。需要准备依赖时请使用 --install。")
        env.mkdir()
        with marker.open("x", encoding="utf-8") as f:
            json.dump(signature, f)
    require(env.is_dir() and not env.is_symlink() and env.resolve() == env
            and not getattr(env.lstat(), "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
            and marker.is_file() and not marker.is_symlink() and marker.resolve() == marker
            and json.loads(marker.read_text(encoding="utf-8")) == signature,
            "检测到其他环境或工作区已移动。请在新工作区准备依赖，原环境已保留。")
    if install and not exe.is_file():
        subprocess.run([sys.executable, "-I", "-m", "venv", str(env)], check=True)
    require(exe.is_file() and (env / "pyvenv.cfg").is_file(), "本地环境不完整，请用 --install 准备依赖。")
    return exe


def main():
    cli = argparse.ArgumentParser(description="检查或准备当前工作区的剪辑环境")
    cli.add_argument("--workspace", type=Path, required=True, help="可信项目工作区的完整路径")
    cli.add_argument("--install", action="store_true", help="在工作区创建独立环境并联网安装依赖，完成后试剪")
    cli.add_argument("--smoke", action="store_true", help="用两位虚构客户完整试剪")
    args = cli.parse_args()
    exe = environment(args.workspace, args.install)
    pip = [str(exe), "-I", "-X", "utf8", "-m", "pip", "--require-virtualenv", "--disable-pip-version-check"]
    if args.install:
        print("正在准备独立的剪辑环境…", file=sys.stderr, flush=True)
        subprocess.run([*pip, "install", "--only-binary=:all:", "-r", str(SCRIPTS / "requirements.txt")],
                       stdout=sys.stderr, check=True)
    subprocess.run([*pip, "check"], stdout=sys.stderr, check=True)

    def run(filename, *params):
        command = [str(exe), "-E", "-s", "-B", "-X", "utf8", str(SCRIPTS / filename), *params]
        return json.loads(subprocess.check_output(command, encoding="utf-8", cwd=SCRIPTS))

    doctor = run("studio.py", "doctor")
    require(doctor["system"] == TARGET and doctor["version"] == VERSION, "安装包、系统或程序版本不一致。")
    result = {"python_exe": str(exe), "studio": str(SCRIPTS / "studio.py"),
              "machine": platform.machine(), "doctor": doctor}
    if args.install or args.smoke:
        smoke = result["smoke"] = run("studio_smoke.py")
        require(smoke["status"] == "ok" and all(smoke[k] == 2 for k in
                ("clients", "previews", "movies", "drafts", "local_drafts")), "双客户试剪未完成。")
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8")
    try:
        main()
    except (ValueError, KeyError, OSError, subprocess.CalledProcessError) as exc:
        sys.exit(f"剪辑环境检查未通过。{exc}")
