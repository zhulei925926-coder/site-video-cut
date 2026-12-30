# 多客户口播剪辑

适合处理真人口播和设计讲解。按客户选取身份、字幕、配乐与音效风格，在本地预览配图和文案，再输出 MP4 和可编辑的剪映专业版草稿。每位客户可以有多套风格，切换默认值仅影响以后新建的项目。

## 选择你的系统

| 设备 | 下载 v2.3.0 | 首次运行 |
| --- | --- | --- |
| 剪辑师的 Windows x64 电脑 | [Windows 版 ZIP](https://github.com/zhulei925926-coder/site-video-cut/releases/download/v2.3.0/site-video-cut-WorkBuddy-Windows-x64-2.3.0.zip) | 64 位 Python，建议 3.11 或 3.12 |
| Mac mini、MacBook 等 Mac | [macOS 版 ZIP](https://github.com/zhulei925926-coder/site-video-cut/releases/download/v2.3.0/site-video-cut-WorkBuddy-macOS-2.3.0.zip) | 建议 Python 3.11 或 3.12，Apple 芯片使用原生 ARM64 版本 |

两个包共用剪辑和自检程序。每台电脑只选对应的一个，保持压缩状态，直接导入国内版 WorkBuddy。已配置好通用版的用户可继续使用。客户档案和素材单独保管，换机后请重新准备本机环境。

先安装 [Python](https://www.python.org/downloads/)，在 WorkBuddy 里选择一个可信的本地工作文件夹，导入后发送这句话。

> 调用 site-video-cut，准备当前工作区的剪辑环境，允许联网安装本地依赖。用两位虚构客户各试剪一条，报告系统、版本、预览、成片和临时草稿的检查结果。不要读取我的客户素材或写入剪映草稿箱。

如只想检查已有环境，告诉助手「只检查本机剪辑环境，不安装依赖」。双平台包分别使用工作区的 `.sitecut-win` 和 `.sitecut-mac`。初次准备需要联网和执行本地脚本的权限。试剪只能验证程序，剪映客户端还需打开草稿试改、导出。

## 使用

- 腾讯 WorkBuddy 国内版可按[官方导入说明](https://www.workbuddy.cn/docs/workbuddy/From-Beginner-to-Expert-Guide/Function-Description/Skills-Market)在「技能 → 添加技能 → 上传技能」选择 WorkBuddy 安装包。用源码时先运行 `python tools/package_studio.py` 生成安装包。
- 支持本地技能目录的其他助手可使用 `skills/site-video-cut`。先看[环境与自检](skills/site-video-cut/references/portable.md)，用有本地文件和脚本权限的任务。Python 依赖单独安装。
- 对助手说「新建客户小林，代号 lin，口播风格用青色重点字，先不配乐」。继续说「用小林默认风格整理这条口播，先给我分镜和缺图清单」。档案与单片字段见[项目指南](skills/site-video-cut/references/projects.md)。

## 范围

所有客户从有声原片建项目，保留主片的显示分辨率和帧率。草稿附带原始媒体。可变帧率素材在时间线上按标称帧率合成。最终视频需要重新编码，位深、色彩或帧率无法可靠保留时停止并说明。听辨、选镜、查水印和使用授权要结合执行环境与人工核对。短片自检不涵盖 Windows 剪映实机。私有档案与交接包务必单独保管。

## 交付自检

使用 `render` 交付后打开同一目录的 `审片.html`，点击问题时间点查看成片，或读 `交付自检.md`。已有输出可用 `audit` 复核。遇到阻断会停止自动导入，技术检查未发现阻断时仍需按 [审片要求](skills/site-video-cut/references/review.md) 看听复核。

## 验证和打包

如需在交付时把新草稿及其素材写到本机剪映的草稿目录，核实目录并退出剪映后，在 `render` 后加 `--draft-root` 和完整目录路径。已有交接包可直接导入，无需重剪。详见[本机草稿写入与验收](skills/site-video-cut/references/portable.md#把可编辑草稿写到本机)。写入文件后须用对应版本的剪映确认能打开并编辑。

在已安装依赖的本地环境执行以下命令。

```text
python -B -m unittest discover -s tests -v
python -B skills/site-video-cut/scripts/studio_smoke.py
python -B tools/package_studio.py
```

打包只收录指定的源文件和空白模板。`发布包` 中的 WorkBuddy 压缩包用于本地导入，GitHub 压缩包用于解压后管理源码。双平台打包工具见 main 分支，原 v2.3.0 标签保留首次发布的通用版。通过 Actions 手动运行 WorkBuddy platform check 可以在 Windows 和 macOS 上分别测试本机包。公开仓库只放通用程序，不带客户目录、原片、样片和个人配置。
