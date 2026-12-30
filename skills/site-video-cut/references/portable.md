# 本机安装与换机检查

技能目录是含 `SKILL.md` 的目录。客户根目录属于工作区。把脚本和客户目录传成各自的完整路径，含空格时加引号。不要依赖当前脚本的启动位置，不要把客户复制到安装目录。导入技能不会替代 Python 本地依赖安装。

## 腾讯 WorkBuddy 国内版

在桌面端「技能 → 添加技能 → 上传技能」选择本地技能包并启用。若从代码仓库取得源码，优先选发布附件中名称带 WorkBuddy 的安装包。不要把整个仓库或内部客户包当作技能上传。官方说明见 [添加与管理技能](https://www.workbuddy.cn/docs/workbuddy/From-Beginner-to-Expert-Guide/Function-Description/Skills-Market) 和 [技能包结构](https://open.workbuddy.cn/docs/skill)。

在本地任务中选择项目工作区，检查是否可以读取技能脚本和所选素材、在项目下创建文件及运行本机 Python。没有执行权限时指出受限环节，仍可整理选图、文案、剪辑计划与缺口。公司设备使用团队允许的依赖源。音视频渲染不依赖专属云接口，宿主的识别、网页搜索和文件权限另行确认。

## 环境

使用 Python 3.9 或更高版本，建议 3.11 或 3.12 和独立虚拟环境。有可用环境先执行 `doctor`，无需重复安装。命令在项目工作区执行，示例中 `skills/site-video-cut` 换成真正的技能目录。临时目录和工作区需有足够空间，Windows 尽量使用短路径。剪映交接用实际可写盘符下项目专用的解压目录，如 C:/SiteCut/demo/ep-01，避开个人目录和云盘。未指定 --win-root 时，本机 Windows 使用客户根目录所在盘符，其他平台跨机预设 D 盘，交接前核对。

### macOS

```sh
python3 -m venv .venv
.venv/bin/python -m pip install -r "skills/site-video-cut/scripts/requirements.txt"
.venv/bin/python -B "skills/site-video-cut/scripts/studio.py" doctor
.venv/bin/python -B "skills/site-video-cut/scripts/studio_smoke.py"
.venv/bin/python -B "skills/site-video-cut/scripts/studio.py" --root "客户" list
```

### Windows PowerShell

```powershell
py -3 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r "skills/site-video-cut/scripts/requirements.txt"
.\.venv\Scripts\python.exe -B "skills/site-video-cut/scripts/studio.py" doctor
.\.venv\Scripts\python.exe -B "skills/site-video-cut/scripts/studio_smoke.py"
.\.venv\Scripts\python.exe -B "skills/site-video-cut/scripts/studio.py" --root "客户" list
```

`doctor` 核对 Python、媒体库和 FFmpeg。可通过 `IMAGEIO_FFMPEG_EXE` 指向已安装的兼容 FFmpeg。`studio_smoke.py` 仅使用临时测试图、低电平测试音和瞬态声，检查两位虚构客户的预览、成片、草稿和隔离。看到 `"status": "ok"` 仅说明本机脚本测试通过。切换系统时还要检查本机实际中文字形和是否出现方框。不能把只有脚本的测试写成在 WorkBuddy 或剪映内通过。

## 从私有目录恢复

仅恢复获准的那个客户。解压后应为 `客户/客户代号/client.json`，同级含 `styles`、`assets`。如果目标已存在，先在新目录核对版本，避免合并覆盖。只迁风格不会带来历史项目。需要旧项目时单独取得对应 `projects/单片代号` 和媒体。严禁分享整个客户根目录、历史片、风格快照或带未采用口播的草稿到公共仓库。

## 口播输入与交付

使用带声音的 MP4、MOV 或 M4V 相机原片。直接将文件传给 `new`，由脚本解析旋转信息、显示宽高和精确帧率。保留原文件。预览和转写可以使用代理，剪映主轨及最终渲染必须回到原始媒体。对旧项目先核对原片，避免把从前生成的低分辨率副本当作源文件。

用 `check` 核对主片规格。相机若为可变帧率，剪映与成片用标称帧率，保留原文件的逐帧时戳。成片按主片画幅和帧率重新编码，编码器和码率可能变化。高分辨率需要更多临时磁盘空间。能力不足就报告原因和未生成的输出，不能替用户选择低画质。导入剪映后检查实际的画面方向、项目帧率和导出设置。以源文件为准核对一次导出的短片。

## 把可编辑草稿写到本机

仅用于本工具生成的可信交接包，包含完整原片和可能未采用的对话。先在剪映专业版设置里核实实际草稿目录，保存当前项目并退出剪映。使用本机完整路径，避免选云同步目录、客户工作区、程序目录或链接。Mac 和 Windows 各用自己的草稿位置。只有用户要求写入时才执行。

新成片在原有 `render` 命令后加 `--draft-root "本机草稿目录完整路径"`。它会在成片和交接包通过检查后，写入独立草稿和本地素材。若仅草稿写入失败，可保留已输出的成片和包，单独重试下面的步骤。跨机时只向负责该项目的剪辑师交接素材。

已有交接包可在目标设备上直接执行，无需渲染。第一行只检查。第二行写入新草稿，不覆盖同名文件。Windows 可将 python3 换成 py -3。

```text
python3 -B "scripts/import_jianying.py" "Windows-Jianying.zip" --draft-root "本机草稿目录完整路径" --check
python3 -B "scripts/import_jianying.py" "Windows-Jianying.zip" --draft-root "本机草稿目录完整路径"
```

核对返回的目录名，重新打开剪映，在草稿页找到并打开它。此工具不操作剪映窗口和全局索引。若客户端未列出或提示不兼容，记录版本和现象，保留原交接包，勿反复写入。Windows 也可按包内说明手动解压并复制草稿，保留原媒体位置。不要两种方法同时操作同一份草稿。

剪映版本、字体和本机差异必须用试片验证。核对姓名、照片、清单、字幕、音效，改一条文字、换一张图、导出一小段复看。观看版有独立的装饰、混音和字体处理。剪映封面作为静态图片可整体替换。

## 剪辑师内部交接包

如收到带 `01-Setup.cmd` 的可信团队包，先解压外层到新目录。安装 64 位 Python 3.11 或 3.12，按随包说明运行准备程序。WorkBuddy 只导入内层工具 ZIP。新任务选择外层解压目录，用其中的 `.venv/Scripts/python.exe`、`site-video-cut/scripts/studio.py` 和 `客户` 三个本地路径。核实 doctor 与 show 的实际版本再开工。禁止把整个交接包作为技能上传。客户的音频授权、网络和文件权限按团队实际情况确认。
