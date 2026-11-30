#!/usr/bin/env bash
# 第 4 步：系统装完后弹出安装光盘，改为硬盘引导
# 用法：bash 04-eject-iso.sh
set -euo pipefail

CONN=""; SG=0
if virsh -c qemu:///system list >/dev/null 2>&1; then
    CONN="qemu:///system"
elif sg libvirt -c 'virsh -c qemu:///system list' >/dev/null 2>&1; then
    CONN="qemu:///system"; SG=1
else
    CONN="qemu:///session"
fi
VR() {
    local args; args="$(printf '%q ' "$@")"
    if [ "$SG" -eq 1 ]; then sg libvirt -c "virsh -c $CONN $args"; else virsh -c "$CONN" "$args"; fi
}

echo "==> 弹出 sdb 光驱"
# 持久配置与运行态分开处理：--update 只改持久配置，运行中的光驱仍会挂着 ISO。
VR change-media win10 sdb --eject --config 2>/dev/null || echo "    持久配置里没有可弹出的媒体"
if VR domstate win10 2>/dev/null | grep -q running; then
    VR change-media win10 sdb --eject --live 2>/dev/null || echo "    运行中的光驱本来就是空的"
fi
echo "==> 当前光驱状态"
VR domblklist win10
echo
echo "✅ 已弹出。若正在运行，下次开机就会从硬盘（Windows）引导。"
