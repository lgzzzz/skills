# Domain XML 的取舍与校验

解释 `scripts/win10.xml` 为什么写成现在这样，以及手改 XML 时最容易踩的两个校验错误。改 XML 前先读这一页；具体内容以 `scripts/win10.xml` 为准，本文不复述全文。

-----

## 校验方式

```bash
python3 - <<'PY'
src = open('scripts/win10.xml').read()
net = '<interface type="network"><mac address="52:54:00:b4:f7:21"/><source network="default"/><model type="e1000e"/></interface>'
xml = src.replace('__DISK_PATH__', '/path/to/win10.qcow2')   # 仅用于校验，路径不必真实存在
xml = xml.replace('__MAC__', '52:54:00:b4:f7:21').replace('__NETWORK__', net)
open('/tmp/render.xml', 'w').write(xml)
PY
virt-xml-validate /tmp/render.xml domain
```

`Relax-NG validity error` 说明元素放错了位置或用了不存在的属性；`定义时` 才报错的多半是 libvirt 的语义限制，`virt-xml-validate` 看不出来。

-----

## 两个必踩的错误

**混用两种启动顺序。** `<os>` 里写了 `<boot dev="cdrom"/>`，设备上又写 `<boot order="1"/>`，`virsh define` 会直接拒绝：

```
error: unsupported configuration: per-device boot elements cannot be used together with os/boot elements
```

模板统一用设备级 `<boot order>`：光驱 `1`、系统盘 `2`。要换顺序就只改这两个数字，并删掉 `<os>` 里所有 `<boot>`。

**凭想象往设备里塞子元素。** 下面三处都会让校验或定义失败：

| 写法 | 问题 |
|---|---|
| `<controller type="pci" model="pcie-root-port"><model name="pcie-root-port"/></controller>` | `controller` 不允许 `model` 子元素 |
| `<memballoon model="virtio"><address .../></memballoon>` | 让 libvirt 自己分配地址，别写死 |
| `<graphics type="spice" autoport="yes" listen="127.0.0.1">` | `graphics` 没有 `listen` 属性；监听地址写在 `<listen>` 子元素里 |

原则：只钉住必须钉的（磁盘/光驱的 SATA 地址、光驱与系统盘的 PCI 槽位），其余地址交给 libvirt 生成，手写的地址最容易和其他设备冲突。

-----

## 逐段说明

### 机型与固件

`<type arch="x86_64" machine="q35">hvm</type>`：q35 是 ICH9 芯片组，SATA 与 PCIe 支持完整；SeaBIOS（默认固件）对 Windows 10 够用，不需要 OVMF 变量盘。要上 Windows 11 才需要 UEFI + TPM，那是另一套模板。

### hyperv 与 CPU

`<hyperv mode="custom">` 打开一组 enlightenments（`relaxed`、`vapic`、`spinlocks`、`vpindex`、`runtime`、`synic`、`stimer`、`frequencies`、`tlbflush`、`ipi`）。它们让 Windows 走半虚拟化的时钟与中断路径，明显降低空闲 CPU 占用。

`<cpu mode="host-passthrough">` 把宿主 CPU 特性直通给客户机；`<feature policy="disable" name="hypervisor"/>` 隐藏 KVM 的 hypervisor 位，避免 Windows 把自己当虚拟机而关掉某些特性。`migratable="on"` 只是让 XML 在不同 CPU 间更宽容。

### 时钟

`<clock offset="localtime">` 是给 Windows 用的：Windows 把 RTC 当本地时间，宿主用 UTC 时会让客户机差 8 小时。`<timer name="hypervclock" present="yes"/>` 配合上面的 hyperv，提供稳定的参考时钟。

### 磁盘

系统盘 `sda` 走 SATA，`<driver name="qemu" type="qcow2" discard="unmap"/>` 让客户机的 TRIM 能回收空间。qcow2 由 `qemu-img create -o preallocation=metadata` 创建，逻辑 80 GiB，实际占用随写入增长。

光驱 `sdb` 也走 SATA，`<readonly/>`，初始没有 `<source>`，等 `03-attach-iso.sh` 用 `change-media` 挂载。空光驱是合法的，虚拟机可以先定义后挂盘。

`<address type="drive" controller="0" bus="0" target="0" unit="N"/>` 把两块盘钉在同一个 AHCI 控制器的不同端口上。

### 网络

system 连接用 `<interface type="network"><source network="default"/>`，走 libvirt 的 NAT 网桥，虚拟机通过 DHCP 拿到 `192.168.122.x`。session 连接没有 `default` 网络，模板会换成 `<interface type="user"/>`（QEMU 内置 NAT）。网卡固定 `e1000e`：Windows 10 自带驱动，装完即能上网，不需要额外挂 virtio-win ISO。

MAC 用 QEMU 的 `52:54:00` 前缀加随机三段，避免同网段冲突。

### 显示

`<video><model type="qxl" .../></video>` 配 `<graphics type="spice" autoport="yes">`，监听地址显式写成 `127.0.0.1`：SPICE 不对外网暴露，只有宿主机能连。装系统时 `virt-viewer` 通过 libvirt 连接自动找到端口。

### 输入与其它

`tablet` 用 USB 总线，鼠标在窗口里移动不会“跑飞”；`keyboard`、`mouse` 同样走 USB，配合 `qemu-xhci` 控制器。`memballoon model="virtio"` 预留内存气球，客户机装了 virtio 驱动后宿主机才能真正回收空闲内存；地址不写死。

-----

## 改完之后的检查

```bash
bash -n scripts/*.sh                     # 脚本语法
virt-xml-validate /tmp/render.xml domain # 结构
virsh -c qemu:///system define /tmp/render.xml
virsh -c qemu:///system start win10      # 起得来才算通过
virsh -c qemu:///system domdisplay win10 # 有 spice:// 才算显示正常
```

`start` 失败时的错误信息会直接指出哪个设备不合法；先修 XML，再重跑 `02-create-vm.sh`。
