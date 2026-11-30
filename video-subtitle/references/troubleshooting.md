# 故障排查与调参

下文 `$SKILL` 指本技能目录。运行时文件都在 `$SKILL/.runtime/`，不需要仓库外的路径。

## 环境

### 找不到模型目录

`subtitle.py` 按顺序找：`--models` → `$VIDEO_SUBTITLE_MODELS` → `$SKILL/.runtime/models`。
每个目录下必须同时有
`seaco-paraformer/`、`fsmn-vad/`（启用标点时还有 `ct-punc/`）。

确认目录里有 `model.pt`，而不只是配置：

```bash
ls "$SKILL/.runtime/models"/*/model.pt
```

### 没有 Python 依赖

```bash
"$SKILL/.runtime/venv/bin/python" -c "import funasr, torch; print(funasr.__version__, torch.__version__)"
```

失败时先运行 `bash "$SKILL/scripts/setup.sh" --check`，再运行 `bash "$SKILL/scripts/setup.sh"`。
环境需要 Python 3.10+、ffmpeg、约 3 GB 磁盘。

### 下载慢或中断

- 模型来自 ModelScope，不是 HuggingFace；用 `modelscope download` 可以断点续传。
- 重新执行 `setup.sh` 会跳过已有 `model.pt`，只补缺失部分。
- pip 慢时用镜像：`PIP_INDEX=https://mirrors.aliyun.com/pypi/simple/ bash "$SKILL/scripts/setup.sh"`。
- `model.pt` 大小约 944 MB（SeACo）、1.1 GB（ct-punc）；下载不完整时删除该目录重下。

## 转写

### 报错 “ffmpeg 抽音频失败”

- 视频没有音轨：`ffprobe -show_streams 视频.mp4 | grep codec_type`。
- 源文件损坏或路径含特殊字符：先 `ffmpeg -i` 手动验证。
- 网络盘/权限问题：把视频复制到本地再跑。

### 识别结果为空

纯音乐、无人声、音量过低或 VAD 把整段判成静音。先确认音频有声音：

```bash
ffplay 视频.mp4    # 或 mpv
ffmpeg -i 视频.mp4 -af volumedetect -f null - 2>&1 | grep mean_volume
```

### 长视频看起来卡住

`model.generate` 是阻塞调用，90 分钟视频在 16 核 CPU 上约 5–7 分钟，
期间只在开始/结束打印。不要中断；中断后中间音频保留，重跑会复用。

### 想提速

- 不要重复跑 `--overwrite`；只改文本/时间轴用 `fix.py`，它是秒级。
- 线程数由 torch 自动使用全部核心，环境变量 `OMP_NUM_THREADS` 可限制（通常不必）。
- 模型固定为 CPU int8 路径，不检测或使用 CUDA。

## 字幕显示

### mpv 不自动加载

- 文件名必须同目录、同主名：`视频.mp4` ↔ `视频.srt`。
- 用 `--outdir` 把字幕放到别处时，手动指定：`mpv 视频.mp4 --sub-file=字幕.srt`。
- 确认字幕是 UTF-8：`file -i 视频.srt`。
- 排查：`mpv --msg-level=all=info 视频.mp4` 看有没有 `Load external subs`。

### 字幕整体提前/延后

播放器里临时用 `mpv --sub-delay=0.5`（正数延后）或 `--sub-delay=-0.5` 验证。
确认是系统性偏移后写回文件：

```bash
python scripts/fix.py 视频.srt --shift 0.5
```

`--shift` 基于备份的原始文件重算，可反复调整，不会叠加。

### 字体太小/太大

在 `~/.config/mpv/mpv.conf` 写 `sub-font-size=42`，或播放时按 `v` 开关、`j` 切轨。

## 质量

### 同音字/专业词错误

ASR 本身的错误率约 3–5%，规则无法根治。按顺序处理：

1. 转写时加 `--hotword`（逗号分隔，3–15 个词，不要标点或长句）。
2. 建领域术语表，用 `fix.py --terms` 批量替换。参考
   `references/terms-medical-insurance.json`。
3. 导出文本人工校对（`sed`/编辑器均可），改完再跑 `fix.py` 前先备份。

热词只影响识别阶段；已经生成的 SRT 改热词必须 `--overwrite` 重转。

### 断句在词中间

当前按标点、停顿和字数切分，没有分词模型；遇到“重要的 / 一个”这类断法属于已知限制。
可把 `--max-chars` 调到 24–26 放宽单行长度，通常能减少硬切。不要超过 30。

### 字幕停留太久

`fix.py` 默认把超过 8 秒的字幕截到 8 秒（长静音会让最后一句一直挂在画面上）。
课程类视频可用 `--max-dur 6` 更激进，但会牺牲长句的阅读时间。

### 字幕闪得太快

`fix.py` 默认补到 1.2 秒，受下一条开始时间限制。仍不够时用 `--min-dur 1.5`，
但相邻字幕会变得更挤。

### 删掉的口语词太多/太少

默认只删“呃/额/嗯”；`--all-fillers` 会连“啊/哦/诶”一起删（更干净但可能丢语气）；
`--keep-fillers` 全部保留。

## 清理

- 中间音频：`<输出目录>/.subtitle/audio/*.wav`，90 分钟视频约 170 MB；
  成功后可加 `--clean-audio`，或手动删除。
- 备份：`<输出目录>/.subtitle/backup/{raw,timing}/`，确认字幕无误后可删。
- 运行时：`$SKILL/.runtime/` 含 venv 与模型，约 2.5 GB；不再使用时整个目录删除即可，`setup.sh` 可重装。
