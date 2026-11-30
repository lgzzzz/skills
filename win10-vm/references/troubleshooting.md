# 排查表

按“症状 → 原因 → 处置”查。命令默认带 `-c qemu:///system`；当前 shell 没有 libvirt 组权限时，用 `sg libvirt -c "virsh ..."` 包一层。

-----

## 先按这个顺序定位

```bash
systemctl is-active libvirtd                         # 1. 守护进程
virsh -c qemu:///system list --all                   # 2. 连接与域
virsh -c qemu:///system dominfo win10                # 3. 域定义
virsh -c qemu:///system domblklist win10             # 4. 磁盘与光驱
virsh -c qemu:///system domdisplay win10             # 5. 显示
virsh -c qemu:///system screenshot win10 /tmp/s.png  # 6. 画面
```

哪一步先失败就先修哪一步，不要跳着猜。

-----

## 连接与权限

| 症状 | 原因 | 处置 |
|---|---|---|
| `Failed to connect to socket to '/var/run/libvirt/libvirt-sock': 权限不够` | 当前 shell 不在 `libvirt` 组（`usermod` 只对新登录会话生效） | `sg libvirt -c "virsh -c qemu:///system list"` 过渡；或让用户注销重登，`id -nG` 里出现 `libvirt` 才算生效 |
| `Cannot create user runtime directory '/run/user/1000/libvirt': 权限不够` | 用 `qemu:///session`，但当前 shell 不是登录会话，没有 `XDG_RUNTIME_DIR` | 改用 `qemu:///system`；确实要用 session 时在桌面终端里运行 |
| `Failed to connect to the hypervisor`，没有任何细节 | libvirtd 没起，或三个模块化 socket 都没起 | `sudo systemctl start libvirtd`（或 `virtqemud.socket`），再 `systemctl is-active` |
| `virsh` 命令不存在 | 软件包没装 | 回到 `scripts/01-install-kvm.sh` |

-----

## 定义与启动

| 症状 | 原因 | 处置 |
|---|---|---|
| `unsupported configuration: per-device boot elements cannot be used together with os/boot elements` | `<os>` 里的 `<boot dev>` 和设备上的 `<boot order>` 混用 | 删掉 `<os>` 里的 `<boot>`，只保留设备级 `order`；见 `domain-xml.md` |
| `Relax-NG validity error : Extra element ... in interleave` | 设备里多了不存在的子元素或属性（如 `controller` 下的 `<model>`、`graphics` 的 `listen` 属性） | 按报错行号删掉非法元素；地址交给 libvirt 分配 |
| `Failed to define domain ... unsupported configuration` | XML 结构合法但语义不合法 | 读完整报错，改 XML 后重跑 `02-create-vm.sh` |
| 启动报磁盘权限错误 | 磁盘放在 `$HOME`（750），`libvirt-qemu` 读不到；AppArmor 也只放行标准目录 | 磁盘挪到 `/var/lib/libvirt/images/`，属主 `libvirt-qemu:kvm`、权限 644 |
| 启动报 ISO 权限错误 | ISO 在家目录，或权限不是 644 | `03-attach-iso.sh` 会复制到镜像目录；手动挂载时同样复制并 `chmod 644` |
| 启动报 `Network 'default' is not active` | `default` 网络没启动 | `sudo virsh net-start default && sudo virsh net-autostart default` |
| 启动报 `could not load PC BIOS` / `Display 'gtk' is not available` | 用的是用户态解包的 QEMU，缺固件与显示模块 | 停止这条路，按 `01-install-kvm.sh` 正常安装软件包 |

-----

## 显示与操作

| 症状 | 原因 | 处置 |
|---|---|---|
| `virt-viewer` 没反应或窗口闪退 | 无图形会话、组权限不足，或 virt-viewer 未装 | 检查 `echo $DISPLAY $WAYLAND_DISPLAY`；`command -v virt-viewer`；组权限用 `sg libvirt -c "virt-viewer --connect qemu:///system win10"` |
| 窗口黑屏 | 虚拟机没在跑、SPICE 端口未就绪，或 Windows 还在引导 | `domstate` 应为 `running`；`domdisplay` 应有 `spice://127.0.0.1:5900`；再 `screenshot` 确认 |
| root 下 `virt-viewer` 报显示相关错误 | root 的图形会话与桌面用户冲突 | 不要用 sudo 跑 `virt-viewer`，用 `sg libvirt` |
| 截图全黑但 `domstate` 是 running | 客户机尚未初始化显示 | 等 30~60 秒再截；安装阶段用 `dd` 之外的写盘增长辅助判断 |
| 鼠标在窗口里“跑飞” | 没加 USB tablet | 模板已含 `<input type="tablet" bus="usb"/>`；旧定义用 `virt-xml win10 --add-device --input tablet,bus=usb` 补 |

-----

## 安装推进

| 症状 | 原因 | 处置 |
|---|---|---|
| 画面停在语言页不动 | 正常等待输入 | 用户在窗口里点击；无人时 `send-key KEY_RETURN` 推进 |
| OOBE 停在 Cortana/隐私页 | 等待选择 | `send-key KEY_TAB` 再 `KEY_ENTER` 选“以后再说” |
| `virsh shutdown` 长时间不生效 | 系统停在 OOBE 或登录界面，ACPI 服务没接管 | 先等 60 秒；确认可以断电后再 `virsh destroy`，并告知用户风险 |
| 安装进度不动 | 看磁盘分配量判断 | `virsh domblkinfo win10 sda --human`；持续增长说明在写盘 |
| 每次开机停在 `Press any key to boot from CD` | 光驱还挂着安装 ISO | `bash scripts/04-eject-iso.sh` |

-----

## 光驱与媒体

| 症状 | 原因 | 处置 |
|---|---|---|
| `change-media --eject --update` 报成功，`domblklist` 仍显示 ISO | `--update` 只改持久配置，运行中的光驱没变 | 用 `--live`（运行中）和 `--config`（持久）分别处理；脚本已按此写 |
| `change-media` 报 `Device ... is already in use` | 先把 `--force` 补上，再检查是否指定了正确的 target（`sdb`） | `virsh domblklist win10` 确认 target 后再改 |
| 想重装系统但光驱是空的 | ISO 被弹出了 | `virsh change-media win10 sdb --insert /var/lib/libvirt/images/Win10_22H2_Chinese_Simplified_x64.iso --config` |

-----

## 下载

| 症状 | 原因 | 处置 |
|---|---|---|
| 文件大小明显小于 6,096,424,960 字节 | `curl --max-time` 截断，或链接中途失效 | 删掉残缺文件，用 aria2 `--continue=true` 重下，下完核对字节数 |
| 直链返回 403 | 签名过期或来源 IP 变了 | 重新运行 `win10-iso-url.py` 生成新链接 |
| `--list` 输出为空 | 会话校验接口改版，或网络被拦 | 换网络/代理重试一次；仍失败就用用户已有 ISO |
| 下载速度只有 0.2 MB/s | 单连接长途链路 | 用 aria2 16 线程；仍慢时挂代理 |
| spice-guest-tools 只有 2 MB | 下载被截断（完整约 10 MB） | 删除重下，核对大小；它只影响分辨率与剪贴板，不影响开机 |

-----

## 收尾检查

```bash
virsh -c qemu:///system domblklist win10     # sdb 的 Source 应为空
virsh -c qemu:///system domstate win10       # 重启后应能直接进 Windows
bash scripts/start-win10.sh status           # 状态、IP、磁盘占用、窗口
```

`start-win10.sh status` 同时验证了连接、域、网络租约和磁盘分配，是收尾阶段最快的自检。
