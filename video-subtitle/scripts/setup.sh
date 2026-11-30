#!/usr/bin/env bash
# 为 video-subtitle 技能准备运行环境：venv + FunASR + CPU 版 torch + 三个模型。
#
# 用法：
#   bash setup.sh                 # 全部安装（首次约 2.5 GB 下载）
#   bash setup.sh --check         # 只检查现有环境，不安装
#   bash setup.sh --skip-models   # 只装 Python 依赖
#   bash setup.sh --models-only   # 只下载模型
#
# 环境变量：
#   VIDEO_SUBTITLE_HOME  安装根目录（默认 ~/.local/share/video-subtitle）
#   PYTHON               创建 venv 用的解释器（默认 python3）
#   PIP_INDEX            PyPI 镜像，例如 https://mirrors.aliyun.com/pypi/simple/
#   TORCH_INDEX          torch 轮子索引（默认 PyTorch 官方 CPU 源）
#
# 装好后把这两行加到 shell 配置里，或每次命令前传 --models：
#   export VIDEO_SUBTITLE_PYTHON="$VIDEO_SUBTITLE_HOME/venv/bin/python"
#   export VIDEO_SUBTITLE_MODELS="$VIDEO_SUBTITLE_HOME/models"

set -euo pipefail

ROOT="${VIDEO_SUBTITLE_HOME:-$HOME/.local/share/video-subtitle}"
PY="${PYTHON:-python3}"
PIP_INDEX="${PIP_INDEX:-}"
TORCH_INDEX="${TORCH_INDEX:-https://download.pytorch.org/whl/cpu}"
VENV="$ROOT/venv"
MODELS="$ROOT/models"
VPY="$VENV/bin/python"

SEACO="iic/speech_seaco_paraformer_large_asr_nat-zh-cn-16k-common-vocab8404-pytorch"
VAD="iic/speech_fsmn_vad_zh-cn-16k-common-pytorch"
PUNC="iic/punc_ct-transformer_cn-en-common-vocab471067-large"

check() {
  local bad=0
  echo "== video-subtitle 环境检查 =="
  echo "根目录：$ROOT"

  if [ -x "$VPY" ]; then
    echo "Python：$VPY"
    "$VPY" - <<'PY' || true
import sys
try:
    import torch, funasr
    print(f"  torch {torch.__version__}  funasr {getattr(funasr, '__version__', '?')}")
except Exception as e:
    print(f"  ✗ 依赖不可用：{type(e).__name__}: {e}")
PY
  else
    echo "Python：✗ 缺少 $VPY"; bad=1
  fi

  for name in seaco-paraformer fsmn-vad ct-punc; do
    if [ -s "$MODELS/$name/model.pt" ]; then
      echo "模型 $name：✓ $(du -sh "$MODELS/$name" | cut -f1)"
    else
      echo "模型 $name：✗ 缺少 $MODELS/$name/model.pt"; bad=1
    fi
  done

  if command -v ffmpeg >/dev/null; then
    echo "ffmpeg：✓ $(ffmpeg -version 2>/dev/null | head -1 | cut -d' ' -f3)"
  else
    echo "ffmpeg：✗ 未安装"; bad=1
  fi

  [ "$bad" -eq 0 ] && echo "== ✅ 可用 ==" || echo "== ❌ 不完整，运行 bash setup.sh =="
  return "$bad"
}

MODE="all"
case "${1:-}" in
  --check) check; exit $? ;;
  --skip-models) MODE="deps" ;;
  --models-only) MODE="models" ;;
  "") ;;
  *) echo "未知参数：$1"; exit 1 ;;
esac

if [ "$MODE" != "models" ]; then
  command -v "$PY" >/dev/null || { echo "找不到 Python：$PY"; exit 1; }
  command -v ffmpeg >/dev/null || echo "⚠ 未找到 ffmpeg，转写前需要安装（sudo apt install ffmpeg）"

  if [ ! -x "$VPY" ]; then
    echo "== 创建 venv：$VENV =="
    "$PY" -m venv "$VENV"
  fi

  PIP_ARGS=()
  [ -n "$PIP_INDEX" ] && PIP_ARGS=(-i "$PIP_INDEX")

  echo "== 安装 pip =="
  "$VPY" -m pip install --upgrade pip "${PIP_ARGS[@]}"

  echo "== 安装 CPU 版 torch/torchaudio =="
  "$VPY" -m pip install torch torchaudio --index-url "$TORCH_INDEX"

  echo "== 安装 funasr =="
  "$VPY" -m pip install funasr "${PIP_ARGS[@]}"
fi

if [ "$MODE" != "deps" ]; then
  command -v "$VENV/bin/modelscope" >/dev/null || {
    echo "找不到 modelscope CLI；先运行 bash setup.sh --skip-models"; exit 1;
  }
  mkdir -p "$MODELS"
  download() {
    local repo="$1" dir="$2"
    if [ -s "$dir/model.pt" ]; then
      echo "== 模型已存在，跳过：$dir =="
      return
    fi
    echo "== 下载 $repo → $dir =="
    "$VENV/bin/modelscope" download "$repo" \
      --local-dir "$dir" --max-workers 4
  }
  download "$SEACO" "$MODELS/seaco-paraformer"
  download "$VAD" "$MODELS/fsmn-vad"
  download "$PUNC" "$MODELS/ct-punc"
fi

echo
check || true
echo
echo "使用时："
echo "  export VIDEO_SUBTITLE_PYTHON=\"$VPY\""
echo "  export VIDEO_SUBTITLE_MODELS=\"$MODELS\""
