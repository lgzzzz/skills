#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""字幕修整：时间轴 + 保守文本纠错，自动备份原始文件。

只处理生成器产出的单行/多行 SRT，不依赖 funasr，可反复运行。

时间轴：
  1) 超过 --max-dur 的字幕截断（静音段导致字幕滞留挡画面）
  2) 短于 --min-dur 的字幕延长，但不越过下一条
文本：
  1) 连续重复字合并（三字以上收到两字；两字只在“这是就我…”等明确
     不该叠用的字上收到一字，保留谢谢/看看/等等等正常叠词）
  2) 可选术语替换（--terms 传入 JSON：{"错词": "正词"}）

备份：
  <backup>/raw/<文件名>     转写原始版本（首次运行时保存，之后不再覆盖）
  <backup>/timing/<文件名>  时间轴处理后、文本纠错前的版本
默认备份目录：<字幕目录>/.subtitle/backup

用法：
    python fix.py --base ~/videos
    python fix.py a.srt b.srt --min-dur 1.0 --max-dur 7
    python fix.py --base . --terms medical-insurance.json
    python fix.py --base . --no-text
"""

from __future__ import annotations

import argparse
import glob
import json
import re
import shutil
import sys
from pathlib import Path

TIME_RE = re.compile(
    r"(\d{2}):(\d{2}):(\d{2})[,.](\d{3}) --> (\d{2}):(\d{2}):(\d{2})[,.](\d{3})"
)

# 这些字连续出现两次基本是口吃/ASR 重复，不是正常叠词
MERGE_CHARS = set(
    "这是就我他您你她不有个会的了在和说要也都没很又还让把被给对从到向以为所之其"
    "医说保总票先自它"
)

# 明确的正常叠词，绝不合并
KEEP_DUP = {
    "好好", "想想", "多多", "点点", "慢慢", "看看", "试试", "谢谢", "刚刚",
    "爸妈", "哥哥", "弟弟", "姐姐", "妹妹", "爷爷", "奶奶", "叔叔", "阿姨",
    "星星", "天天", "年年", "人人", "家家", "处处", "样样", "件件", "条条",
    "种种", "往往", "常常", "渐渐", "仅仅", "偏偏", "明明", "白白", "统统",
    "通通", "哈哈", "呵呵", "个个", "聊聊", "瞧瞧", "问问", "找找", "查查",
    "算算", "等等", "早早", "轻轻", "悄悄", "纷纷", "对对", "爸爸", "小小",
    "一一", "二二", "三三", "四四", "五五",
}


def to_ms(h: str, m: str, s: str, mi: str) -> int:
    return ((int(h) * 60 + int(m)) * 60 + int(s)) * 1000 + int(mi)


def to_ts(msv: int) -> str:
    msv = max(0, int(msv))
    h, msv = divmod(msv, 3600000)
    m, msv = divmod(msv, 60000)
    s, mi = divmod(msv, 1000)
    return f"{h:02d}:{m:02d}:{s:02d},{mi:03d}"


def parse_srt(path: Path) -> list[list]:
    """→ [[start_ms, end_ms, text], ...]；忽略空块，保留多行文本。"""
    lines = path.read_text(encoding="utf-8").splitlines()
    entries: list[list] = []
    i = 0
    while i < len(lines):
        if not lines[i].strip() or i + 1 >= len(lines):
            i += 1
            continue
        m = TIME_RE.search(lines[i + 1])
        if not m:
            i += 1
            continue
        st = to_ms(*m.groups()[:4])
        en = to_ms(*m.groups()[4:8])
        i += 2
        text_lines: list[str] = []
        while i < len(lines) and lines[i].strip():
            text_lines.append(lines[i])
            i += 1
        entries.append([st, en, "\n".join(text_lines).strip()])
    return entries


def write_srt(entries: list[list], path: Path) -> None:
    with open(path, "w", encoding="utf-8") as f:
        for idx, (st, en, text) in enumerate(entries, 1):
            f.write(f"{idx}\n{to_ts(st)} --> {to_ts(en)}\n{text}\n\n")


def optimize_timing(entries: list[list], min_dur: float, max_dur: float) -> tuple[int, int]:
    """原地修改时间轴，返回（截断数, 延长数）。"""
    truncated = extended = 0
    if max_dur > 0:
        for e in entries:
            if e[1] - e[0] > max_dur * 1000:
                e[1] = e[0] + int(max_dur * 1000)
                truncated += 1

    n = len(entries)
    if min_dur > 0:
        for i in range(n):
            st, en = entries[i][0], entries[i][1]
            if en - st >= min_dur * 1000:
                continue
            limit = entries[i + 1][0] if i + 1 < n else st + 100000
            target = min(st + int(min_dur * 1000), limit - 30)
            if target > en:
                entries[i][1] = target
                extended += 1

    for e in entries:
        if e[1] <= e[0]:
            e[1] = e[0] + 300
    return truncated, extended


def fix_text(t: str, terms: dict[str, str]) -> tuple[str, list[str]]:
    changes: list[str] = []

    for bad, good in sorted(terms.items(), key=lambda kv: -len(kv[0])):
        if bad in t:
            t = t.replace(bad, good)
            changes.append(f"{bad}→{good}")

    out: list[str] = []
    i, n = 0, len(t)
    while i < n:
        ch = t[i]
        j = i + 1
        while j < n and t[j] == ch:
            j += 1
        run = j - i
        if run >= 3:
            target = 2
            if ch in MERGE_CHARS and ch * 2 not in KEEP_DUP:
                target = 1
            out.append(ch * target)
            changes.append(f"{ch}×{run}→{target}")
        elif run == 2:
            if ch in MERGE_CHARS and ch * 2 not in KEEP_DUP:
                out.append(ch)
                changes.append(f"{ch}{ch}→{ch}")
            else:
                out.append(ch * 2)
        else:
            out.append(ch)
        i = j

    return "".join(out), changes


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
        prog="fix.py",
        description="字幕时间轴优化 + 保守文本纠错（自动备份）",
        formatter_class=argparse.ArgumentDefaultsHelpFormatter,
    )
    ap.add_argument("srts", nargs="*", help="要处理的 .srt 文件")
    ap.add_argument("--base", default=None, help="目录：处理其中所有 .srt")
    ap.add_argument("--min-dur", type=float, default=1.2, help="最短显示秒数（0=不延长）")
    ap.add_argument("--max-dur", type=float, default=8.0, help="最长显示秒数（0=不截断）")
    ap.add_argument("--shift", type=float, default=0.0,
                    help="整体平移秒数，正数延后、负数提前（用于修正系统性偏移）")
    ap.add_argument("--terms", default=None, help="术语表 JSON：{\"错词\": \"正词\"}")
    ap.add_argument("--no-timing", action="store_true", help="不改时间轴")
    ap.add_argument("--no-text", action="store_true", help="不改文本")
    ap.add_argument("--backup-dir", default=None,
                    help="备份根目录（默认 <字幕目录>/.subtitle/backup）")
    args = ap.parse_args()

    files = resolve_files(args)
    if not files:
        print("没有找到 .srt 文件。", file=sys.stderr)
        return 1

    terms: dict[str, str] = {}
    if args.terms:
        try:
            terms = json.loads(Path(args.terms).expanduser().read_text(encoding="utf-8"))
        except Exception as e:  # noqa: BLE001
            print(f"术语表读取失败：{e}", file=sys.stderr)
            return 1
        if not isinstance(terms, dict):
            print("术语表必须是 JSON 对象：{\"错词\": \"正词\"}", file=sys.stderr)
            return 1

    total_fixed = 0
    print(f"处理 {len(files)} 个字幕文件\n")
    for path in files:
        backup_root = (
            Path(args.backup_dir).expanduser() if args.backup_dir
            else path.parent / ".subtitle" / "backup"
        )
        raw = backup_root / "raw" / path.name
        timing = backup_root / "timing" / path.name
        raw.parent.mkdir(parents=True, exist_ok=True)
        timing.parent.mkdir(parents=True, exist_ok=True)

        if not raw.exists():
            shutil.copy2(path, raw)
        source = raw

        entries = parse_srt(source)
        if not entries:
            print(f"  {path.name}: 解析不到字幕条目，跳过")
            continue

        if args.shift:
            delta = int(round(args.shift * 1000))
            for e in entries:
                e[0] = max(0, e[0] + delta)
                e[1] = max(0, e[1] + delta)

        truncated = extended = 0
        if not args.no_timing:
            truncated, extended = optimize_timing(entries, args.min_dur, args.max_dur)
        write_srt(entries, timing)

        changed = 0
        if not args.no_text:
            for e in entries:
                fixed, changes = fix_text(e[2], terms)
                if changes:
                    changed += len(changes)
                    e[2] = fixed

        write_srt(entries, path)
        total_fixed += changed
        print(
            f"  {path.name[:38]:<40}{len(entries):>5} 条  截断 {truncated:>3}  "
            f"延长 {extended:>3}  文本 {changed:>4} 处"
            + (f"  平移 {args.shift:+.1f}s" if args.shift else "")
        )

    print(f"\n完成：文本共修正 {total_fixed} 处")
    print(f"备份：{Path(args.backup_dir).expanduser() if args.backup_dir else '<各字幕目录>/.subtitle/backup'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
