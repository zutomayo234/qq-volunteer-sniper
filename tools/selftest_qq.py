#!/usr/bin/env python3
"""QQ 监听链路自测：起一个假的 OneBot 11 WebSocket 服务端 + 本地模拟报名表，
然后真正运行 `python sniper.py run`，验证：

  1. token 鉴权连接成功（Authorization: Bearer + access_token 查询参数）
  2. 其它群的图片消息 -> 被忽略
  3. 机器人自己发的消息 -> 被忽略
  4. 目标群里的二维码图片消息 -> 下载图片 -> 解码 -> 填表 -> 提交成功
  5. 1 秒内群里再发一次同样的二维码 -> 被去重，不重复提交

用法: python tools/selftest_qq.py
"""
from __future__ import annotations

import asyncio
import json
import os
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tools"))

import qrcode  # type: ignore
import yaml
from aiohttp import WSMsgType, web

from mock_form_server import start_server

TOKEN = "selftest-token"
GROUP_OK = 111222
GROUP_OTHER = 999888
SELF_ID = 10001

FAILS: list[str] = []
PASSES = 0


def check(name: str, cond: bool, detail: str = "") -> None:
    global PASSES
    if cond:
        PASSES += 1
    else:
        FAILS.append(name)
    print(f"  [{'PASS' if cond else 'FAIL'}] {name}" + (f"  -> {detail}" if detail else ""))


class FakeOneBot:
    def __init__(self, qr_bytes: bytes, qr_port_holder: list[int]):
        self.qr_bytes = qr_bytes
        self.qr_port_holder = qr_port_holder
        self.ws: web.WebSocketResponse | None = None
        self.connected = asyncio.Event()
        self.received: list[dict] = []

    async def ws_handler(self, request: web.Request):
        auth = request.headers.get("Authorization", "")
        q_token = request.query.get("access_token", "")
        if auth != f"Bearer {TOKEN}" and q_token != TOKEN:
            return web.Response(status=401, text="unauthorized")
        ws = web.WebSocketResponse()
        await ws.prepare(request)
        self.ws = ws
        self.connected.set()
        async for msg in ws:
            if msg.type == WSMsgType.TEXT:
                try:
                    self.received.append(json.loads(msg.data))
                except Exception:
                    pass
        return ws

    async def qr_handler(self, request: web.Request):
        return web.Response(body=self.qr_bytes, content_type="image/png")

    async def send(self, payload: dict) -> None:
        assert self.ws is not None
        await self.ws.send_str(json.dumps(payload, ensure_ascii=False))


def group_msg(message_id: int, group_id: int, user_id: int, image_url: str, text: str = "志愿报名，扫码填表") -> dict:
    return {
        "time": int(time.time()),
        "self_id": SELF_ID,
        "post_type": "message",
        "message_type": "group",
        "sub_type": "normal",
        "message_id": message_id,
        "group_id": group_id,
        "user_id": user_id,
        "message": [
            {"type": "text", "data": {"text": text}},
            {"type": "image", "data": {"file": f"{message_id}.png", "url": image_url, "sub_type": 0, "summary": ""}},
        ],
        "raw_message": f"[CQ:image,file={message_id}.png,url={image_url}]",
    }


async def read_results(cfg_path: Path) -> list[dict]:
    p = cfg_path.parent / "run_logs" / "results.jsonl"
    if not p.exists():
        return []
    return [json.loads(x) for x in p.read_text(encoding="utf-8").splitlines() if x.strip()]


async def wait_for(predicate, timeout: float, interval: float = 0.05):
    import inspect

    deadline = time.perf_counter() + timeout
    while time.perf_counter() < deadline:
        val = predicate()
        if inspect.isawaitable(val):
            val = await val
        if val:
            return val
        await asyncio.sleep(interval)
    return None


async def main() -> int:
    mock_form, _state = start_server(0)
    form_port = mock_form.server_address[1]
    form_url = f"http://127.0.0.1:{form_port}/form"

    qr_img = qrcode.make(form_url)
    qr_buf = tempfile.SpooledTemporaryFile()
    qr_img.save(qr_buf, format="PNG")
    qr_buf.seek(0)
    qr_bytes = qr_buf.read()

    fake = FakeOneBot(qr_bytes, [])
    app = web.Application()
    app.router.add_get("/", fake.ws_handler)
    app.router.add_get("/qr.png", fake.qr_handler)
    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, "127.0.0.1", 0)
    await site.start()
    ob_port = site._server.sockets[0].getsockname()[1]  # type: ignore
    qr_url = f"http://127.0.0.1:{ob_port}/qr.png"

    tmp = Path(tempfile.mkdtemp(prefix="sniper-qqtest-"))
    with open(ROOT / "config.example.yaml", encoding="utf-8") as f:
        cfg = yaml.safe_load(f)
    cfg["qq"]["ws_url"] = f"ws://127.0.0.1:{ob_port}/"
    cfg["qq"]["access_token"] = TOKEN
    cfg["qq"]["group_ids"] = [GROUP_OK]
    cfg["fill"]["headless"] = True
    cfg["fill"]["browser_channel"] = os.environ.get("SNIPER_BROWSER", "") or "auto"
    cfg["runtime"]["log_dir"] = "run_logs"
    cfg_path = tmp / "config.yaml"
    cfg_path.write_text(yaml.safe_dump(cfg, allow_unicode=True, sort_keys=False), encoding="utf-8")

    print(f"模拟表单: {form_url}")
    print(f"模拟 OneBot: ws://127.0.0.1:{ob_port}/  (token={TOKEN})")
    print(f"临时目录: {tmp}\n")

    env = dict(os.environ, PYTHONIOENCODING="utf-8")
    proc = await asyncio.create_subprocess_exec(
        sys.executable, str(ROOT / "sniper.py"), "run", "-c", str(cfg_path),
        cwd=str(tmp), stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT, env=env,
    )
    lines: list[str] = []

    async def pump():
        assert proc.stdout is not None
        while True:
            raw = await proc.stdout.readline()
            if not raw:
                break
            line = raw.decode("utf-8", errors="replace").rstrip()
            lines.append(line)
            print("  | " + line)

    pump_task = asyncio.create_task(pump())

    try:
        # 1) 等待客户端连上
        ok = await wait_for(fake.connected.is_set, 15)
        check("sniper.py run 连接上 OneBot（token 鉴权通过）", bool(ok))

        # 2) 干扰消息：别的群、机器人自己
        await fake.send(group_msg(9001, GROUP_OTHER, 20001, qr_url))
        await fake.send(group_msg(9002, GROUP_OK, SELF_ID, qr_url))
        await asyncio.sleep(1.2)
        rows = await read_results(cfg_path)
        check("其它群 / 机器人自己的消息被忽略", len(rows) == 0, f"results={len(rows)}")

        # 3) 目标群的二维码图片
        t_post = time.perf_counter()
        await fake.send(group_msg(10001, GROUP_OK, 20002, qr_url))
        rows = await wait_for(lambda: _rows_or_none(cfg_path), 20) or []
        if not rows:
            rows = await read_results(cfg_path)
        wall = time.perf_counter() - t_post
        row = rows[-1] if rows else {}
        check("收到二维码图片并完成提交", row.get("outcome") == "success", f"outcome={row.get('outcome')} msg={row.get('message')}")
        if row:
            print(
                f"  [INFO] 群消息发出 -> 提交成功 全程墙钟 {wall:.2f}s；"
                f"程序内耗时 {row['latency_ms']:.0f}ms = 下载+解码 {row.get('decode_ms') or 0:.0f}ms + "
                f"页面 {row['page_ms']:.0f}ms + 填表 {row['fill_ms']:.0f}ms + 提交确认 {row['submit_ms']:.0f}ms"
            )
            check("全程在几秒内完成", wall < 5.0, f"{wall:.2f}s")

        # 4) 去重：再发一次同样的二维码
        count_before = len(await read_results(cfg_path))
        await fake.send(group_msg(10002, GROUP_OK, 20003, qr_url))
        await asyncio.sleep(2.0)
        count_after = len(await read_results(cfg_path))
        check("同一个二维码再次出现 -> 被去重，不重复提交", count_after == count_before == 1, f"{count_before} -> {count_after}")
        dedupe_logged = await wait_for(lambda: "重复链接" in "\n".join(lines), 0.1)
        check("日志里明确提示了去重跳过", bool(dedupe_logged))
    finally:
        try:
            proc.terminate()
            await asyncio.wait_for(proc.wait(), 8)
        except Exception:
            try:
                proc.kill()
            except Exception:
                pass
        pump_task.cancel()
        await runner.cleanup()
        mock_form.shutdown()

    print("\n" + "=" * 60)
    print(f"QQ 链路自测完成: {PASSES} 项通过, {len(FAILS)} 项失败")
    if FAILS:
        print("失败项: " + "; ".join(FAILS))
    import shutil

    shutil.rmtree(tmp, ignore_errors=True)
    return 1 if FAILS else 0


async def _rows_or_none(cfg_path: Path):
    rows = await read_results(cfg_path)
    return rows if rows else None


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
