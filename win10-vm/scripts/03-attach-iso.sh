#!/usr/bin/env bash
# 第 3 步：挂载 Windows 10 ISO 并开机
# 用法：bash 03-attach-iso.sh <ISO 路径>
#   例子：bash 03-attach-iso.sh ./Win10_22H2_Chinese_Simplified_x64.iso
#   需要 root：ISO 要复制到镜像目录才能被 qemu 读取；
#   镜像已在该目录时，只需要 libvirt 组权限。
#
# 流程：挂 ISO → 启动 → 在 virt-viewer/virt-manager 里完成安装
set -euo pipefail

if [ $# -lt 1 ]; then
    echo "用法：bash 03-attach-iso.sh <ISO 路径>" >&2
    exit 1
fi
ISO="$1"
if [ ! -f "$ISO" ]; then
    echo "✗ 找不到 ISO：$ISO" >&2
    exit 1
fi
ISO="$(readlink -f "$ISO")"

SUDO() { if [ -n "${SUDO_ASKPASS:-}" ]; then sudo -A "$@"; else sudo "$@"; fi; }

# ── 连接与 virsh 入口，与 02-create-vm.sh 保持一致 ──
CONN=""; SG=0
if virsh -c qemu:///system list >/dev/null 2>&1; then
    CONN="qemu:///system"
elif sg libvirt -c 'virsh -c qemu:///system list' >/dev/null 2>&1; then
    CONN="qemu:///system"; SG=1
else
    CONN="qemu:///session"
fi
echo "==> 连接: $CONN"

VR() {
    local args; args="$(printf '%q ' "$@")"
    if [ "$SG" -eq 1 ]; then sg libvirt -c "virsh -c $CONN $args"; else virsh -c "$CONN" "$args"; fi
}

# 镜像目录：与 02-create-vm.sh 同一套解析逻辑
resolve_image_dir() {
    local xml=""
    if [ -n "${WIN10_IMAGE_DIR:-}" ]; then printf '%s' "$WIN10_IMAGE_DIR"; return; fi
    xml="$(virsh -c qemu:///system pool-dumpxml default 2>/dev/null || true)"
    if [ -z "$xml" ] && command -v sg >/dev/null 2>&1; then
        xml="$(sg libvirt -c 'virsh -c qemu:///system pool-dumpxml default' 2>/dev/null || true)"
    fi
    xml="$(printf '%s\n' "$xml" | sed -n 's:.*<path>\(.*\)</path>.*:\1:p' | head -n1)"
    printf '%s' "${xml:-/var/lib/libvirt/images}"
}
IMAGE_DIR="$(resolve_image_dir)"

# ISO 放在家目录时 qemu 读不到，复制到镜像目录并修正权限。
ISO_DST="$IMAGE_DIR/$(basename "$ISO")"
if [ "$ISO" != "$ISO_DST" ]; then
    if [ -f "$ISO_DST" ] && [ "$(stat -c %s "$ISO_DST")" = "$(stat -c %s "$ISO")" ]; then
        echo "==> 镜像已在镜像目录，跳过复制：$ISO_DST"
    else
        echo "==> 复制 ISO 到 $IMAGE_DIR（qemu 需要在该目录读取）"
        SUDO cp --reflink=auto "$ISO" "$ISO_DST"
        SUDO chown root:root "$ISO_DST"
        SUDO chmod 644 "$ISO_DST"
    fi
    ISO="$ISO_DST"
fi
echo "==> ISO: $ISO ($(du -h "$ISO" | cut -f1))"

echo "==> [1/3] 把 ISO 挂进光驱（sdb）"
# 持久配置与运行态分开改，且不要用 --update：它只改持久配置，
# 运行中的光驱仍挂着旧媒体，输出却像是已经生效。
VR change-media win10 sdb --insert "$ISO" --config --force
if VR domstate win10 | grep -q running; then
    VR change-media win10 sdb --insert "$ISO" --live --force || true
fi

echo "==> [2/3] 确认光驱已挂载、启动顺序为光盘优先"
VR dumpxml win10 | grep -E "<source file|<boot order"

echo "==> [3/3] 启动虚拟机"
if VR domstate win10 | grep -q running; then
    echo "    已在运行，重启以从光盘引导"
    VR reboot win10 --mode acpi || true
else
    VR start win10
fi

sleep 2
VR domstate win10
echo "==> 显示地址: $(VR domdisplay win10)"

cat <<EOF

────────────────────────────────────────────
✅ 已开机。看安装画面：

    virt-manager
      双击 win10，或
    virt-viewer --connect $CONN win10

接下来的点击流程：
   1) 语言/时间/键盘 → 下一步 → 现在安装
   2) 「我没有产品密钥」→ 选版本（家庭版/专业版）→ 接受条款
   3) 选「自定义：仅安装 Windows（高级）」
   4) 直接选中那块 80 GB 磁盘 → 下一步（自动分区，不用手动新建）
   5) 期间自动重启数次，正常
   6) OOBE 账户页选「离线账户」（部分版本是「我没有 Internet 连接」），
      可完全跳过微软账号，建本地账户更快

装完系统后建议（可选）：
   1) 在虚拟机里安装 spice-guest-tools（自适应分辨率、剪贴板互通）：
      https://www.spice-space.org/download/windows/spice-guest-tools/spice-guest-tools-latest.exe
      下载后用 virt-manager 的「发送文件」或挂成第二个 ISO/USB 传进去
   2) 安装完成后把光驱弹出，避免每次从光盘引导：
      bash 04-eject-iso.sh
────────────────────────────────────────────
EOF
