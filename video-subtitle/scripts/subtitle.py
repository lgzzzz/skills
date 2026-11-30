#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""用本地 FunASR 给视频/音频生成中文字幕（SRT）。

引擎：SeACo-Paraformer（中文）+ fsmn-vad（断句）+ ct-punc（标点），纯 CPU。
音频不出机器；与视频同名的 .srt 会被 mpv 自动加载。

用法：
    python subtitle.py 视频.mp4
    python subtitle.py a.mp4 b.mkv --outdir 字幕/
    python subtitle.py 视频.mp4 --hotword "报案,理赔,医保" --max-chars 20
    python subtitle.py 视频.mp4 --dry-run          # 只列出任务和环境，不加载模型
    python subtitle.py 音频.wav --no-punc          # 纯文字，不加标点

输出：
    <outdir>/<视频名>.srt
    <outdir>/.subtitle/audio/<视频名>.wav          # 16k 单声道中间音频（可复用）

依赖：ffmpeg、Python 3.10+。首次使用运行 scripts/setup.sh，它会把
venv、funasr/torch 与模型安装到本技能目录下的 .runtime/，不读取仓库外文件。
"""

from __future__ import annotations

import argparse
import logging
import os
import re
import shutil
import subprocess
import sys
import time
import wave
from pathlib import Path

SKILL_DIR = Path(__file__).resolve().parent.parent
RUNTIME_DIR = Path(
    os.environ.get("VIDEO_SUBTITLE_HOME", str(SKILL_DIR / ".runtime"))
).expanduser()

VIDEO_EXTS = {
    ".mp4", ".mkv", ".webm", ".avi", ".mov", ".flv",
    ".ts", ".m4v", ".wmv", ".mpg", ".mpeg",
}
AUDIO_EXTS = {".wav", ".mp3", ".m4a", ".flac", ".aac", ".ogg", ".opus"}

PUNCT_STR = "，。、？！：；,.?!:;"
PUNCT_CHARS = set(PUNCT_STR)
SENT_END = set("。？！")
CLAUSE_END = set("，、；：,;:")
FILLERS = {"呃", "额", "嗯"}
FILLERS_ALL = FILLERS | {"啊", "哦", "诶"}
PUNC_CHUNK = 400
MODEL_DIRS = ("seaco-paraformer", "fsmn-vad")
PUNC_DIR = "ct-punc"


def log(msg: str) -> None:
    print(msg, flush=True)


def fmt_dur(sec: float) -> str:
    sec = max(0.0, sec)
    m, s = divmod(int(round(sec)), 60)
    h, m = divmod(m, 60)
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m}:{s:02d}"


def resolve_models(explicit: str | None, need_punc: bool, required: bool = True) -> Path | None:
    """按优先级找模型目录：--models → $VIDEO_SUBTITLE_MODELS → <技能>/.runtime/models。"""
    cands: list[Path] = []
    if explicit:
        cands.append(Path(explicit).expanduser())
    env = os.environ.get("VIDEO_SUBTITLE_MODELS")
    if env:
        cands.append(Path(env).expanduser())
    cands += [
        RUNTIME_DIR / "models",
        SKILL_DIR / "models",
    ]
    for cand in cands:
        if all((cand / name).is_dir() for name in MODEL_DIRS):
            if not need_punc or (cand / PUNC_DIR).is_dir():
                return cand
    if not required:
        return None
    wanted = "、".join(MODEL_DIRS + ((PUNC_DIR,) if need_punc else ()))
    sys.exit(
        f"找不到模型目录（需要 {wanted}）。\n"
        f"已查找：{', '.join(str(c) for c in cands)}\n"
        "先运行 scripts/setup.sh，或用 --models 指定目录。"
    )


def collect_inputs(items: list[str]) -> list[Path]:
    files: list[Path] = []
    for item in items:
        p = Path(item).expanduser()
        if p.is_dir():
            for ext in VIDEO_EXTS | AUDIO_EXTS:
                files.extend(sorted(p.glob(f"*{ext}")))
        elif p.is_file():
            files.append(p)
        else:
            log(f"跳过不存在的路径：{item}")
    seen: set[Path] = set()
    out: list[Path] = []
    for f in files:
        rp = f.resolve()
        if rp not in seen:
            seen.add(rp)
            out.append(f)
    return out


def extract_audio(src: Path, dst: Path, force: bool = False) -> bool:
    """转成 16k 单声道 wav 并做响度归一化。返回是否真的转码。"""
    if (
        not force
        and dst.exists()
        and dst.stat().st_size > 0
        and dst.stat().st_mtime >= src.stat().st_mtime
    ):
        return False
    dst.parent.mkdir(parents=True, exist_ok=True)
    cmd = [
        "ffmpeg", "-hide_banner", "-loglevel", "error", "-nostdin", "-y",
        "-i", str(src), "-vn", "-ac", "1", "-ar", "16000",
        "-af", "loudnorm=I=-16:TP=-1.5:LRA=11",
        "-c:a", "pcm_s16le", str(dst),
    ]
    proc = subprocess.run(cmd)
    if proc.returncode != 0 or not dst.exists() or dst.stat().st_size == 0:
        raise RuntimeError(f"ffmpeg 抽音频失败（退出码 {proc.returncode}）")
    return True


def wav_duration(path: Path) -> float:
    with wave.open(str(path), "rb") as w:
        return w.getnframes() / w.getframerate()


def srt_ts(ms: float) -> str:
    t = max(0.0, ms / 1000.0)
    h = int(t // 3600)
    m = int(t % 3600 // 60)
    s = t % 60
    return f"{h:02d}:{m:02d}:{s:06.3f}".replace(".", ",")


def clean_punct(t: str) -> str:
    """清掉连续标点和行首标点。"""
    t = t.strip()
    t = re.sub(r"([。？！])[，、；：,;:]+", r"\1", t)
    t = re.sub(r"([，、；：,;:])[，、；：,;:]+", r"\1", t)
    t = re.sub(r"^[，、；：,;:]+", "", t)
    return t.strip()


def align_punct(chars: list[str], punc_text: str) -> list[tuple[str, str]]:
    """把标点模型输出映射回原始字符序列 → [(char, punct_after), ...]。"""
    out: list[tuple[str, str]] = []
    i = 0
    for ch in punc_text:
        if ch.isspace():
            continue
        if ch in PUNCT_CHARS:
            if out:
                c, p = out[-1]
                out[-1] = (c, p + ch)
        else:
            if i < len(chars):
                out.append((chars[i], ""))
                i += 1
    while i < len(chars):
        out.append((chars[i], ""))
        i += 1
    return out


def drop_filler_chars(
    chars_pt: list[tuple[str, str]],
    ts: list[tuple[int, int]],
    fillers: set[str] = FILLERS,
) -> tuple[list[tuple[str, str]], list[tuple[int, int]]]:
    """删除口头语，标点挂到前一个字，时间戳同步删除。"""
    out_chars: list[tuple[str, str]] = []
    out_ts: list[tuple[int, int]] = []
    for (ch, p), t in zip(chars_pt, ts):
        if ch in fillers:
            if p and out_chars:
                c, pp = out_chars[-1]
                out_chars[-1] = (c, pp + p)
            continue
        out_chars.append((ch, p))
        out_ts.append(t)
    return out_chars, out_ts


def add_punct(punc_model, text: str) -> str:
    """标点模型按 400 字分段，避免超长输入。"""
    return "".join(
        punc_model.generate(input=text[i:i + PUNC_CHUNK])[0]["text"]
        for i in range(0, len(text), PUNC_CHUNK)
    )


def build_entries(
    chars_pt: list[tuple[str, str]],
    ts: list[tuple[int, int]],
    max_chars: int = 22,
    min_chars: int = 8,
    min_dur: int = 700,
    gap_hi: int = 500,
    gap_mid: int = 280,
) -> list[tuple[int, int, str]]:
    """按断点评分分段：句末标点 > 逗号 > 长停顿 > 短停顿 > 硬切。"""
    n = min(len(chars_pt), len(ts))
    if n == 0:
        return []

    score = [0] * n
    for i in range(n):
        _, p = chars_pt[i]
        s = 0
        if any(x in SENT_END for x in p):
            s = 100
        elif any(x in CLAUSE_END for x in p):
            s = 60
        nxt = (ts[i + 1][0] - ts[i][1]) if i + 1 < n else 9999
        if nxt >= gap_hi:
            s = max(s, 45)
        elif nxt >= gap_mid:
            s = max(s, 25)
        score[i] = s
    score[n - 1] = 100

    entries: list[tuple[int, int, str]] = []
    start = 0
    while start < n:
        if n - start <= max_chars:
            end = n
        else:
            lo = start + min_chars
            hi = min(start + max_chars, n)
            if lo >= hi:
                end = hi
            else:
                best_j, best_s = hi, -1
                for j in range(lo, hi + 1):
                    s = score[j - 1]
                    if s >= best_s:  # 同分取更靠后的，句子更长
                        best_s, best_j = s, j
                end = best_j if best_s > 0 else hi

        text = "".join(c + p for c, p in chars_pt[start:end]).strip(PUNCT_STR + " ")
        if text:
            entries.append((ts[start][0], ts[end - 1][1], text))
        start = end

    merged: list[tuple[int, int, str]] = []
    for st, en, txt in entries:
        if merged:
            pst, pen, ptxt = merged[-1]
            if (en - st) < min_dur and len(ptxt) + len(txt) <= max_chars + 10:
                joiner = "" if ptxt[-1] in PUNCT_CHARS else "，"
                merged[-1] = (pst, en, ptxt + joiner + txt)
                continue
        merged.append((st, en, txt))
    return merged


def write_srt(entries: list[tuple[int, int, str]], path: Path) -> None:
    with open(path, "w", encoding="utf-8") as f:
        for idx, (st, en, txt) in enumerate(entries, 1):
            f.write(f"{idx}\n{srt_ts(st)} --> {srt_ts(en)}\n{clean_punct(txt)}\n\n")


def load_models(models: Path, need_punc: bool):
    """延迟导入 funasr，--help/--dry-run 不依赖运行环境。"""
    os.environ.setdefault("MODELSCOPE_CACHE", str(models.parent / ".modelscope"))
    from funasr import AutoModel  # noqa: PLC0415

    # 导入 funasr/modelscope 会把 root logger 调到 INFO，每个音频分段刷一行日志
    logging.getLogger().setLevel(logging.WARNING)
    logging.getLogger("modelscope").setLevel(logging.WARNING)

    log("   ↳ 加载 ASR + VAD 模型…")
    t0 = time.time()
    model = AutoModel(
        model=str(models / "seaco-paraformer"),
        vad_model=str(models / "fsmn-vad"),
        device="cpu",
        disable_update=True,
        disable_pbar=True,
        log_level="ERROR",
    )
    punc = None
    if need_punc:
        log("   ↳ 加载标点模型…")
        punc = AutoModel(
            model=str(models / PUNC_DIR),
            device="cpu",
            disable_update=True,
            disable_pbar=True,
            log_level="ERROR",
        )
    log(f"   ↳ 模型就绪（{time.time() - t0:.1f}s）")
    return model, punc


def transcribe_one(
    src: Path,
    outdir: Path,
    workdir: Path,
    model,
    punc,
    args,
) -> tuple[int, float]:
    stem = src.stem
    srt_path = outdir / f"{stem}.srt"
    wav_path = workdir / "audio" / f"{stem}.wav"

    log("   ↳ 抽音频…")
    converted = extract_audio(src, wav_path, force=args.overwrite)
    dur = wav_duration(wav_path)
    log(f"   ↳ 音频 {fmt_dur(dur)}" + ("（已复用）" if not converted else ""))

    t0 = time.time()
    gen_kw = dict(input=str(wav_path), batch_size_s=60)
    if args.hotword:
        # FunASR 按空白切分热词；命令行允许用中文/英文逗号分隔
        gen_kw["hotword"] = " ".join(
            w for w in re.split(r"[,，\s]+", args.hotword) if w
        )
    res = model.generate(**gen_kw)
    dt = time.time() - t0
    if not res or "text" not in res[0] or "timestamp" not in res[0]:
        raise RuntimeError("模型没有返回 text/timestamp，检查音频或模型目录")

    chars = [c for c in res[0]["text"] if c.strip()]
    ts = res[0]["timestamp"]
    log(f"   ↳ 转写 {dt:.1f}s（{dur / dt:.1f}x），{len(chars)} 字")

    chars_pt: list[tuple[str, str]]
    if punc is not None and chars:
        t1 = time.time()
        p_text = add_punct(punc, "".join(chars))
        chars_pt = align_punct(chars, p_text)
        log(f"   ↳ 标点 {time.time() - t1:.1f}s")
    else:
        chars_pt = [(c, "") for c in chars]

    if not args.keep_fillers:
        chars_pt, ts = drop_filler_chars(
            chars_pt, ts, FILLERS_ALL if args.all_fillers else FILLERS
        )

    entries = build_entries(chars_pt, ts, max_chars=args.max_chars)
    if not entries:
        raise RuntimeError("识别结果为空（可能是纯音乐/静音）")

    srt_path.parent.mkdir(parents=True, exist_ok=True)
    write_srt(entries, srt_path)
    log(f"   ↳ 已写入 {srt_path.name}，{len(entries)} 条")
    return len(entries), dur


def main() -> int:
    ap = argparse.ArgumentParser(
        prog="subtitle.py",
        description="本地 FunASR 生成中文字幕（SeACo-Paraformer + fsmn-vad + ct-punc）",
        formatter_class=argparse.ArgumentDefaultsHelpFormatter,
    )
    ap.add_argument("inputs", nargs="+", help="视频/音频文件或目录")
    ap.add_argument("--outdir", default=None, help="字幕输出目录（默认与源文件同目录）")
    ap.add_argument("--workdir", default=None,
                    help="中间音频目录（默认 <outdir>/.subtitle）")
    ap.add_argument("--models", default=None, help="模型根目录（含 seaco-paraformer 等）")
    ap.add_argument("--hotword", default="",
                    help="逗号分隔的领域热词，提升专有名词准确率")
    ap.add_argument("--max-chars", type=int, default=22, help="单条字幕最大字数")
    ap.add_argument("--no-punc", action="store_true", help="不加标点")
    ap.add_argument("--keep-fillers", action="store_true",
                    help="保留呃/额/嗯等口头语（默认删除）")
    ap.add_argument("--all-fillers", action="store_true",
                    help="连同啊/哦/诶一起删除（默认只删呃/额/嗯）")
    ap.add_argument("--overwrite", action="store_true",
                    help="已有 .srt 时重做（默认跳过）")
    ap.add_argument("--clean-audio", action="store_true",
                    help="成功后删除中间 wav（默认保留以便重跑）")
    ap.add_argument("--dry-run", action="store_true", help="只列出任务，不加载模型")
    args = ap.parse_args()

    files = collect_inputs(args.inputs)
    if not files:
        log("没有找到可处理的文件。")
        return 1

    tasks: list[tuple[Path, Path, Path]] = []
    planned: set[Path] = set()
    skipped = 0
    for src in files:
        outdir = Path(args.outdir).expanduser() if args.outdir else src.parent
        workdir = (
            Path(args.workdir).expanduser() if args.workdir
            else outdir / ".subtitle"
        )
        srt = outdir / f"{src.stem}.srt"
        if srt.exists() and not args.overwrite:
            log(f"跳过（已存在）：{srt.name}")
            skipped += 1
            continue
        if srt.resolve() in planned:
            log(f"跳过（输出重名）：{srt}")
            skipped += 1
            continue
        planned.add(srt.resolve())
        tasks.append((src, outdir, workdir))

    if not tasks:
        log(f"没有待处理文件（跳过 {skipped} 个已存在的字幕）。")
        return 0

    models = resolve_models(args.models, need_punc=not args.no_punc, required=not args.dry_run)
    if models:
        log(f"模型目录：{models}")
    else:
        log("模型目录：未找到（dry-run 不检查）")

    log(f"共 {len(tasks)} 个文件待处理" + (f"（跳过 {skipped}）" if skipped else ""))
    if args.dry_run:
        for src, outdir, _ in tasks:
            log(f"  {src}  →  {outdir / (src.stem + '.srt')}")
        return 0

    if not shutil.which("ffmpeg"):
        log("找不到 ffmpeg，请先安装。")
        return 1

    try:
        model, punc = load_models(models, not args.no_punc)
    except Exception as e:  # noqa: BLE001
        log(f"模型加载失败：{type(e).__name__}: {e}")
        return 2

    ok, failed, total_cues, total_dur = 0, [], 0, 0.0
    t_all = time.time()
    for idx, (src, outdir, workdir) in enumerate(tasks, 1):
        log(f"\n[{idx}/{len(tasks)}] {src.name}")
        try:
            cues, dur = transcribe_one(src, outdir, workdir, model, punc, args)
            ok += 1
            total_cues += cues
            total_dur += dur
            if args.clean_audio:
                (workdir / "audio" / f"{src.stem}.wav").unlink(missing_ok=True)
        except KeyboardInterrupt:
            log("\n已中断；中间音频保留，重跑同一条命令可复用。")
            return 130
        except Exception as e:  # noqa: BLE001
            log(f"   ↳ 失败：{type(e).__name__}: {e}")
            failed.append((src.name, str(e)))

    elapsed = time.time() - t_all
    log(
        f"\n完成：成功 {ok}，失败 {len(failed)}，共 {total_cues} 条字幕；"
        f"音频 {fmt_dur(total_dur)}，总用时 {fmt_dur(elapsed)}"
        + (f"（{total_dur / elapsed:.1f}x 实时）" if total_dur else "")
    )
    for name, err in failed:
        log(f"  ✗ {name}: {err}")
    return 0 if not failed else 2


if __name__ == "__main__":
    sys.exit(main())
