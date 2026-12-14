"""从二维码内容 / 文本中提取报名链接。"""
from __future__ import annotations

import re
from urllib.parse import urlsplit, urlunsplit

URL_RE = re.compile(r"https?://[^\s'\"<>()（）【】\[\]，,。；;、]+", re.IGNORECASE)
# 没有协议头的裸域名，例如 www.wjx.cn/vm/xxxx.aspx
BARE_HOST_RE = re.compile(
    r"^(?:www\.)?[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?(?:\.[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?)*\.[a-z]{2,}(?::\d+)?(?:/\S*)?$",
    re.IGNORECASE,
)


def clean_url(url: str) -> str:
    """去掉首尾空白与常见尾随标点。"""
    url = url.strip().strip("<>\"'")
    url = url.rstrip(".,;:!?)）】]，。；、")
    return url


def extract_urls(text: str) -> list[str]:
    """从任意文本里提取 http(s) 链接（保持出现顺序、去重）。"""
    if not text:
        return []
    found = [clean_url(m.group(0)) for m in URL_RE.finditer(text)]
    out: list[str] = []
    for u in found:
        if u and u not in out:
            out.append(u)
    return out


def payload_to_urls(payload: str) -> list[str]:
    """二维码原始内容 -> 候选链接列表。

    兼容：
      - 纯链接 https://www.wjx.cn/vm/xxxx.aspx
      - 文案+链接 "志愿报名：https://..."
      - 裸域名 www.wjx.cn/vm/xxxx.aspx
      - 链接被转义成 &amp; 的 HTML 片段
    """
    if not payload:
        return []
    raw = payload.replace("&amp;", "&").strip()
    urls = extract_urls(raw)
    if urls:
        return urls
    # 整段就是一个裸域名/路径
    compact = raw.strip()
    if compact and "\n" not in compact and BARE_HOST_RE.match(compact):
        return ["https://" + compact.lstrip("/")]
    return []


def normalize_url(url: str) -> str:
    """去重用的规范化：去掉 fragment，host 小写。"""
    try:
        parts = urlsplit(url)
        path = parts.path or "/"
        return urlunsplit((parts.scheme.lower(), parts.netloc.lower(), path, parts.query, ""))
    except Exception:
        return url.strip()
