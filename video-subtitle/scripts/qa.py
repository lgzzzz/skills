#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""SRT 质量体检：格式、时间轴、文本、可读性、覆盖率、播放器自动加载。

只依赖标准库和 ffprobe，可对任意 SRT 运行。

用法：
    python qa.py --base ~/videos
    python qa.py a.srt b.srt
    python qa.py --base . --json
    python qa.py --base . --sample 5

退出码：0 = 无结构性问题；1 = 有结构性问题；2 = 没有可检查的文件。
“阅读过快 / 超长文本 / 相邻重复 / 覆盖率偏低”只提示，不算失败。
"""

from __future__ import annotations

import argparse
import glob
import json
import re
import subprocess
import sys
from pathlib import Path

TIME_RE = re.compile(
    r"(\d{2}):(\d{2}):(\d{2})[,.](\d{3}) --> (\d{2}):(\d{2}):(\d{2})[,.](\d{3})"
)
VIDEO_EXTS = (".mp4", ".mkv", ".webm", ".avi", ".mov", ".flv", ".m4v", ".wmv", ".ts")
STRUCTURAL = ("格式错误块", "时间倒退", "互相重叠", "零或负时长", "空白文本")


def to_ms(h: str, m: str, s: str, mi: str) -> int:
    return ((int(h) * 60 + int(m)) * 60 + int(s)) * 1000 + int(mi)


def parse_srt(text: str) -> tuple[list[tuple[int, int, str]], int]:
    """→ ([(start_ms, end_ms, text)], 无法解析的块数)"""
    lines = text.splitlines()
    entries: list[tuple[int, int, str]] = []
    bad = 0
    i = 0
    while i < len(lines):
        if not lines[i].strip():
            i += 1
            continue
        if i + 1 >= len(lines) or not TIME_RE.search(lines[i + 1]):
            bad += 1
            i += 1
            continue
        m = TIME_RE.search(lines[i + 1])
        st = to_ms(*m.groups()[:4])
        en = to_ms(*m.groups()[4:8])
        i += 2
        text_lines: list[str] = []
        while i < len(lines) and lines[i].strip():
            text_lines.append(lines[i])
            i += 1
        entries.append((st, en, "\n".join(text_lines).strip()))
    return entries, bad


def video_duration(path: Path) -> float | None:
    try:
        out = subprocess.run(
            ["ffprobe", "-v", "error", "-show_entries", "format=duration",
             "-of", "csv=p=0", str(path)],
            capture_output=True, text=True, timeout=60,
        )
        return float(out.stdout.strip())
    except Exception:  # noqa: BLE001
        return None


def find_video(srt: Path) -> Path | None:
    for ext in VIDEO_EXTS:
        p = srt.parent / f"{srt.stem}{ext}"
        if p.exists():
            return p
    return None


def check_one(srt: Path) -> dict:
    raw = srt.read_text(encoding="utf-8")
    entries, bad = parse_srt(raw)

    issues = {
        "格式错误块": bad,
        "时间倒退": 0,
        "互相重叠": 0,
        "零或负时长": 0,
        "空白文本": 0,
        "超长文本": 0,
        "阅读过快": 0,
        "相邻重复": 0,
    }

    prev_en = -1
    prev_text = ""
    covered = 0
    fast: list[tuple[int, int, float]] = []
    long_cues: list[tuple[int, int, str]] = []

    for st, en, text in entries:
        if st < prev_en:
            issues["时间倒退"] += 1
        if st < prev_en - 1:
            issues["互相重叠"] += 1
        if en <= st:
            issues["零或负时长"] += 1
        if not text:
            issues["空白文本"] += 1
        if len(text) > 34:
            issues["超长文本"] += 1
            long_cues.append((st, len(text), text[:40]))
        if text and text == prev_text:
            issues["相邻重复"] += 1
        dur = (en - st) / 1000.0
        if dur > 0 and text and len(text) / dur > 9.0:
            issues["阅读过快"] += 1
            fast.append((st, len(text), round(dur, 2)))
        covered += max(0, en - st)
        prev_en = max(prev_en, en)
        prev_text = text

    video = find_video(srt)
    vdur = video_duration(video) if video else None
    coverage = covered / 1000.0
    cover_pct = coverage / vdur * 100 if vdur else None

    return {
        "file": str(srt),
        "name": srt.stem,
        "video": str(video) if video else None,
        "mpv_autoload": bool(video),
        "count": len(entries),
        "chars": sum(len(e[2]) for e in entries),
        "coverage_s": round(coverage, 1),
        "video_duration_s": round(vdur, 1) if vdur else None,
        "coverage_pct": round(cover_pct, 1) if cover_pct is not None else None,
        "avg_dur": round(coverage / len(entries), 2) if entries else 0,
        "min_dur": round(min((e[1] - e[0]) / 1000 for e in entries), 2) if entries else 0,
        "max_dur": round(max((e[1] - e[0]) / 1000 for e in entries), 2) if entries else 0,
        "issues": issues,
        "fastest": fast[:3],
        "longest": long_cues[:3],
    }


def resolve_files(args) -> list[Path]:
    files: list[Path] = []
    if args.base:
        files += sorted(Path(p) for p in glob.glob(str(Path(args.base).expanduser() / "*.srt")))
    files += [Path(p).expanduser() for p in args.srts]
    seen: set[Path] = set()
    out: list[Path] = []
    for f in files:
        rp = f.resolve()
        if rp not in seen and f.exists():
            seen.add(rp)
            out.append(f)
    return out


def main() -> int:
    ap = argparse.ArgumentParser(
        prog="qa.py",
        description="SRT 字幕质量体检",
        formatter_class=argparse.ArgumentDefaultsHelpFormatter,
    )
    ap.add_argument("srts", nargs="*", help="要检查的 .srt 文件")
    ap.add_argument("--base", default=None, help="目录：检查其中所有 .srt")
    ap.add_argument("--json", action="store_true", help="输出 JSON")
    ap.add_argument("--sample", type=int, default=2, help="每个文件打印前 N 条样例")
    ap.add_argument("--min-coverage", type=float, default=85.0,
                    help="覆盖率低于此百分比时提示")
    args = ap.parse_args()

    files = resolve_files(args)
    if not files:
        print("没有找到 .srt 文件。", file=sys.stderr)
        return 2

    rows = [check_one(f) for f in files]
    structural = sum(sum(r["issues"][k] for k in STRUCTURAL) for r in rows)

    if args.json:
        print(json.dumps({"files": rows, "structural_issues": structural},
                         ensure_ascii=False, indent=2))
        return 1 if structural else 0

    print(f"检查 {len(files)} 个字幕文件\n")
    header = (
        f"{'文件':<32}{'条数':>6}{'字数':>8}{'覆盖':>9}{'覆盖%':>7}"
        f"{'均长':>6}{'最短':>6}{'最长':>6}{'加载':>6}"
    )
    print(header)
    print("─" * 92)
    for r in rows:
        cov = f"{r['coverage_s'] / 60:.1f}min"
        pct = f"{r['coverage_pct']:.0f}%" if r["coverage_pct"] is not None else "?"
        load = "✓" if r["mpv_autoload"] else "无视频"
        print(
            f"{r['name'][:30]:<32}{r['count']:>6}{r['chars']:>8}{cov:>9}{pct:>7}"
            f"{r['avg_dur']:>5.1f}s{r['min_dur']:>5.1f}s{r['max_dur']:>5.1f}s{load:>6}"
        )

    print("\n" + "─" * 92)
    print("问题汇总\n")
    warned = False
    for r in rows:
        nz = {k: v for k, v in r["issues"].items() if v}
        low_cov = (
            r["coverage_pct"] is not None
            and r["coverage_pct"] < args.min_coverage
        )
        if not nz and not low_cov:
            continue
        warned = True
        if nz:
            parts = []
            for k, v in nz.items():
                mark = "✗" if k in STRUCTURAL else "·"
                parts.append(f"{mark}{k}={v}")
            print(f"  {r['name'][:34]}: " + " ".join(parts))

        for st, chars, dur in r["fastest"]:
            print(f"      偏快：{st / 1000:.1f}s  {chars} 字 / {dur}s")
        for st, chars, text in r["longest"]:
            print(f"      最长：{st / 1000:.1f}s  {chars} 字  {text}")
        if low_cov:
            print(f"      覆盖率偏低：{r['coverage_pct']:.1f}% < {args.min_coverage}%")

    if not warned:
        print("  ✅ 无问题")

    if args.sample > 0:
        print("\n" + "─" * 92)
        print("样例\n")
        for r in rows:
            print(f"▸ {r['name']}")
            for block in Path(r["file"]).read_text(encoding="utf-8").strip().split("\n\n")[: args.sample]:
                print("  " + block.replace("\n", " | "))
            print()

    print("─" * 92)
    if structural:
        print(f"❌ 结构性问题 {structural} 处，需要修复。")
        return 1
    print("✅ 结构与时间轴检查通过。")
    print("注意：同音字/断句错误无法自动检出，仍需抽样阅读或导出文本人工校对。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
