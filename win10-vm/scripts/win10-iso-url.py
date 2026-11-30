#!/usr/bin/env python3
"""获取 Microsoft 官方 Windows 10 ISO 的临时直链。

微软的下载页需要浏览器执行脚本、并通过一组会话校验接口，才肯吐出 ISO 直链。
本脚本按同样的顺序走完握手，直接打印 x64 直链，避免开着浏览器手动点。

用法：
    python3 win10-iso-url.py              # 简体中文 x64
    python3 win10-iso-url.py --list       # 只列出可用语言及其 SKU
    python3 win10-iso-url.py --sku 16061  # 指定 SKU
    python3 win10-iso-url.py --locale en-US

注意：
  * 直链带签名，生成后尽快开始下载；放久了或换 IP 会 403，重新运行即可。
  * 链接指向 Microsoft 官方 CDN（software.download.prss.microsoft.com）。
  * 只依赖 Python 标准库。
"""

import argparse
import http.cookiejar
import json
import re
import sys
import time
import urllib.error
import urllib.request
import uuid

# 微软下载页公开使用的连接器参数。若接口改版，先用 --list 验证仍能拿到 SKU。
ORG = "y6jn8c31"
PROFILE = "606624d44113"
INSTANCE = "560dc9f3-1aa5-4a2f-b63c-9e18f8d0e175"
EDITION = 2618  # Windows 10 (multi-edition)
PAGE = "https://www.microsoft.com/zh-cn/software-download/windows10ISO"
UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)


def make_opener():
    jar = http.cookiejar.CookieJar()
    return urllib.request.build_opener(urllib.request.HTTPCookieProcessor(jar))


def get(opener, url, referer=None):
    headers = {
        "User-Agent": UA,
        "Accept": "application/json, text/javascript, */*; q=0.01",
        "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
    }
    if referer:
        headers["Referer"] = referer
    req = urllib.request.Request(url, headers=headers)
    with opener.open(req, timeout=30) as resp:
        return resp.read().decode("utf-8", "replace")


def handshake(opener, sid):
    """微软的会话校验：先打点，再取加密参数 w，最后回填。"""
    get(opener, f"https://vlscppe.microsoft.com/tags?org_id={ORG}&session_id={sid}")
    mdt = get(
        opener,
        f"https://ov-df.microsoft.com/mdt.js?instanceId={INSTANCE}&PageId=si&session_id={sid}",
    )
    match = re.search(r"[?&]w=([A-F0-9]+)", mdt)
    rticks = re.search(r'rticks="\+?(\d+)', mdt)
    if not match or not rticks:
        raise RuntimeError("握手响应里找不到 w / rticks，接口可能已改版")
    get(
        opener,
        "https://ov-df.microsoft.com/?session_id=%s&CustomerId=%s&PageId=si&w=%s&mdt=%d&rticks=%s"
        % (sid, INSTANCE, match.group(1), int(time.time() * 1000), rticks.group(1)),
    )


def list_skus(opener, sid, locale):
    url = (
        "https://www.microsoft.com/software-download-connector/api/"
        "getskuinformationbyproductedition?profile=%s&productEditionId=%d"
        "&SKU=undefined&friendlyFileName=undefined&Locale=%s&sessionID=%s"
        % (PROFILE, EDITION, locale, sid)
    )
    data = json.loads(get(opener, url))
    return data.get("Skus", [])


def download_options(opener, sid, sku, locale):
    url = (
        "https://www.microsoft.com/software-download-connector/api/"
        "GetProductDownloadLinksBySku?profile=%s&ProductEditionId=undefined"
        "&SKU=%s&friendlyFileName=undefined&Locale=%s&sessionID=%s"
        % (PROFILE, sku, locale, sid)
    )
    data = json.loads(get(opener, url, referer=PAGE))
    return data.get("ProductDownloadOptions", [])


def pick_sku(skus, locale):
    """优先中文语言包，其次与 Locale 完全匹配的第一项。"""
    for sku in skus:
        blob = "%s %s" % (sku.get("Language", ""), sku.get("LocalizedLanguage", ""))
        if "Chinese" in blob or "中文" in blob:
            return sku
    if skus:
        return skus[0]
    raise RuntimeError("SKU 列表为空，接口可能已改版")


def main():
    parser = argparse.ArgumentParser(description="打印 Windows 10 ISO 官方直链")
    parser.add_argument("--sku", help="指定 SKU（见 --list）")
    parser.add_argument("--locale", default="zh-CN", help="下载语言，默认 zh-CN")
    parser.add_argument("--list", action="store_true", help="只列出 SKU 与语言")
    parser.add_argument("--json", action="store_true", help="以 JSON 输出")
    args = parser.parse_args()

    opener = make_opener()
    sid = str(uuid.uuid4())
    handshake(opener, sid)
    get(opener, PAGE)
    skus = list_skus(opener, sid, args.locale)

    if args.list:
        for sku in skus:
            print("%-8s %-28s %s" % (sku.get("Id"), sku.get("Language"), sku.get("LocalizedLanguage")))
        return 0

    sku = None
    if args.sku:
        sku = next((s for s in skus if str(s.get("Id")) == str(args.sku)), None)
        if sku is None:
            raise RuntimeError("SKU %s 不在列表里，用 --list 查看可用值" % args.sku)
    else:
        sku = pick_sku(skus, args.locale)

    # 直链接口要新的 session：复用旧 session 会返回空列表。
    sid = str(uuid.uuid4())
    handshake(opener, sid)
    options = download_options(opener, sid, sku["Id"], args.locale)
    if not options:
        raise RuntimeError("接口没有返回下载项；稍后重试或改用 --locale en-US")

    picked = {"x64": None, "x32": None, "other": []}
    for opt in options:
        uri = opt.get("Uri", "")
        if "x64" in uri and picked["x64"] is None:
            picked["x64"] = opt
        elif "x32" in uri or "x86" in uri:
            picked["x32"] = opt
        else:
            picked["other"].append(opt)

    if args.json:
        print(json.dumps({"sku": sku, "options": options}, ensure_ascii=False, indent=2))
        return 0

    print("SKU:      %s (%s)" % (sku.get("Id"), sku.get("Language")))
    if picked["x64"]:
        print("x64 直链: %s" % picked["x64"]["Uri"])
    if picked["x32"]:
        print("x32 直链: %s" % picked["x32"]["Uri"])
    if not picked["x64"] and not picked["x32"]:
        for opt in options:
            print("直链:     %s" % opt.get("Uri"))
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except urllib.error.HTTPError as exc:
        print("HTTP %s：接口拒绝了请求，稍后重试或换网络（代理）" % exc.code, file=sys.stderr)
        sys.exit(1)
    except (RuntimeError, urllib.error.URLError, TimeoutError) as exc:
        print("失败：%s" % exc, file=sys.stderr)
        sys.exit(1)
