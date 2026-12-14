# -*- coding: utf-8 -*-
"""NapCat WebUI API + OneBot 11 工具封装（供可视化面板后端调用）。"""
from __future__ import annotations

import asyncio
import base64
import hashlib
import io
import json
import os
import socket
import time
import uuid
from pathlib import Path

import aiohttp

CRED_FILE = Path(__file__).resolve().parent / ".napcat_cred"


def _looks_like_napcat(p: Path) -> bool:
    try:
        return (
            (p / "config").is_dir()
            or (p / "napcat.mjs").is_file()
            or (p / "NapCatWinBootMain.exe").is_file()
            or (p / "launcher.bat").is_file()
        )
    except OSError:
        return False


def detect_napcat_dir() -> Path:
    """自动探测本机 NapCat 的 NapCat.Shell 目录（环境变量 NAPCAT_DIR 优先）。"""
    env = os.environ.get("NAPCAT_DIR", "").strip()
    if env:
        return Path(env)
    home = Path.home()
    cands: list[Path] = []
    # 项目目录下随包附带（便携整合包）
    cands.append(Path(__file__).resolve().parent.parent / "NapCat" / "NapCat.Shell")
    for base in (home, Path("C:/"), Path("D:/"), Path("E:/")):
        for rel in ("NapCat/NapCat.Shell", "NapCatQQ/NapCat.Shell", "napcat/NapCat.Shell",
                    "NapCat/NapCatQQ/NapCat.Shell", "Program Files/NapCat/NapCat.Shell"):
            cands.append(base / rel)
    cands.append(home / "NapCat")
    for c in cands:
        if _looks_like_napcat(c):
            return c.resolve()
    return home / "NapCat" / "NapCat.Shell"


def detect_launcher(napcat_dir: Path) -> str:
    """在 NapCat 安装目录里找一个可用的启动脚本（.bat / .cmd）。"""
    d = Path(napcat_dir)
    dirs = [(d.parent, ["启动NapCat*.bat", "*NapCat*.bat", "launcher.bat"]),
            (d, ["启动NapCat*.bat", "*NapCat*.bat", "launcher.bat", "*启动*.bat", "*.bat"])]
    for folder, pats in dirs:
        try:
            if not folder.is_dir():
                continue
        except OSError:
            continue
        for pat in pats:
            try:
                hits = sorted(h for h in folder.glob(pat) if h.is_file())
            except OSError:
                hits = []
            if hits:
                return str(hits[0])
    return ""


NAPCAT_DIR = detect_napcat_dir()


# --------------------------------------------------------------------------- 配置读取


def _read_json(p: Path) -> dict:
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except Exception:
        return {}


def napcat_dir() -> Path:
    return Path(os.environ.get("NAPCAT_DIR", str(NAPCAT_DIR)))


def webui_cfg() -> dict:
    return _read_json(napcat_dir() / "config" / "webui.json")


def onebot_cfg() -> dict:
    """返回 onebot11 的 websocketServers[0]（或默认值）。"""
    d = _read_json(napcat_dir() / "config" / "onebot11.json")
    try:
        srv = (d.get("network") or {}).get("websocketServers") or []
        if srv:
            s = srv[0]
            return {
                "host": s.get("host") or "127.0.0.1",
                "port": int(s.get("port") or 3001),
                "token": s.get("token") or "",
            }
    except Exception:
        pass
    return {"host": "127.0.0.1", "port": 3001, "token": ""}


def tcp_open(host: str, port: int, timeout: float = 0.8) -> bool:
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


# --------------------------------------------------------------------------- WebUI 客户端


class NapCat:
    def __init__(self):
        self._cred: str | None = None
        if CRED_FILE.exists():
            try:
                self._cred = CRED_FILE.read_text(encoding="utf-8").strip() or None
            except Exception:
                self._cred = None

    # ---- 基础
    def _base(self) -> tuple[str, str]:
        c = webui_cfg()
        port = int(c.get("port") or 6099)
        return f"http://127.0.0.1:{port}/api", str(c.get("token") or "")

    async def _login(self, session: aiohttp.ClientSession) -> str:
        base, token = self._base()
        h = hashlib.sha256((token + ".napcat").encode()).hexdigest()
        async with session.post(base + "/auth/login", json={"hash": h}) as r:
            d = await r.json(content_type=None)
        if d.get("code") != 0:
            raise RuntimeError("NapCat WebUI 登录失败: " + str(d.get("message")))
        cred = d["data"]["Credential"]
        self._cred = cred
        try:
            CRED_FILE.write_text(cred, encoding="utf-8")
        except Exception:
            pass
        return cred

    async def call(self, method: str, path: str, body: dict | None = None, timeout: float = 4.0):
        base, _ = self._base()
        if not path.startswith("/"):
            path = "/" + path
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=timeout)) as s:
            for attempt in (0, 1):
                if not self._cred:
                    await self._login(s)
                headers = {"Authorization": "Bearer " + self._cred}
                async with s.request(method, base + path, json=body if body is not None else {}, headers=headers) as r:
                    raw = await r.read()
                    if r.status == 401 and attempt == 0:
                        self._cred = None
                        continue
                    if r.status >= 400 and not raw:
                        raw = b"{}"
                    try:
                        return json.loads(raw.decode("utf-8", "replace"))
                    except Exception:
                        return {"code": -1, "message": raw.decode("utf-8", "replace")[:300]}

    # ---- 业务接口
    async def status(self) -> dict:
        try:
            d = await self.call("POST", "/QQLogin/CheckLoginStatus", {}, timeout=2.0)
            data = d.get("data") or {}
            return {
                "webui_up": True,
                "isLogin": bool(data.get("isLogin")),
                "loginPhase": data.get("loginPhase") or "",
                "loginError": data.get("loginError") or "",
                "coreReady": bool(data.get("coreReady")),
                "isOffline": bool(data.get("isOffline")),
                "qrcodeurl": data.get("qrcodeurl") or "",
            }
        except Exception as e:
            return {"webui_up": False, "isLogin": False, "loginPhase": "offline", "loginError": str(e), "coreReady": False, "isOffline": False, "qrcodeurl": ""}

    async def login_info(self) -> dict:
        try:
            d = await self.call("POST", "/QQLogin/GetQQLoginInfo", {}, timeout=2.0)
            return d.get("data") or {}
        except Exception:
            return {}

    async def qr_png(self, refresh: bool = False) -> tuple[bytes, str]:
        if refresh:
            try:
                await self.call("POST", "/QQLogin/RefreshQRcode", {}, timeout=3.0)
            except Exception:
                pass
        st = await self.status()
        url = st.get("qrcodeurl") or ""
        if not url:
            d = await self.call("POST", "/QQLogin/GetQQLoginQrcode", {}, timeout=3.0)
            url = ((d.get("data") or {}).get("qrcode")) or ""
        if not url:
            raise RuntimeError("NapCat 没有返回二维码（可能已经登录）")
        import qrcode

        img = qrcode.make(url, box_size=9, border=2)
        buf = io.BytesIO()
        img.save(buf, format="PNG")
        return buf.getvalue(), url

    async def quick_list(self) -> list:
        try:
            d = await self.call("POST", "/QQLogin/GetQuickLoginListNew", {}, timeout=3.0)
            return d.get("data") or []
        except Exception:
            return []

    async def quick_login(self, uin: str) -> dict:
        return await self.call("POST", "/QQLogin/SetQuickLogin", {"uin": str(uin)}, timeout=5.0)


# --------------------------------------------------------------------------- OneBot 调用


async def onebot_call(action: str, params: dict | None = None, timeout: float = 4.0) -> dict:
    cfg = onebot_cfg()
    url = f"ws://{cfg['host']}:{cfg['port']}"
    headers = {"Authorization": "Bearer " + cfg["token"]} if cfg["token"] else {}
    echo = "gui-" + uuid.uuid4().hex[:8]
    async with aiohttp.ClientSession() as s:
        async with s.ws_connect(url, headers=headers, timeout=timeout, heartbeat=15) as ws:
            await ws.send_json({"action": action, "params": params or {}, "echo": echo})
            deadline = time.monotonic() + timeout
            while True:
                left = deadline - time.monotonic()
                if left <= 0:
                    raise TimeoutError("OneBot 响应超时")
                msg = await asyncio.wait_for(ws.receive(), timeout=left)
                if msg.type != aiohttp.WSMsgType.TEXT:
                    raise RuntimeError(f"OneBot 连接中断: {msg.type}")
                d = json.loads(msg.data)
                if d.get("echo") == echo:
                    return d


async def onebot_status() -> dict:
    cfg = onebot_cfg()
    if not tcp_open(cfg["host"], cfg["port"], 0.6):
        return {"up": False, "user_id": None, "nickname": ""}
    try:
        d = await onebot_call("get_login_info", {}, timeout=2.5)
        data = d.get("data") or {}
        return {"up": d.get("status") == "ok", "user_id": data.get("user_id"), "nickname": data.get("nickname") or ""}
    except Exception as e:
        return {"up": False, "user_id": None, "nickname": "", "error": str(e)}


async def onebot_groups() -> list:
    try:
        d = await onebot_call("get_group_list", {}, timeout=3.5)
        out = []
        for g in d.get("data") or []:
            out.append({
                "group_id": g.get("group_id"),
                "group_name": g.get("group_name") or "",
                "member_count": g.get("member_count") or 0,
                "max_member_count": g.get("max_member_count") or 0,
            })
        return out
    except Exception:
        return []


def b64_data_url(png: bytes) -> str:
    return "data:image/png;base64," + base64.b64encode(png).decode("ascii")
