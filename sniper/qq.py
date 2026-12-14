"""QQ 群监听：OneBot 11 正向 WebSocket 客户端（适配 NapCat / LLOneBot 等实现）。

收到群消息后：
  1. 过滤群号 / 自己发的消息 / 可选关键词
  2. 取图片消息 -> 下载 -> 交给 Runner 解码二维码并抢报名
  3. 可选：识别文字消息里的表单链接（默认关闭，可用 url_allow_regex 限定域名）
"""
from __future__ import annotations

import asyncio
import json
import re
from typing import Any

import aiohttp

from .extract import extract_urls
from .log import Logger, stopwatch
from .runner import Runner

CQ_IMAGE_RE = re.compile(r"\[CQ:image,([^\]]*)\]")
CQ_AT_RE = re.compile(r"\[CQ:at,[^\]]*\]")
UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)


def _cq_unescape(s: str) -> str:
    return (
        s.replace("&#44;", ",").replace("&#91;", "[").replace("&#93;", "]").replace("&amp;", "&")
    )


def parse_message(message: Any) -> tuple[str, list[dict]]:
    """兼容 OneBot 数组消息段与 CQ 码字符串两种格式，返回 (纯文本, 图片列表)。"""
    texts: list[str] = []
    images: list[dict] = []
    if isinstance(message, list):
        for seg in message:
            if not isinstance(seg, dict):
                continue
            typ = seg.get("type")
            d = seg.get("data") or {}
            if typ == "text":
                texts.append(str(d.get("text", "")))
            elif typ == "image":
                images.append({"file": str(d.get("file") or ""), "url": str(d.get("url") or "")})
    elif isinstance(message, str):
        for m in CQ_IMAGE_RE.finditer(message):
            kv: dict[str, str] = {}
            for part in m.group(1).split(","):
                if "=" in part:
                    k, v = part.split("=", 1)
                    kv[k.strip()] = _cq_unescape(v.strip())
            images.append({"file": kv.get("file", ""), "url": kv.get("url", "")})
        plain = _cq_unescape(CQ_AT_RE.sub(" ", CQ_IMAGE_RE.sub(" ", message)))
        texts.append(plain)
    return "".join(texts), images


class OneBotClient:
    def __init__(self, cfg: dict, runner: Runner, logger: Logger):
        self.cfg = cfg
        self.qq = cfg["qq"]
        self.runner = runner
        self.log = logger
        self._ws: Any = None
        self._session: aiohttp.ClientSession | None = None
        self._pending: dict[str, asyncio.Future] = {}
        self._echo = 0
        self._tasks: set[asyncio.Task] = set()
        self._connected_once = False

    # ------------------------------------------------------------------ 连接

    async def run_forever(self) -> None:
        backoff = 1.0
        first_fail = True
        while True:
            try:
                async with aiohttp.ClientSession() as session:
                    self._session = session
                    await self._connect_and_loop(session)
                backoff = 1.0
            except asyncio.CancelledError:
                raise
            except aiohttp.WSServerHandshakeError as e:
                if first_fail:
                    self.log.error(
                        f"连接 QQ 机器人失败（HTTP {e.status}）。检查 NapCat 是否启动、端口是否为 {self.qq['ws_url']}、"
                        "access_token 是否与 NapCat 配置一致。"
                    )
                    first_fail = False
                else:
                    self.log.warn(f"连接 QQ 机器人失败（HTTP {e.status}），{backoff:.0f}s 后重试")
            except Exception as e:
                if first_fail:
                    self.log.error(
                        f"无法连接 QQ 机器人 {self.qq['ws_url']}（{type(e).__name__}: {str(e)[:100]}）。"
                        "请确认 NapCat 已启动并开启了正向 WebSocket。程序会持续重连…"
                    )
                    first_fail = False
                else:
                    self.log.warn(f"QQ 机器人连接断开（{type(e).__name__}），{backoff:.0f}s 后重连")
            finally:
                self._ws = None
                self._session = None
                for fut in list(self._pending.values()):
                    if not fut.done():
                        fut.set_exception(ConnectionError("QQ 连接已断开"))
                self._pending.clear()
            await asyncio.sleep(backoff)
            backoff = min(backoff * 1.8, 10.0)

    async def _connect_and_loop(self, session: aiohttp.ClientSession) -> None:
        ws_url = str(self.qq["ws_url"]).strip()
        token = str(self.qq.get("access_token") or "").strip()
        headers = {}
        connect_url = ws_url
        if token:
            headers["Authorization"] = f"Bearer {token}"
            sep = "&" if "?" in ws_url else "?"
            connect_url = f"{ws_url}{sep}access_token={token}"
        async with session.ws_connect(connect_url, headers=headers, heartbeat=30, max_msg_size=0) as ws:
            self._ws = ws
            self.log.ok(f"已连接 QQ 机器人: {ws_url} —— 等待群消息中（Ctrl+C 退出）")
            async for msg in ws:
                if msg.type == aiohttp.WSMsgType.TEXT:
                    try:
                        data = json.loads(msg.data)
                    except Exception:
                        continue
                    self._dispatch(data)
                elif msg.type in (aiohttp.WSMsgType.ERROR, aiohttp.WSMsgType.CLOSED, aiohttp.WSMsgType.CLOSE):
                    break

    def _dispatch(self, data: dict) -> None:
        if not isinstance(data, dict):
            return
        echo = data.get("echo")
        if echo is not None and echo in self._pending:
            fut = self._pending.get(echo)
            if fut and not fut.done():
                fut.set_result(data)
            return
        if data.get("post_type") != "message" or data.get("message_type") != "group":
            return
        t_arrival = stopwatch()
        task = asyncio.create_task(self._on_group_message(data, t_arrival))
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    # ------------------------------------------------------------------ 处理群消息

    async def _on_group_message(self, data: dict, t_arrival: float) -> None:
        try:
            qq = self.qq
            group_id = data.get("group_id")
            user_id = data.get("user_id")
            if qq.get("ignore_self", True) and user_id is not None and user_id == data.get("self_id"):
                return
            groups = qq.get("group_ids") or []
            if groups and group_id not in groups:
                return
            # 有些实现会把 group_id 序列化成字符串，统一成 int 再比一次
            if groups and str(group_id) not in {str(g) for g in groups}:
                return

            text, images = parse_message(data.get("message"))
            keywords = qq.get("text_keywords") or []
            if keywords and not any(str(k) in text for k in keywords):
                return

            source = f"QQ群{group_id}·用户{user_id}·msg{data.get('message_id', '?')}"

            if images:
                self.log.info(f"收到群 {group_id} 的图片消息（发送者 {user_id}，共 {len(images)} 张），开始下载…")
                for img in images:
                    res = await self._handle_image(img, source, t_arrival)
                    if res is not None:
                        return

            if qq.get("handle_text_url") and text:
                allow = qq.get("_allow_rx") or []
                for u in extract_urls(text):
                    if allow and not any(rx.search(u) for rx in allow):
                        continue
                    await self.runner.handle_url(u, source=source + "·文本链接", t_arrival=t_arrival)
        except Exception as e:
            self.log.error(f"处理群消息时出错: {type(e).__name__}: {str(e)[:160]}")

    async def _handle_image(self, img: dict, source: str, t_arrival: float):
        data: bytes | None = None
        url = img.get("url") or ""
        if url:
            try:
                data = await self._download(url)
            except Exception as e:
                self.log.warn(f"图片直链下载失败（{type(e).__name__}），尝试 get_image 接口…")
        if data is None and img.get("file"):
            try:
                info = await self.call_action("get_image", {"file": img["file"]})
                u2 = str(info.get("url") or "")
                if u2:
                    data = await self._download(u2)
            except Exception as e:
                self.log.warn(f"get_image 获取图片失败: {type(e).__name__}: {str(e)[:100]}")
        if not data:
            self.log.warn("图片下载失败，跳过这条图片消息")
            return None
        self.log.info(f"图片已下载（{len(data) / 1024:.0f} KB），开始识别二维码…")
        return await self.runner.handle_image(data, source=source, t_arrival=t_arrival)

    async def _download(self, url: str) -> bytes:
        if self._session is None:
            raise ConnectionError("QQ 连接未就绪")
        headers = {"User-Agent": UA, "Referer": "https://q.qq.com/"}
        timeout = aiohttp.ClientTimeout(total=8)
        async with self._session.get(url, headers=headers, timeout=timeout) as r:
            r.raise_for_status()
            return await r.read()

    async def call_action(self, action: str, params: dict, timeout: float = 6.0) -> dict:
        ws = self._ws
        if ws is None:
            raise ConnectionError("QQ 连接未就绪")
        self._echo += 1
        echo = f"sniper-{self._echo}"
        fut: asyncio.Future = asyncio.get_running_loop().create_future()
        self._pending[echo] = fut
        try:
            await ws.send_str(json.dumps({"action": action, "params": params, "echo": echo}))
            data = await asyncio.wait_for(fut, timeout)
        finally:
            self._pending.pop(echo, None)
        if not isinstance(data, dict):
            raise RuntimeError(f"OneBot 返回异常: {data!r}")
        if data.get("status") == "failed" or (data.get("retcode") not in (0, None)):
            raise RuntimeError(f"OneBot 调用 {action} 失败: retcode={data.get('retcode')} {data.get('wording') or data.get('msg') or ''}")
        return data.get("data") or {}
