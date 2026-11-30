---
name: video-subtitle
description: 给中文视频或音频离线生成字幕，输出同名 .srt 供 mpv 等播放器自动加载；批量转写、重做、加领域热词、修时间轴、质检字幕时使用。音频不出本机，仅支持中文普通话。
disable-model-invocation: true
user-invocable: true
---

# 视频字幕

用本地 FunASR（SeACo-Paraformer + fsmn-vad 断句 + ct-punc 标点）把视频转成同名 `.srt`。
本机已跑通 7 个视频、281.7 分钟音频，20.6 分钟转完，mpv 自动加载 7/7。

## 适用范围

- 中文普通话的课程、录屏、讲解、会议录音。
- 需要离线处理（音频不上传）或一次处理多个视频。
- 不适用：英文/多语种（换 whisper 类方案）、重方言口音、说话人区分、翻译、烧录进画面的硬字幕。

## 环境

下文 `$SKILL` 指本技能目录（`skill` 工具返回的 base directory）。

```bash
PY="${VIDEO_SUBTITLE_PYTHON:-$HOME/do-work/.venv/bin/python}"
[ -x "$PY" ] || PY="$HOME/.local/share/video-subtitle/venv/bin/python"
```

- 本机已有 `~/do-work/.venv`（funasr 1.4.27 + torch 2.15 CPU）和 `~/do-work/models`，可直接用。
- 模型目录自动查找：`$VIDEO_SUBTITLE_MODELS` → `~/do-work/models` → `~/.local/share/video-subtitle/models`。
- 环境缺失时运行 `bash "$SKILL/scripts/setup.sh"`（首次约 2.5 GB 下载，`--check` 只体检）。
- 不要再用 `zimu`/faster-whisper 旧方案：中文错字多、CPU 慢。

## 流程

### 1. 转写

```bash
"$PY" "$SKILL/scripts/subtitle.py" "视频.mp4" \
  --hotword "报案,明细录入,账单录入,疾病信息,医保,理赔"
```

- 输出与视频同目录的 `<视频名>.srt`；多个文件或目录可一次传入，模型只加载一次（目录只扫一层）。
- 已有 `.srt` 默认跳过；确认要重做才加 `--overwrite`（会重新转写，很慢）。
- 中间音频在 `<输出目录>/.subtitle/audio/`，重跑会复用；加 `--clean-audio` 成功后删除。
- 热词按内容改：逗号分隔，3–15 个，只放专有名词/产品名/缩写，不要标点或整句。
- 默认删“呃/额/嗯”；`--all-fillers` 连“啊/哦/诶”一起删，`--keep-fillers` 全保留。
- 单条字幕长度用 `--max-chars`（默认 22；课程建议 18–24）。
- 90 分钟视频约 5–7 分钟，期间没有进度条，不要中断。

### 2. 修整时间轴与文本

```bash
"$PY" "$SKILL/scripts/fix.py" --base "视频目录"
# 有领域术语表时：
"$PY" "$SKILL/scripts/fix.py" --base "视频目录" --terms "$SKILL/references/terms-medical-insurance.json"
```

- 超过 8 秒的字幕截断、短于 1.2 秒的延长（`--max-dur` / `--min-dur` 可调）。
- 合并口吃重复字；术语表按领域自建 JSON：`{"错词": "正词"}`。
- 自动备份到 `.subtitle/backup/raw`（转写原始）和 `timing`（时间轴后）；可反复运行。
- 字幕整体偏移时用 `--shift 0.5`（正数延后）修正。

### 3. 质检

```bash
"$PY" "$SKILL/scripts/qa.py" --base "视频目录" --sample 3
```

- 退出码 1 表示有结构性问题（格式、重叠、时间倒退、零时长、空白），修好再交付。
- 阅读过快、超长、覆盖率偏低只提示；低于 85% 要查音频或 VAD。
- 通过后仍要抽样读首条、中间和结尾：同音字、数字、金额、药名、专名无法自动检出。

### 4. 播放

```bash
mpv "视频.mp4"    # 同名 srt 自动加载；v 开关字幕，j 切轨
```

字幕放在别处时：`mpv "视频.mp4" --sub-file="字幕.srt"`。

## 验收标准

- `qa.py` 无结构性问题，退出码 0。
- 覆盖率 90–96%（纯讲课视频；长静音会偏低）。
- 首条字幕不晚于 1 秒；无连续重复、无空白条。
- 专有名词、数字、金额抽查正确；已知同音字错误率 3–5%，需说明并建议人工校对。

## 交付时报告

文件路径、字幕条数、覆盖率、质检结果、已知瑕疵（同音字/语速过快条数）、播放命令。
批量处理时汇总总数与总耗时。

## 参考

- 故障排查、下载、偏移、断句、清理：`references/troubleshooting.md`
- 医保/理赔场景术语表：`references/terms-medical-insurance.json`
- 脚本：`scripts/subtitle.py`（转写）、`scripts/fix.py`（修整）、`scripts/qa.py`（质检）、`scripts/setup.sh`（环境）

本机实测转写速度 13–30x 实时（受视频长度和机器负载影响）；8.4 分钟视频从抽音频到出 SRT 约 35 秒。
