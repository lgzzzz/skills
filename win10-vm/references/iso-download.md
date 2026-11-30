# 取得 Windows 10 ISO

微软的下载页要求浏览器执行脚本、并先通过一组会话校验，才会给出带签名的 ISO 直链。本页记录可复现的取链流程、下载参数与备用来源。

-----

## 首选：官方直链脚本

```bash
python3 scripts/win10-iso-url.py --list      # 先确认接口可用，列出语言与 SKU
python3 scripts/win10-iso-url.py             # 简体中文 x64
```

输出形如：

```
SKU:      16061 (Chinese (Simplified))
x64 直链: https://software.download.prss.microsoft.com/dbazure/Win10_22H2_Chinese_Simplified_x64v1.iso?t=...
x32 直链: https://software.download.prss.microsoft.com/dbazure/Win10_22H2_Chinese_Simplified_x32v1.iso?t=...
```

脚本内部按下面的顺序走握手（全部是微软下载页自己用的接口）：

1. `GET https://vlscppe.microsoft.com/tags?org_id=...&session_id=<uuid>` 打点。
2. `GET https://ov-df.microsoft.com/mdt.js?...` 取回加密参数 `w` 与 `rticks`。
3. `GET https://ov-df.microsoft.com/?session_id=...&w=...&mdt=...&rticks=...` 回填，session 才算有效。
4. 先访问下载页拿 cookie；取直链前**新建 session 并重新握手**，再调 `GetProductDownloadLinksBySku`。

关键约束：**取链接要用新 session**。拿 SKU 列表的那个 session 直接去取链接会返回空列表；脚本因此在两步之间重新握手。

常用参数：

| 参数 | 作用 |
|---|---|
| `--locale zh-CN` | 下载语言，默认简体中文 |
| `--sku 16061` | 指定 SKU，跳过语言选择 |
| `--list` | 只打印 SKU 与语言 |
| `--json` | 输出原始 JSON，便于取其它字段 |

接口改版时脚本会报“握手响应里找不到 w / rticks”或“SKU 列表为空”。这时改用用户已有的 ISO，或按备用来源处理，不要反复重试。

-----

## 下载

直链带签名，生成后立刻下载；换 IP、放太久都会 403，重新生成即可。

```bash
aria2c -x 16 -s 16 -k 1M --continue=true --file-allocation=none \
  -d ~/下载 -o Win10_22H2_Chinese_Simplified_x64.iso "<直链>"
```

单线程 curl 在长途链路上常常只有 0.2 MB/s，16 线程能到 4~6 MB/s。`--file-allocation=none` 让进度可以直接看文件实际占用；`--continue=true` 支持断点续传。

没有 aria2 时退回 curl，但**不要加 `--max-time`**：超时会留下被截断的文件，看起来像下载完了。

```bash
curl -L -C - --retry 5 --retry-all-errors \
  -A "Mozilla/5.0 (Windows NT 10.0; Win64; x64)" \
  -o ~/下载/Win10_22H2_Chinese_Simplified_x64.iso "<直链>"
```

下载耗时按 10~20 分钟估算（6 GB、4~6 MB/s）。放到后台跑，用文件大小判断进度，不要阻塞在一条命令里。

-----

## 校验

```bash
f=~/下载/Win10_22H2_Chinese_Simplified_x64.iso
stat -c '%s bytes' "$f"      # 应为 6096424960
file "$f"                    # ISO 9660 CD-ROM filesystem data
```

简体中文 x64 的官方大小是 **6,096,424,960 字节**。字节数对不上就是没下完或链接返回了错误页，删掉重下，不要挂载残缺镜像。

想进一步确认内容，可以只读挂载后看关键文件：

```bash
sudo mkdir -p /mnt/win10iso && sudo mount -o loop,ro "$f" /mnt/win10iso
ls /mnt/win10iso/sources/install.wim /mnt/win10iso/bootmgr
sudo umount /mnt/win10iso
```

-----

## 备用来源

1. **用户已有镜像**：直接问路径，优先使用；挂载前同样核对文件类型。
2. **英文版**：`python3 scripts/win10-iso-url.py --locale en-US`，装完再装中文语言包。
3. **其它语言 SKU**：`--list` 里的 `Id` 配合 `--sku` 使用。
4. **第三方镜像站**：微软直链不可用时才考虑，且必须由用户确认来源可信；ISO 会被修改或重新打包，装进虚拟机的系统可能不可信。

不论来源，进入下一步前都确认文件是 ISO 9660 且大小合理。

-----

## 网络与代理

本机能直连微软 CDN 时不需要代理。需要代理时：

```bash
# curl 走本地 SOCKS5（DNS 也交给代理解析）
curl -L --socks5-hostname 127.0.0.1:10808 -C - -o win10.iso "<直链>"

# aria2 走同一代理
aria2c --all-proxy=socks5://127.0.0.1:10808 -x 16 -s 16 --continue=true -o win10.iso "<直链>"
```

代理端口以本机实际配置为准。握手阶段如果走代理失败，先直连试一次：微软的校验接口对来源 IP 敏感。
