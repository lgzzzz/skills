#!/usr/bin/env bash
# 第 2 步：建磁盘 + 定义虚拟机
# 用法：bash 02-create-vm.sh
#   建盘需要 root（写入镜像目录）；定义域需要在 libvirt 组，
#   当前 shell 没有组权限时脚本会自动用 sg libvirt 过渡。
#
# 用 virsh 直接定义域，省掉 virt-manager 图形向导；定义完照样能在 virt-manager 里看到并操作。
# 注意：同名域已存在时脚本会先 destroy + undefine，重建定义前先确认。
set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
TEMPLATE="$HERE/win10.xml"

# ── 规格：内存取宿主约一半，CPU 取 1/3~1/2，磁盘按 Windows 10 实际需求给 80G ──
DISK_SIZE="80G"
MAC="52:54:00:b4:f7:21"

# 系统盘要放在 qemu 进程读得到的地方：qemu:///system 下的 qemu 以 libvirt-qemu 身份
# 运行，读不到普通用户的家目录。优先用 libvirt default 存储池的 path，取不到时退回
# 发行版默认目录；WIN10_IMAGE_DIR 可显式覆盖。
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
DISK_PATH="$IMAGE_DIR/win10.qcow2"

# 需要 root 的操作走 askpass（密码从环境变量读，不写进文件）
SUDO() { if [ -n "${SUDO_ASKPASS:-}" ]; then sudo -A "$@"; else sudo "$@"; fi; }

echo "==> [1/4] 创建 $DISK_SIZE qcow2 系统盘（精简置备，初始几乎不占空间）"
if [ -f "$DISK_PATH" ]; then
    echo "    已存在，跳过：$DISK_PATH"
else
    SUDO qemu-img create -f qcow2 -o preallocation=metadata,cluster_size=2M "$DISK_PATH" "$DISK_SIZE"
fi
SUDO qemu-img info "$DISK_PATH" | sed -n '1,4p'

echo "==> [2/4] 选择 libvirt 连接"
CONN=""
SG=0
if virsh -c qemu:///system list >/dev/null 2>&1; then
    CONN="qemu:///system"
elif sg libvirt -c 'virsh -c qemu:///system list' >/dev/null 2>&1; then
    CONN="qemu:///system"; SG=1
elif virsh -c qemu:///session list >/dev/null 2>&1; then
    CONN="qemu:///session"
else
    echo "    ✗ 连不上任何 libvirt 连接，请先确认 01-install-kvm.sh 已成功执行" >&2
    exit 1
fi
echo "    使用连接：$CONN"

# virsh 统一入口：必要时经 sg 切到 libvirt 组
VR() {
    local args; args="$(printf '%q ' "$@")"
    if [ "$SG" -eq 1 ]; then sg libvirt -c "virsh -c $CONN $args"; else virsh -c "$CONN" "$args"; fi
}

echo "==> [3/4] 渲染并校验 domain XML"
TMP_XML="$(mktemp --suffix=.xml)"
trap 'rm -f "$TMP_XML"' EXIT

DISK_PATH="$DISK_PATH" MAC="$MAC" CONN="$CONN" TEMPLATE="$TEMPLATE" OUT="$TMP_XML" python3 - <<'PY'
import os, re
conn = os.environ["CONN"]
if conn == "qemu:///system":
    net = '''    <interface type="network">
      <mac address="__MAC__"/>
      <source network="default"/>
      <model type="e1000e"/>
      <address type="pci" domain="0x0000" bus="0x01" slot="0x00" function="0x0"/>
    </interface>'''
else:
    net = '''    <interface type="user">
      <mac address="__MAC__"/>
      <model type="e1000e"/>
      <address type="pci" domain="0x0000" bus="0x01" slot="0x00" function="0x0"/>
    </interface>'''
xml = open(os.environ["TEMPLATE"]).read()
net = net.replace("__MAC__", os.environ["MAC"])
xml = xml.replace("__DISK_PATH__", os.environ["DISK_PATH"])
xml = xml.replace("__MAC__", os.environ["MAC"])
xml = xml.replace("__NETWORK__", net)
for leftover in ("__DISK_PATH__", "__MAC__", "__NETWORK__"):
    assert leftover not in xml, leftover
open(os.environ["OUT"], "w").write(xml)
PY

virt-xml-validate "$TMP_XML" domain && echo "    ✓ XML 校验通过"

echo "==> [4/4] 定义虚拟机"
if VR dominfo win10 >/dev/null 2>&1; then
    echo "    win10 已定义，先移除旧定义再导入"
    VR destroy win10 >/dev/null 2>&1 || true
    VR undefine win10 --nvram >/dev/null 2>&1 || VR undefine win10 >/dev/null 2>&1 || true
fi
VR define "$TMP_XML"

echo
VR dominfo win10

cat <<EOF

────────────────────────────────────────────
✅ 虚拟机「win10」已定义（尚未启动）
   磁盘：$DISK_PATH
   连接：$CONN

下一步：挂 Windows 10 ISO 并开机
   bash 03-attach-iso.sh /path/to/win10.iso
────────────────────────────────────────────
EOF
