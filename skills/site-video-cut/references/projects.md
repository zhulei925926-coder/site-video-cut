# 客户、风格和单片

命令中的目录换成工作区实际位置。称呼支持中文。代号长 1 至 56 位，开头用数字或小写英文字母，其余可加横线和下划线，避开 Windows 保留名。客户、风格和项目代号各自独立。文件为 UTF-8 JSON，时间一律为整数毫秒。不要把任何客户资料写进技能目录。

## 操作示例

以下例子使用虚构客户，命令省略解释器和脚本路径。

```text
--root "客户" list
--root "客户" init demo-01 "示例讲师" --bio "室内设计师"
--root "客户" show @demo-01
--root "客户" styles @demo-01
--root "客户" copy-style @demo-01 walkthrough-v2 --title "现场讲解" --style default-v1
--root "客户" show @demo-01 --style walkthrough-v2
--root "客户" set-default @demo-01 walkthrough-v2
--root "客户" export-styles @demo-01
--root "客户" new @demo-01 room-01 "相机原片.mov" --style default-v1
--root "客户" scan @demo-01 room-01
```

新建客户从空白模板开始，目录下有 `client.json`、`styles`、`assets`、`projects` 和 `outputs`。相同显示名要用 `@代号`。`list` 会标明损坏的档案。`new` 将原片原样复制到 `projects/room-01/media` 并创建 `project.json`，同名项目不会覆盖。新片固定使用当时选中的风格编号。切换默认版本不会重写旧项目。直接改旧风格文件会影响所有引用它的项目再次出片，长期调整请创建新版本，新音频也用新文件名。已交付目录保留本次使用的设置快照。

## 风格怎么写

参照 `templates/style.json` 保留各个字段。分辨率与帧率始终由主片决定。竖屏版式以 1080×1920 为坐标基准，尺寸、字号、位置和配图高度按实际输出比例适配。

- `direction` 逐项写自然语言剪辑标准，由执行任务的助手在选镜、断句和试听时应用。脚本不会从这些文字自动听写或选图。
- `visual` 以下参数会作用于输出。`show_name` 和 `show_bio` 控制身份，文本来自 `client.json` 中的 `name` 和 `byline`。`name_x/name_y` 控制位置。`font/serif` 分别给出每个系统已装的字体名。颜色使用 `#RRGGBB`。`emphasis` 用 `bold`、`color` 或 `none`。`caption_y` 与 `card_caption_y` 按画面顶端向下量，`max_chars` 最多 24 字。`cover_ms` 设置片头封面占用时长，`zoom` 为推近倍率，`photo_label` 为全片配图标识。单片若混合实拍和示意，不得给实景套用虚假归属。
- `visual.caption_size`、`name_size`、`bio_size` 和 `chapter_size` 分别控制主字幕、姓名、简介和章节标题。剪映中仍显小时可单独设置 `visual.draft_text_scale`，取值 1 到 2，省略或为 1 时沿用原草稿换算。大于 1 时在草稿中按可用宽度限制放大，校正左对齐，不改变观看版。换设备时实播核对长句和总览，尤其检查字体替换导致的换行。
- `music` 留空表示不用配乐，或填写相对本客户 `assets` 的 WAV、MP3、M4A、AAC 或 FLAC 文件。`music_volume` 为线性倍率 0 至 2，音乐较短时自然收尾。`sounds` 以音效代号索引。示例 `{"click":{"file":"click.wav","label":"轻响","peak_ms":18,"volume":0.25}}`。峰值偏移为主要响声距文件开头的毫秒数。文件仅用本客户获准的 WAV。所有路径用正斜杠，不允许越级、绝对路径或软链接。

## 单片怎么填

先留好原件，调整新建的 `projects/单片代号/project.json`。`keep` 是原片有序保留区间。其余时间全部按剪完的成片计算，左闭右开，同类区间依次排列、互不重叠，最短 40 毫秒。示例假定文件至少 6 秒，配图仅作字段说明，需另备真实可用照片。

```json
{
  "schema": 1, "client": "demo-01", "project": "room-01",
  "style_id": "default-v1", "source": "speech.mp4",
  "keep": [[0,2500],[3500,6000]], "push": [[2500,5000]],
  "cover": ["先看空间","再看细节"],
  "cues": [[100,1500,"第一步看*动线*"],[1500,3600,"过道能不能走通"]],
  "chapters": [{"id":"part-1","start":1500,"end":4000,"title":"一、看动线"}],
  "card": {"id":"overview","start":100,"end":1500},
  "photos": [{"id":"aisle","start":1700,"end":3500,"file":"aisle.jpg",
              "tag":"过道","height":1440,"focus":0.5,
              "credit":"请换成实际拍摄方或原图网址","watermark_free":false,"use_checked":false}],
  "review": ["00:02 核对过道是否清楚可见"]
}
```

1. `source`、配图及总览底图是本单片 `media` 下的相对文件名。保留 `new` 生成的客户、项目、源文件及选择的风格编号。禁止将上一条片的标题、章节、素材与台词时间照搬到下一条。
2. `push` 必须对齐成片的口播剪点。`cover` 可为零至两行，显示时占用开头画面，不延长时间线，字幕与配图应避开。`cues` 每项依次为开始、结束、字幕，可追加第四项指定纵坐标。重点词用成对星号。留在清单画面内的字幕至少下移至 1490。
3. `chapters` 每条包含简短标题，清单按这些标题自动排版。没有总览用 `card: null`。单页支持 1 至 10 条，禁止与章节标题或图片同时显示。可用 `art` 指定本片专用的 按 1080∶1280 比例制作的高清 PNG 无文字底图，并为右侧文字留白。
4. `photos` 接受 JPG、PNG。`height` 为 400 到 1920 之间的偶数，较小时上下补模糊背景。`focus` 从左 0 到右 1。`tag` 为配图说明。可选 `ratio` 取 0 无装饰，1 至 3 用于逐步展示 60/30/10 色彩比例线。`credit` 必填。`watermark_free` 需逐张查看原图再置为 true，未通过会阻止预览和渲染。`use_checked` 仅在实际用途核实后改为 true，否则只能预览。退稿直接从计划去掉，缺口写进 `review`。
5. 配图、清单、章节必须使用全片唯一的 `id`。配图不能叫 `card`。单张图片可设 `photo_label` 覆盖风格标识，例如资料封面用「清单示意」，本人项目实拍可用空字符串。核对真实归属，不冒充项目。可给事件加 `"sound":"click"`，脚本按画面入点所在帧减去声音前导时间，另可指定该次 `volume`。单片可覆盖 `music`、`music_volume`、`show_identity`、`sound_enabled`。只调整本片字幕样式时可另复制一版风格并在本片指定。

```text
--root "客户" check @demo-01 room-01
--root "客户" preview @demo-01 room-01
--root "客户" render @demo-01 room-01 --win-root "D:/SiteCut/demo-01/room-01"
```

每次预览或交付创建单独输出目录，位置见返回的 `output`。预览提供 `分镜预览.html`，呈现原图缩略图和口播关系，无法判断最终裁切与响度。`render` 产生 `mix.mp4`、`captions.srt`、`cover.jpg` 和 `Windows-Jianying.zip`。`settings.json` 和 `report.json` 仅供内部复核。

多客户流程的交付物还包括 `交付自检.md`、`审片.html` 和 `qc.json`。复查命令及结果含义见 [审片规定](review.md)。检查页和项目快照只供内部，保留它们相对观看版的目录位置。
