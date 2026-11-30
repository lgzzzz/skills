---
name: win10-vm
description: 在 Debian/Ubuntu 主机上用 KVM/QEMU + libvirt 创建、启动、关闭 Windows 10 虚拟机，或排查其安装、显示、权限问题时使用。覆盖 root 权限的取得方式、domain XML 取舍、官方 ISO 直链获取、OOBE 推进、收尾与回滚。
---

# 创建 Windows 10 虚拟机

把“装 KVM → 定义虚拟机 → 拿 ISO → 装系统 → 日常启停”做成一套可复现的流程。读完后你能判断当前主机能不能装、哪一步必须由用户动手、以及每一步怎样算成功。

**范围**：Debian/Ubuntu（apt）与 x86_64 主机上的 Windows 10 客户机，机型 q35、固件 SeaBIOS、磁盘 SATA(AHCI)、网卡 e1000e、显示 SPICE。Windows 11（需要 TPM 与 UEFI）、GPU 直通、virtio 驱动调优、非 Debian 系发行版不在范围内，需另行设计。

以下命令都在本技能包根目录执行；把脚本复制到别处时，按实际路径调整 `scripts/` 前缀。

**路径约定**：脚本不预设任何固定目录。镜像目录优先取 libvirt `default` 存储池的 `<path>`，取不到时用 `/var/lib/libvirt/images`，可用环境变量 `WIN10_IMAGE_DIR` 覆盖；ISO 由调用方显式传入路径；下载产物落在当前目录。

-----

## 先确认这五件事

| 检查 | 命令 | 不满足时 |
|---|---|---|
| CPU 虚拟化 | `grep -Ec '(vmx\|svm)' /proc/cpuinfo` | 结果为 0 说明 BIOS 里没开 VT-x/AMD-V，先让用户进固件打开 |
| KVM 设备 | `ls -l /dev/kvm` | 文件不存在时无法加速，虚拟机跑不起来 |
| 软件是否就绪 | `qemu-system-x86_64 --version`、`virsh --version` | 命令缺失就先做“装软件”一步 |
| 是否有同名虚拟机 | `virsh -c qemu:///system list --all` | 已有 `win10` 时先问用户：复用、改名、还是重建（重建定义会丢掉旧域） |
| 资源与图形会话 | `free -h`、`df -h "${WIN10_IMAGE_DIR:-/var/lib/libvirt/images}"`、`echo $DISPLAY $WAYLAND_DISPLAY` | 内存不足 8 GiB 或磁盘不足 100 GiB 时先和用户确认；无图形会话时只能截图推进安装 |

`/dev/kvm` 存在但不可写时，把用户加入 `kvm` 组（需要 root，见下一节）。

-----

## 硬性前提：root

装软件包、启用 libvirt、把镜像写进镜像目录、改用户组，都需要 root。DSH 的 shell 一般拿不到交互式密码，所以先选一条路径，不要硬闯：

1. `sudo -n true` 成功：直接执行，无需额外处理。
2. 用户在终端里自己跑 `scripts/01-install-kvm.sh`（脚本会提示输入密码）。跑完让用户回一句“装好了”，再继续。
3. 用户主动提供密码：用 `mktemp` 建一个 700 权限的 askpass 脚本，`export SUDO_ASKPASS=<该路径>`，用 `sudo -A` 执行；**任务结束立即删除该文件**。密码不得写进任何交付文件、提交或命令历史。

任何情况下都不要用“解包 .deb、在用户态直接跑 qemu-system-x86_64”来绕开 root：那条路的 QEMU 只带 `none`/`curses` 显示后端，缺 GTK/SDL/SPICE 模块与固件时会连续报 `Display 'gtk' is not available`、`could not load PC BIOS`，最终装不了系统。

-----

## 执行流程

### 0. 选 libvirt 连接

默认 `qemu:///system`：qemu 以 `libvirt-qemu` 身份常驻后台，关终端、退登录都不影响虚拟机，并自带 `default` NAT 网络。

`qemu:///session` 是用户级实例，不要求组权限，但要求完整的登录会话环境。自动化代理启动的 shell（如 DSH）通常不是登录会话，缺 `XDG_RUNTIME_DIR`，常见报错是 `Cannot create user runtime directory '/run/user/<uid>/libvirt'`，因此不作为默认，只在 system 连接确认不可用时退回。

system 连接需要用户属于 `libvirt` 组。`usermod` 的组变更只对新登录会话生效；当前 shell 里直连会报 `Failed to connect to socket to '/var/run/libvirt/libvirt-sock': 权限不够`。两种过渡办法，任选其一：

```bash
sg libvirt -c "virsh -c qemu:///system list"      # 单条命令借组，不需要重新登录
sudo virsh -c qemu:///system list                 # 用 root，仅限 virsh；virt-viewer 见下
```

不要把 `virt-viewer` 放在 `sudo` 下运行：root 的图形窗口会和桌面会话抢显示，并往 root 家目录写配置。

### 1. 安装并启动 libvirt

```bash
bash scripts/01-install-kvm.sh       # 需要 root 的交互式终端
```

Ubuntu 24.04 装完 `libvirt-daemon-system` 会带 `libvirtd.service`；有的发行版改成模块化守护进程，脚本会自动判断该起 `libvirtd` 还是 `virtqemud.socket virtnetworkd.socket virtstoraged.socket`。

验证：

```bash
systemctl is-active libvirtd                    # 或三个 socket 都是 active
id -nG | tr ' ' '\n' | grep -x libvirt          # 当前 shell 是否已带组权限
virsh -c qemu:///system net-list --all          # default 网络应为 active，Autostart=yes
```

`default` 网络没起来时用 `sudo virsh net-start default && sudo virsh net-autostart default`。

### 2. 建磁盘并定义虚拟机

```bash
bash scripts/02-create-vm.sh
```

脚本做三件事：在镜像目录建 80 GiB 精简置备的 qcow2、渲染 `win10.xml` 占位符、`virt-xml-validate` 通过后 `virsh define`。镜像目录按上面的路径约定解析，脚本会打印实际使用的路径。

**磁盘不要放在 `$HOME`**：家目录通常是 750，`libvirt-qemu` 不是属主，读不到盘；AppArmor 的 libvirt 配置也只放行标准镜像目录。两个因素叠加，放在家目录会在启动时报权限错误。

**同名域会被覆盖**：脚本发现 `win10` 已定义时会先 `destroy` 再 `undefine --nvram`。已有虚拟机要保留时，先改 `win10.xml` 里的 `<name>`，或不要执行这一步。

验证：

```bash
virsh -c qemu:///system dominfo win10 | grep -E 'Name|State|Persistent'
virsh -c qemu:///system domblklist win10        # sda 指向镜像目录里的 win10.qcow2
```

### 3. 取得 Windows 10 ISO

首选官方直链，链接带签名、生成后要立刻下载：

```bash
python3 scripts/win10-iso-url.py            # 打印简体中文 x64 直链
aria2c -x 16 -s 16 -k 1M --continue=true --file-allocation=none \
  -d . -o Win10_22H2_Chinese_Simplified_x64.iso "<直链>"
```

直链过期或换 IP 会返回 403，重新生成即可。简体中文 x64 镜像为 6,096,424,960 字节（约 6.1 GB）；下载完先核对字节数，再挂载。用户已有 ISO 时直接问清路径，不必再下载。

接口细节、代理用法、备用来源见 `references/iso-download.md`。

### 4. 挂 ISO 并开机

```bash
bash scripts/03-attach-iso.sh ./Win10_22H2_Chinese_Simplified_x64.iso
```

脚本会把 ISO 复制到镜像目录（qemu 只在该目录有读权限），挂到 `sdb` 光驱，然后启动。改光驱用 `--config`（持久）和 `--live`（运行中）两个层面；**不要用 `--update`**：它只改持久配置，运行中的光驱仍挂着旧媒体，输出却像是已经生效。

验证：

```bash
virsh -c qemu:///system domstate win10          # running
virsh -c qemu:///system domblklist win10        # sdb 有 ISO 路径
virsh -c qemu:///system domdisplay win10        # spice://127.0.0.1:5900
```

### 5. 安装系统

图形窗口里由用户点击（这是默认方式）：

```bash
virt-viewer --connect qemu:///system win10      # 组权限未生效时：sg libvirt -c "virt-viewer --connect qemu:///system win10"
```

无人盯着屏幕时，用截图和按键推进，每一步都以截图为准：

```bash
virsh -c qemu:///system screenshot win10 /tmp/s.png --screen 0
virsh -c qemu:///system send-key win10 KEY_TAB
virsh -c qemu:///system send-key win10 KEY_ENTER
```

安装要点：

1. 语言页直接下一步，选“现在安装”。
2. 没有产品密钥时选“我没有产品密钥”，再选版本（家庭版/专业版）。
3. 安装类型选“自定义：仅安装 Windows（高级）”。
4. 直接选中那块 80 GiB 磁盘下一步，系统会自动分区，不要手动新建。
5. 期间自动重启数次，属正常；不要在这些重启时断电。
6. OOBE 账户页选“离线账户”（部分版本显示为“我没有 Internet 连接” → “继续执行受限设置”），可跳过微软账号建本地账户。
7. Cortana/隐私页按 `Tab` 再 `Enter` 选“以后再说”，不要选“接受”。

进度不必猜：`virsh domblkinfo win10 sda --human`（或看 qcow2 的 `du`）持续增长说明在写盘；安装完成后分配量会到 10 GB 以上。

### 6. 收尾

```bash
bash scripts/04-eject-iso.sh     # 装完就弹盘，避免每次开机停在 Press any key to boot from CD
bash scripts/start-win10.sh      # 之后日常启停用它：默认启动并开窗口
bash scripts/start-win10.sh -h   # 还有 status / stop / stop -f / eject 子命令
```

装完系统后可选装 spice-guest-tools（自适应分辨率、剪贴板互通）。它不影响能否开机；镜像在 `https://www.spice-space.org/download/windows/spice-guest-tools/spice-guest-tools-latest.exe`，约 10 MB，下载后复制进虚拟机内安装。

-----

## 规格与取舍

| 项目 | 取值 | 理由 |
|---|---|---|
| 内存 | 12 GiB（宿主 ≥ 24 GiB 时）；否则取宿主一半 | 低于 8 GiB 时 Windows 10 更新会很慢 |
| vCPU | 6（宿主 ≥ 12 线程时）；否则取 1/3~1/2 | 超分过多会让安装阶段变慢 |
| 磁盘 | 80 GiB qcow2，`preallocation=metadata` | 精简置备，初始只占几百 MB |
| 机型/固件 | q35 + SeaBIOS | Windows 10 直接支持，不需要 UEFI 变量盘 |
| 磁盘总线 | SATA(AHCI) | 安装盘自带驱动，免 virtio 驱动 ISO |
| 网卡 | e1000e + `default` NAT | 同样免驱动，装完即可上网 |
| 显示 | SPICE + QXL，只听 `127.0.0.1` | 支持动态分辨率与剪贴板；不对外暴露端口 |
| 时钟 | `localtime` + hypervclock | 否则 Windows 时区会差 8 小时 |

逐项说明与 XML 陷阱见 `references/domain-xml.md`。

-----

## 成功判据

- 定义成功：`dominfo` 里 `Persistent: yes`。
- 启动成功：`domstate` 为 `running`，`domdisplay` 有 SPICE 地址，截图能看到画面（不是黑屏）。
- 安装成功：磁盘分配量 > 10 GB，且截图出现 OOBE 或桌面。
- 收尾成功：`domblklist` 里 sdb 的 Source 为空，重启后直接进 Windows。

没有命令输出或截图支撑时，不要说“装好了”。

-----

## 明确不要做

- 不要把 sudo 密码写进脚本、仓库或交付文件；askpass 文件用完即删。
- 不要用 `change-media --update`，改用 `--config` + `--live`。
- 不要以 root 运行 `virt-viewer`。
- 不要在 OOBE 未完成时强制断电；`virsh destroy` 等效拔电源，可能留下未完成的系统。必须先和用户确认。
- 不要混用 `<os><boot dev>` 与设备上的 `<boot order>`，libvirt 会拒绝定义。
- 不要把磁盘或 ISO 放在 `$HOME` 下给 system 连接用。
- 不要凭记忆拼 ISO 直链；链接一次一签。

-----

## 回滚

用户要求撤销时，按顺序执行并逐项确认：

```bash
IMAGE_DIR="${WIN10_IMAGE_DIR:-/var/lib/libvirt/images}"
virsh -c qemu:///system destroy win10 2>/dev/null || true
virsh -c qemu:///system undefine win10 --nvram 2>/dev/null || virsh -c qemu:///system undefine win10
sudo rm -f "$IMAGE_DIR/win10.qcow2"
sudo sh -c "rm -f '$IMAGE_DIR'/Win10_*.iso"   # 镜像目录通常是 711，通配符要在 root 的 shell 里展开
[ -n "${SUDO_ASKPASS:-}" ] && rm -f "$SUDO_ASKPASS"
```

`IMAGE_DIR` 要和在 `02-create-vm.sh` 里解析出的目录一致；不确定时直接看脚本输出。

卸载软件包是另一件事，先问用户是否真的要删（会连带影响其它虚拟机）：

```bash
sudo apt remove --purge qemu-kvm qemu-utils libvirt-daemon-system libvirt-clients virt-manager virt-viewer
```

-----

## 参考

| 需要时读 | 内容 |
|---|---|
| `references/domain-xml.md` | 每段 XML 为什么这样写、两个必踩的校验错误 |
| `references/iso-download.md` | 官方直链握手、aria2 断点续传、代理与备用来源 |
| `references/troubleshooting.md` | 症状 → 原因 → 处置的排查表 |
| `scripts/` | 01 安装、02 建域、03 挂盘开机、04 弹盘、start-win10.sh 日常管理、win10-iso-url.py 取链 |

<details>
<summary>Dev Note</summary>

流程与参数在 Ubuntu 24.04、QEMU 8.2.2、libvirt 10.0.0 上完成过真实安装：Windows 10 22H2 简体中文 x64 装机成功并进入桌面。XML 通过 `virt-xml-validate`；ISO 直链脚本能生成可下载的链接（HTTP 206）。

`change-media --update` 只改持久配置：弹出后 `domblklist` 仍显示 ISO，改用 `--live` 才真正弹出。

</details>
