#!/usr/bin/env bash
# 第 1 步：安装并配置 KVM（Debian/Ubuntu）
# 需要在终端里手动运行（会提示输入你的 sudo 密码）：
#     bash 01-install-kvm.sh
set -euo pipefail

RUN_USER="${SUDO_USER:-$USER}"

echo "==> [1/5] 检查 CPU 虚拟化支持"
COUNT=$(grep -Ec '(vmx|svm)' /proc/cpuinfo || true)
echo "    vmx/svm 计数: $COUNT"
if [ "$COUNT" -eq 0 ]; then
    echo "    ✗ CPU 未启用虚拟化，请进 BIOS 打开 VT-x/AMD-V 后重试" >&2
    exit 1
fi
echo "    ✓ 虚拟化已启用"

echo "==> [2/5] 安装软件包"
sudo apt update
DEBIAN_FRONTEND=noninteractive sudo apt install -y \
    qemu-kvm qemu-utils \
    libvirt-daemon-system libvirt-clients \
    bridge-utils virt-manager

echo "==> [3/5] 启用并启动 libvirt 守护进程"
# Ubuntu 24.04 默认用模块化守护进程；若存在老的 libvirtd.service 则用它
if systemctl list-unit-files 'libvirtd.service' | grep -q '^libvirtd\.service'; then
    sudo systemctl enable --now libvirtd
    sudo systemctl status libvirtd --no-pager | head -n 5
else
    sudo systemctl enable --now virtqemud.socket virtnetworkd.socket virtstoraged.socket
    echo "    模块化守护进程状态："
    systemctl is-active virtqemud.socket virtnetworkd.socket virtstoraged.socket
fi

echo "==> [4/5] 把 $RUN_USER 加入 libvirt 和 kvm 组"
sudo usermod -aG libvirt "$RUN_USER"
sudo usermod -aG kvm "$RUN_USER"
echo "    当前组：$(id -nG "$RUN_USER")"

echo "==> [5/5] 验证"
qemu-system-x86_64 --version | head -n 1
virsh --version
echo -n "    /dev/kvm 可写: "
if sudo -u "$RUN_USER" test -w /dev/kvm; then echo "✓"; else echo "✗"; fi
echo -n "    qemu:///session 可用: "
RUN_HOME="$(getent passwd "$RUN_USER" | cut -d: -f6)"
RUN_UID="$(id -u "$RUN_USER")"
if sudo -u "$RUN_USER" HOME="${RUN_HOME:-$HOME}" XDG_RUNTIME_DIR="${XDG_RUNTIME_DIR:-/run/user/$RUN_UID}" \
        virsh -c qemu:///session list >/dev/null 2>&1; then
    echo "✓"
else
    echo "✗（可继续，建虚拟机时我会再排查）"
fi

cat <<'EOF'

────────────────────────────────────────────
✅ 安装完成。

注意：新加入的 kvm / libvirt 组要重新登录才生效，
      但本方案用 qemu:///session（用户级会话），
      不需要重新登录、也不需要 root 即可建虚拟机。

接下来告诉 AI 助手「装好了」，继续建虚拟机。
────────────────────────────────────────────
EOF
