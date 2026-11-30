# skills

我的 DeepSeek Harness（DSH）技能集合。每个顶层目录是一个独立技能，包含 `SKILL.md`，按需附带 `scripts/` 与 `references/`。

## 技能列表

| 技能 | 用途 |
|---|---|
| [video-subtitle](video-subtitle/) | 给中文视频/音频离线生成字幕，输出同名 `.srt` 供 mpv 自动加载；支持批量、领域热词、时间轴修整与质检 |
| [win10-vm](win10-vm/) | 在 Debian/Ubuntu 上用 KVM/QEMU + libvirt 创建 Windows 10 虚拟机，含官方 ISO 直链获取、装机收尾与排查 |

### video-subtitle

- 引擎：FunASR SeACo-Paraformer + fsmn-vad + ct-punc，纯 CPU，音频不出本机。
- 输入视频或音频，输出同名 SRT；与视频同目录时 mpv 自动加载。
- 自带环境安装脚本、术语表和故障排查文档。
- 实测：8 分钟视频约 35 秒出字幕；90 分钟视频约 5–7 分钟。
- 仅手动触发：`disable-model-invocation: true`，不会出现在模型自动技能目录中，在输入框键入 `/video-subtitle` 使用。

用法、参数和质检标准见 [video-subtitle/SKILL.md](video-subtitle/SKILL.md)。

### win10-vm

- 机型 q35 + SeaBIOS，磁盘 SATA(AHCI)、网卡 e1000e：Windows 安装盘自带驱动，不需要 virtio 驱动 ISO。
- 自带脚本：安装 kvm/libvirt、建 qcow2 与定义域、挂 ISO 开机、装机后弹盘、日常启停；另有官方 ISO 直链脚本与 domain XML 模板。
- 关键约束：装软件包与写 `/var/lib/libvirt/images` 需要 root；磁盘不能放家目录；改光驱用 `--config`/`--live`，不要用 `--update`。
- 实测：Ubuntu 24.04、QEMU 8.2.2、libvirt 10.0.0 上完成过一次真实安装。

用法、规格取舍与排查表见 [win10-vm/SKILL.md](win10-vm/SKILL.md)。

## 安装

DSH 从以下位置发现技能（按优先级）：

1. `<项目>/.dsh/skills/`
2. `<项目>/.agents/skills/`
3. `$DSH_HOME/skills/`（默认 `~/.dsh/skills/`）
4. `~/.agents/skills/`

克隆后把技能目录放进任一位置即可：

```bash
git clone https://github.com/lgzzzz/skills.git ~/skills
cp -r ~/skills/video-subtitle ~/.dsh/skills/
cp -r ~/skills/win10-vm ~/.dsh/skills/
```

更新时先 `git -C ~/skills pull`，再重新复制对应目录。技能依赖和验证方式写在各自 `SKILL.md` 里；`video-subtitle` 首次使用需要按 `scripts/setup.sh` 下载模型。

## 说明

- 技能是给 AI 代理读取的指令与脚本，不是可独立执行的安装包。
- 每个技能自包含：不读取仓库外的文件；运行环境与模型由技能内的 `scripts/setup.sh` 安装到该技能的 `.runtime/`（已 gitignore）。
- 各技能默认使用本地模型与本地文件，不向第三方上传内容（以各技能说明为准）。
