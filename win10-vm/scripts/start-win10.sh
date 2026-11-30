#!/usr/bin/env bash
#
# 启动 / 管理 Windows 10 虚拟机（KVM + libvirt）
#
# 用法：
#   ./start-win10.sh              启动虚拟机，并打开图形窗口
#   ./start-win10.sh -n           只启动，不打开窗口（后台运行）
#   ./start-win10.sh status       查看状态（运行与否、IP、磁盘占用、窗口）
#   ./start-win10.sh stop         关机（ACPI 优雅关机，60 秒超时后提示强制）
#   ./start-win10.sh stop -f      强制断电关机（虚拟机卡死时用）
#   ./start-win10.sh eject        弹出安装 ISO（系统装完后就该执行一次）
#   ./start-win10.sh -h           显示帮助
#
# 环境变量：
#   WIN10_VM     虚拟机名称   (默认: win10)
#   WIN10_CONN   libvirt 连接 (默认: qemu:///system)
#
# 关于 qemu:///system：
#   这台虚拟机定义在系统级 libvirt 上，qemu 进程以 libvirt-qemu 身份运行，
#   因此退出登录、关闭终端都不会把虚拟机带走。代价是 socket 只有 libvirt
#   组成员能读——组成员身份要重新登录才生效，所以直连失败时会自动用
#   sg libvirt 临时借组权限，不需要你手动加 sudo。
#
set -uo pipefail

VM="${WIN10_VM:-win10}"
CONN="${WIN10_CONN:-qemu:///system}"
LOG_DIR="$HOME/.win10-vm"
VIEWER_LOG="$LOG_DIR/virt-viewer.log"

mkdir -p "$LOG_DIR"

# --- 连接与权限 -------------------------------------------------------------

# 直连不通就退回 sg libvirt：这个脚本故意不用 sudo，
# 因为 virt-viewer 弹窗若以 root 运行，会和桌面环境抢配置、抢图形会话。
USE_SG=0
if ! virsh -c "$CONN" list >/dev/null 2>&1; then
  if command -v sg >/dev/null 2>&1 && sg libvirt -c "virsh -c $CONN list" >/dev/null 2>&1; then
    USE_SG=1
  else
    echo "错误：连不上 $CONN" >&2
    echo "可能原因：当前用户不在 libvirt 组（需要重新登录），或 libvirtd 没运行。" >&2
    echo "检查：sudo systemctl status libvirtd  /  id -nG" >&2
    exit 1
  fi
fi

# 统一入口：必要时经 sg libvirt 执行同一条命令
vr() {
  if [ "$USE_SG" -eq 1 ]; then
    sg libvirt -c "$(printf '%q ' "$@")"
  else
    "$@"
  fi
}

vm_state() {
  vr virsh -c "$CONN" domstate "$VM" 2>/dev/null | tr -d '\n'
}

viewer_open() {
  pgrep -af virt-viewer 2>/dev/null | grep -q -- "$VM"
}

# --- 前置检查 ---------------------------------------------------------------

require_vm() {
  if ! vr virsh -c "$CONN" dominfo "$VM" >/dev/null 2>&1; then
    echo "错误：找不到名为 '$VM' 的虚拟机。" >&2
    echo "已有的虚拟机：" >&2
    vr virsh -c "$CONN" list --all >&2
    exit 1
  fi
}

# --- 子命令 -----------------------------------------------------------------

start_vm() {
  local state viewer="${1:-yes}"
  require_vm
  state=$(vm_state)

  case "$state" in
    running)
      echo "虚拟机 '$VM' 已在运行。"
      ;;
    paused)
      echo "虚拟机处于暂停状态，正在恢复..."
      vr virsh -c "$CONN" resume "$VM" >/dev/null || {
        echo "恢复失败。" >&2
        exit 1
      }
      ;;
    "shut off"|"")
      echo "正在启动 '$VM'..."
      if ! vr virsh -c "$CONN" start "$VM" >/dev/null; then
        echo "启动失败，错误详情：" >&2
        vr virsh -c "$CONN" start "$VM" >&2
        exit 1
      fi
      # 等 qemu 真正进入 running，避免紧接着的 virt-viewer 抢跑
      local i
      for i in $(seq 1 20); do
        [ "$(vm_state)" = "running" ] && break
        sleep 0.5
      done
      echo "已启动（状态：$(vm_state)）。"
      ;;
    *)
      echo "虚拟机状态为 '$state'，不做处理。" >&2
      exit 1
      ;;
  esac

  if [ "$viewer" = "no" ]; then
    echo "后台运行中，未打开窗口。看画面：$0  （不带参数）"
    return 0
  fi

  open_viewer
}

open_viewer() {
  if [ -z "${DISPLAY:-}" ] && [ -z "${WAYLAND_DISPLAY:-}" ]; then
    echo "当前没有图形会话（DISPLAY / WAYLAND_DISPLAY 均为空），无法弹窗。" >&2
    echo "虚拟机已在后台运行；要画面请在桌面终端里重新执行本脚本。" >&2
    return 1
  fi
  if ! command -v virt-viewer >/dev/null 2>&1; then
    echo "错误：找不到 virt-viewer。" >&2
    echo "安装：sudo apt install virt-viewer" >&2
    return 1
  fi
  if viewer_open; then
    echo "图形窗口已经开着，不再重复打开。"
    return 0
  fi

  : >"$VIEWER_LOG"
  # setsid + 重定向：窗口独立于本终端，关掉终端不会连带关掉窗口
  if [ "$USE_SG" -eq 1 ]; then
    setsid nohup sg libvirt -c "$(printf '%q ' virt-viewer --connect "$CONN" "$VM")" \
      >>"$VIEWER_LOG" 2>&1 </dev/null &
  else
    setsid nohup virt-viewer --connect "$CONN" "$VM" \
      >>"$VIEWER_LOG" 2>&1 </dev/null &
  fi

  local i
  for i in $(seq 1 12); do
    sleep 0.5
    if viewer_open; then
      echo "已打开图形窗口。"
      return 0
    fi
  done

  echo "窗口没能起来，virt-viewer 输出如下：" >&2
  tail -n 8 "$VIEWER_LOG" >&2 2>/dev/null
  return 1
}

status() {
  require_vm
  local state addr disk
  state=$(vm_state)
  printf '虚拟机    %s\n' "$VM"
  printf '连接      %s\n' "$CONN"
  printf '状态      %s\n' "$state"

  if [ "$state" = "running" ]; then
    addr=$(vr virsh -c "$CONN" domifaddr "$VM" --source lease 2>/dev/null \
           | awk '$3=="ipv4"{print $4}' | head -n1)
    printf 'IP        %s\n' "${addr:-（未取到，等 DHCP 或客户机启动网络）}"

    disk=$(vr virsh -c "$CONN" domblkinfo "$VM" sda --human 2>/dev/null \
           | awk '/Allocation/{print $2, $3}')
    printf '磁盘占用  %s\n' "${disk:-（读取失败）}"
  fi

  if viewer_open; then
    printf '图形窗口  已打开\n'
  else
    printf '图形窗口  未打开（执行 %s 打开）\n' "$0"
  fi
  [ "$state" = "running" ]
}

stop_vm() {
  local force="${1:-}"
  require_vm
  local state
  state=$(vm_state)

  if [ "$state" = "shut off" ]; then
    echo "虚拟机本来就是关机状态。"
    return 0
  fi

  if [ "$force" = "force" ]; then
    vr virsh -c "$CONN" destroy "$VM" >/dev/null && echo "已强制断电停止。"
    echo "注意：这是等效拔电源，未保存的数据会丢失。" >&2
    return 0
  fi

  echo "正在请求 Windows 关机（ACPI）..."
  vr virsh -c "$CONN" shutdown "$VM" >/dev/null 2>&1 || true

  local i
  for i in $(seq 1 60); do
    state=$(vm_state)
    if [ "$state" = "shut off" ]; then
      echo "已正常关机。"
      return 0
    fi
    [ $((i % 10)) -eq 0 ] && echo "  等待中... ${i}s"
    sleep 1
  done

  echo "60 秒内未能关机完成。" >&2
  echo "Windows 在装更新或卡在登录界面时常见；如确认可以断电：" >&2
  echo "  $0 stop -f" >&2
  return 1
}

eject_iso() {
  require_vm
  local state ok_cfg=0 ok_live=0

  # 这个 virsh 版本只认 --config / --live，旧的 --update 会静默失败。
  # --config 改持久定义（下次开机生效）；--live 让运行中的光驱立即弹出。
  if vr virsh -c "$CONN" change-media "$VM" sdb --eject --config >/dev/null 2>&1; then
    ok_cfg=1
  fi

  state=$(vm_state)
  if [ "$state" = "running" ]; then
    if vr virsh -c "$CONN" change-media "$VM" sdb --eject --live >/dev/null 2>&1; then
      ok_live=1
    fi
  fi

  if [ "$ok_cfg" = 1 ] && [ "$ok_live" = 1 ]; then
    echo "已弹出安装 ISO（当前和下次开机都已生效）。"
  elif [ "$ok_cfg" = 1 ]; then
    echo "已从持久配置中移除安装 ISO，下次开机不再挂载。"
  elif [ "$ok_live" = 1 ]; then
    echo "已从当前运行中的光驱弹出 ISO（持久配置未变）。"
  else
    echo "没有可弹出的媒体——光驱里可能本来就是空的。"
  fi

  echo "当前光驱（Source 为 - 表示空托盘）："
  vr virsh -c "$CONN" domblklist "$VM" 2>/dev/null | sed 's/^/  /'
}

usage() {
  cat <<'EOF'
启动 / 管理 Windows 10 虚拟机（KVM + libvirt）

用法：
  ./start-win10.sh              启动虚拟机，并打开图形窗口
  ./start-win10.sh -n           只启动，不打开窗口（后台运行）
  ./start-win10.sh status       查看状态（运行与否、IP、磁盘占用、窗口）
  ./start-win10.sh stop         关机（ACPI 优雅关机，60 秒超时后提示强制）
  ./start-win10.sh stop -f      强制断电关机（虚拟机卡死时用）
  ./start-win10.sh eject        弹出安装 ISO（系统装完后就该执行一次）
  ./start-win10.sh -h           显示帮助

环境变量：
  WIN10_VM     虚拟机名称   (默认: win10)
  WIN10_CONN   libvirt 连接 (默认: qemu:///system)

说明：
  * 虚拟机跑在系统级 libvirt（qemu:///system）上，关掉终端不影响它。
  * 当前用户不在 libvirt 组时，脚本会自动用 sg libvirt 借组权限，无需 sudo。
  * 装完系统后建议执行一次 ./start-win10.sh eject，
    否则每次开机都会先停在 "Press any key to boot from CD..." 的等待界面。
EOF
}

# --- 入口 -------------------------------------------------------------------

case "${1:-}" in
  -h|--help|help)
    usage
    ;;
  status)
    status
    ;;
  stop)
    shift
    case "${1:-}" in
      -f|--force|force) stop_vm force ;;
      "")               stop_vm ;;
      *)                echo "未知参数：$1（可用 -f 强制停止）" >&2; exit 2 ;;
    esac
    ;;
  eject)
    eject_iso
    ;;
  -n|--no-view|--headless)
    start_vm no
    ;;
  "")
    start_vm yes
    ;;
  *)
    echo "未知参数：$1" >&2
    echo "运行 $0 -h 查看用法。" >&2
    exit 2
    ;;
esac
