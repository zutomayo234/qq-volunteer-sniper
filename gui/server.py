# -*- coding: utf-8 -*-
"""志愿突击 · 可视化控制台后端（aiohttp）。

启动：
    python gui/server.py              # 默认监听 0.0.0.0:8788，并自动打开浏览器窗口
    python gui/server.py --port 8788 --no-open
"""
from __future__ import annotations

import argparse
import asyncio
import base64
import io
import json
import os
import subprocess
import sys
import time
from pathlib import Path

import aiohttp
from aiohttp import web

GUI_DIR = Path(__file__).resolve().parent
ROOT = GUI_DIR.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
if str(GUI_DIR) not in sys.path:
    sys.path.insert(0, str(GUI_DIR))

import engine as eng  # noqa: E402
import napcat  # noqa: E402

WEB_DIR = GUI_DIR / "web"


# =========================================================================== 鉴权中间件


@web.middleware
async def auth_mw(request: web.Request, handler):
    path = request.path
    if path.startswith("/api/wechat/hook"):
        return await handler(request)
    remote = (request.remote or "").replace("::ffff:", "")
    is_local = remote in ("127.0.0.1", "::1", "")
    if is_local:
        return await handler(request)
    e: eng.Engine = request.app["engine"]
    token = request.query.get("token") or request.headers.get("X-App-Token") or request.cookies.get("vs_token")
    if token and token == e.token:
        resp = await handler(request)
        if request.query.get("token"):
            resp.set_cookie("vs_token", token, max_age=30 * 86400, httponly=True, samesite="Lax")
        return resp
    return web.Response(status=401, content_type="text/html", text=(
        "<meta charset='utf-8'><body style='font-family:sans-serif;padding:40px'>"
        "<h2>需要访问令牌 🔑</h2><p>请用手机扫描电脑端面板「设置 → 手机访问」里的二维码，"
        "或访问 <code>http://&lt;电脑IP&gt;:端口/?token=令牌</code></p></body>"))


# =========================================================================== 工具函数


def json_ok(data=None, **kw):
    out = {"ok": True}
    if isinstance(data, dict):
        out.update(data)
    elif data is not None:
        out["data"] = data
    out.update(kw)
    return web.json_response(out)


def json_err(msg: str, status: int = 200, **kw):
    out = {"ok": False, "error": msg}
    out.update(kw)
    return web.json_response(out, status=status)


async def read_json(request: web.Request) -> dict:
    try:
        return await request.json()
    except Exception:
        return {}


def decode_b64_image(s: str) -> bytes:
    if not s:
        raise ValueError("空的图片数据")
    if "," in s and s.strip().lower().startswith("data:"):
        s = s.split(",", 1)[1]
    return base64.b64decode(s)


# =========================================================================== 页面 / 静态 / WebSocket


async def index(request: web.Request):
    return web.FileResponse(WEB_DIR / "index.html", headers={"Cache-Control": "no-store"})


async def ws_handler(request: web.Request):
    e: eng.Engine = request.app["engine"]
    remote = (request.remote or "").replace("::ffff:", "")
    if remote not in ("127.0.0.1", "::1", ""):
        token = request.query.get("token") or request.cookies.get("vs_token")
        if token != e.token:
            return web.Response(status=401, text="unauthorized")
    ws = web.WebSocketResponse(heartbeat=25)
    await ws.prepare(request)
    e.ws_clients.add(ws)
    try:
        await ws.send_json({"type": "hello", "logs": e.recent_logs(150), "engine": e.engine_info()})
        async for msg in ws:
            if msg.type == aiohttp.WSMsgType.TEXT:
                try:
                    d = json.loads(msg.data)
                except Exception:
                    continue
                if d.get("type") == "ping":
                    await ws.send_json({"type": "pong", "t": int(time.time())})
    finally:
        e.ws_clients.discard(ws)
    return ws


# =========================================================================== 状态聚合


async def _groups_cached(e: eng.Engine, force: bool = False) -> list:
    cache = e.groups_cache
    if not force and cache["data"] and time.time() - cache["ts"] < 6:
        return cache["data"]
    data = await napcat.onebot_groups()
    if data:
        cache["data"] = data
        cache["ts"] = time.time()
    return cache["data"] or data


async def build_state(e: eng.Engine) -> dict:
    nst, ninfo, obs = await asyncio.gather(
        napcat.NapCat().status(), napcat.NapCat().login_info(), napcat.onebot_status(),
        return_exceptions=True,
    )
    if isinstance(nst, Exception):
        nst = {"webui_up": False, "isLogin": False, "loginPhase": "offline", "loginError": str(nst)}
    if isinstance(ninfo, Exception):
        ninfo = {}
    if isinstance(obs, Exception):
        obs = {"up": False}
    groups = await _groups_cached(e) if obs.get("up") else (e.groups_cache["data"] or [])
    cfg, _errs = e.parse_config()
    qq = cfg.get("qq") or {}
    prof = cfg.get("profile") or {}
    listen_ids = [int(x) for x in (qq.get("group_ids") or []) if str(x).isdigit()]
    srv = e.settings.get("server") or {}
    port = int(srv.get("port") or 8788)
    token = e.token
    lan_urls = [f"http://{ip}:{port}/?token={token}" for ip in eng.lan_ips()]
    mock = e.mock_running()
    return {
        "ok": True,
        "time": int(time.time()),
        "engine": e.engine_info(),
        "job": e.job_label,
        "napcat": nst if isinstance(nst, dict) else {},
        "login_info": ninfo if isinstance(ninfo, dict) else {},
        "onebot": obs if isinstance(obs, dict) else {"up": False},
        "groups": [
            {**g, "listening": g.get("group_id") in listen_ids} for g in groups
        ],
        "config": {
            "qq": qq,
            "profile": prof,
            "fill_headless": (cfg.get("fill") or {}).get("headless", True),
            "group_ids": listen_ids,
            "match_rules_count": len(cfg.get("match_rules") or []),
            "choice_rules_count": len(cfg.get("choice_rules") or []),
        },
        "mock": {"running": mock, "port": e.mock_port, "url": f"http://127.0.0.1:{e.mock_port}/form"},
        "results": e.recent_results(15),
        "stats": e.result_stats(),
        "server": {
            "port": port,
            "host": srv.get("host") or "0.0.0.0",
            "local_url": f"http://127.0.0.1:{port}/",
            "lan_urls": lan_urls,
            "token": token,
            "webui_url": f"http://127.0.0.1:{int(napcat.webui_cfg().get('port') or 6099)}/webui/",
        },
        "wechat": {
            "secret": (e.settings.get("wechat") or {}).get("webhook_secret", ""),
            "notify_enabled": bool((e.settings.get("wechat") or {}).get("notify_enabled")),
            "notify_webhook_url": (e.settings.get("wechat") or {}).get("notify_webhook_url", ""),
            "hook_path": "/api/wechat/hook",
        },
    }


async def api_state(request: web.Request):
    return json_ok(await build_state(request.app["engine"]))


# =========================================================================== 引擎控制


async def api_engine_start(request):
    e: eng.Engine = request.app["engine"]
    return json_ok(await e.start_engine())


async def api_engine_stop(request):
    e: eng.Engine = request.app["engine"]
    return json_ok(await e.stop_engine())


async def api_engine_restart(request):
    e: eng.Engine = request.app["engine"]
    return json_ok(await e.restart_engine())


# =========================================================================== 配置


async def api_config_get(request):
    e: eng.Engine = request.app["engine"]
    data, errs = e.parse_config()
    return json_ok({
        "raw": e.load_config_raw(),
        "data": data,
        "errors": errs,
        "warnings": e.validate_config(data) if not errs else [],
        "path": str(eng.CONFIG_PATH),
    })


async def api_config_raw(request):
    e: eng.Engine = request.app["engine"]
    body = await read_json(request)
    raw = body.get("raw")
    if not isinstance(raw, str):
        return json_err("缺少 raw 字段")
    return web.json_response(e.save_config_raw(raw))


async def api_config_structured(request):
    e: eng.Engine = request.app["engine"]
    body = await read_json(request)
    patch = body.get("patch") if isinstance(body.get("patch"), dict) else body
    return web.json_response(e.save_config_structured(patch))


async def api_config_restore(request):
    """从 config.yaml.bak 恢复。"""
    e: eng.Engine = request.app["engine"]
    bak = eng.CONFIG_PATH.with_suffix(".yaml.bak")
    if not bak.exists():
        return json_err("没有可恢复的备份")
    eng.CONFIG_PATH.write_text(bak.read_text(encoding="utf-8"), encoding="utf-8")
    e._log("已从备份恢复 config.yaml", "ok")
    return json_ok()


# =========================================================================== 日志 / 结果


async def api_logs(request):
    e: eng.Engine = request.app["engine"]
    n = int(request.query.get("n") or 200)
    return json_ok({"logs": e.recent_logs(min(n, 1000))})


async def api_results(request):
    e: eng.Engine = request.app["engine"]
    return json_ok({"results": e.recent_results(60), "stats": e.result_stats()})


async def api_logfile(request):
    e: eng.Engine = request.app["engine"]
    tail = int(request.query.get("tail") or 200)
    p = eng.ROOT / "run_logs" / "sniper.log"
    if not p.exists():
        return web.Response(text="（还没有日志文件 run_logs/sniper.log）", content_type="text/plain")
    try:
        lines = p.read_text(encoding="utf-8", errors="replace").splitlines()
    except Exception as ex:
        return web.Response(text=f"读取失败: {ex}", content_type="text/plain")
    return web.Response(text="\n".join(lines[-max(1, min(tail, 2000)):]), content_type="text/plain")


async def api_results_download(request):
    p = eng.RESULTS_PATH
    if not p.exists():
        return web.Response(status=404, text="no results yet")
    return web.FileResponse(
        p,
        headers={
            "Content-Disposition": 'attachment; filename="results.jsonl"',
            "Content-Type": "application/x-ndjson; charset=utf-8",
        },
    )


# =========================================================================== 群组监听


async def api_groups(request):
    e: eng.Engine = request.app["engine"]
    force = request.query.get("force") == "1"
    groups = await _groups_cached(e, force=force)
    cfg, _ = e.parse_config()
    listen_ids = [int(x) for x in ((cfg.get("qq") or {}).get("group_ids") or []) if str(x).isdigit()]
    return json_ok({"groups": [{**g, "listening": g.get("group_id") in listen_ids} for g in groups]})


async def api_groups_listen(request):
    e: eng.Engine = request.app["engine"]
    body = await read_json(request)
    try:
        gid = int(body.get("group_id"))
    except Exception:
        return json_err("group_id 无效")
    listen = bool(body.get("listen"))
    cfg, errs = e.parse_config()
    if errs:
        return json_err(errs[0])
    qq = cfg.setdefault("qq", {})
    ids = [int(x) for x in (qq.get("group_ids") or []) if str(x).isdigit()]
    if listen and gid not in ids:
        ids.append(gid)
    if not listen and gid in ids:
        ids.remove(gid)
    qq["group_ids"] = ids
    res = e.save_config_structured({"qq": {"group_ids": ids}})
    if not res.get("ok"):
        return web.json_response(res)
    return json_ok({"group_ids": ids})


# =========================================================================== NapCat / 登录


async def api_napcat_status(request):
    e: eng.Engine = request.app["engine"]
    nc = napcat.NapCat()
    st, info, obs, quick = await asyncio.gather(
        nc.status(), nc.login_info(), napcat.onebot_status(), nc.quick_list(), return_exceptions=True
    )
    if isinstance(st, Exception):
        st = {"webui_up": False}
    return json_ok({
        "napcat": st,
        "info": info if isinstance(info, dict) else {},
        "onebot": obs if isinstance(obs, dict) else {"up": False},
        "quick": quick if isinstance(quick, list) else [],
        "napcat_dir": str(napcat.napcat_dir()),
        "exists": napcat.napcat_dir().exists(),
        "webui_url": f"http://127.0.0.1:{int(napcat.webui_cfg().get('port') or 6099)}/webui/",
    })


async def api_napcat_qr(request):
    e: eng.Engine = request.app["engine"]
    body = await read_json(request)
    refresh = bool(body.get("refresh"))
    try:
        png, url = await napcat.NapCat().qr_png(refresh=refresh)
        return json_ok({"image": napcat.b64_data_url(png), "url": url})
    except Exception as ex:
        return json_err(str(ex))


async def api_napcat_quicklogin(request):
    e: eng.Engine = request.app["engine"]
    body = await read_json(request)
    uin = str(body.get("uin") or e.settings["napcat"].get("account_uin") or "")
    if not uin:
        return json_err("缺少 QQ 号")
    try:
        r = await napcat.NapCat().quick_login(uin)
        return json_ok({"resp": r})
    except Exception as ex:
        return json_err(str(ex))


async def api_napcat_launch(request):
    e: eng.Engine = request.app["engine"]
    launcher = Path(e.settings["napcat"].get("launcher") or "")
    if not launcher.is_file():
        return json_err(
            "本机没有找到 NapCat 启动脚本。这台电脑可能还没安装 NapCatQQ："
            "请先安装 NapCatQQ 并用它登录 QQ 小号，然后在「设置」页填写 NapCat 目录与启动脚本路径"
            f"（当前填写：{launcher if str(launcher) not in ('', '.') else '空'}）。"
            "若 NapCat 已经手动启动，可忽略此提示，直接在本页点「刷新」。"
        )
    try:
        os.startfile(str(launcher))  # 会触发 UAC，用户点「是」即可
        e._log(f"已请求启动 NapCat:{launcher.name}（如弹出 UAC 请点『是』）", "info", "NapCat")
        return json_ok({"message": "已触发启动脚本；若弹出 UAC 请点『是』，稍等几秒点刷新"})
    except Exception as ex:
        return json_err(f"启动失败: {ex}")


async def api_onebot_test(request):
    t0 = time.time()
    d = await napcat.onebot_call("get_login_info", {}, timeout=4.0)
    data = d.get("data") or {}
    return json_ok({"login_info": data, "ms": round((time.time() - t0) * 1000, 1), "raw": d})


# =========================================================================== 工具箱


async def api_tool_selftest(request):
    e: eng.Engine = request.app["engine"]
    body = await read_json(request)
    kind = body.get("kind") or "local"
    if kind == "qq":
        cmd = [sys.executable, "-u", "tools/selftest_qq.py"]
        label = "QQ 模拟自测（6 项）"
    else:
        cmd = [sys.executable, "-u", "tools/selftest.py"]
        label = "离线自测（40 项）"
    res = await e.run_job(label, cmd, timeout=300)
    return web.json_response(res)


async def api_tool_qr_decode(request):
    body = await read_json(request)
    try:
        data = decode_b64_image(body.get("image_base64", ""))
    except Exception as ex:
        return json_err(f"图片数据无效: {ex}")
    try:
        from sniper.extract import payload_to_urls
        from sniper.qr import decode_qr_bytes

        payloads = decode_qr_bytes(data)
        urls: list[str] = []
        for p in payloads:
            for u in payload_to_urls(p):
                if u not in urls:
                    urls.append(u)
        return json_ok({"payloads": payloads, "urls": urls})
    except Exception as ex:
        return json_err(f"识别失败: {ex}")


async def api_tool_qr_make(request):
    body = await read_json(request)
    text = str(body.get("text") or "").strip()
    if not text:
        return json_err("请输入要生成二维码的内容（链接或文本）")
    box = int(body.get("box_size") or 9)
    box = max(4, min(box, 20))
    import qrcode

    img = qrcode.make(text, box_size=box, border=3)
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    png = buf.getvalue()
    out_dir = GUI_DIR / "tmp"
    out_dir.mkdir(exist_ok=True)
    name = f"qr_{int(time.time())}.png"
    (out_dir / name).write_bytes(png)
    return json_ok({"image": napcat.b64_data_url(png), "file": str(out_dir / name), "bytes": len(png)})


async def api_tool_probe(request):
    e: eng.Engine = request.app["engine"]
    body = await read_json(request)
    url = str(body.get("url") or "").strip()
    if not url.startswith(("http://", "https://")):
        return json_err("请输入 http(s) 链接")
    res = await e.run_job("表单探测 probe", [sys.executable, "-u", "sniper.py", "probe", url, "-c", "config.yaml"], timeout=180)
    report_path = eng.ROOT / "probe_report.yaml"
    report = ""
    try:
        if report_path.exists():
            report = report_path.read_text(encoding="utf-8")
    except Exception:
        pass
    res["report"] = report
    return web.json_response(res)


async def api_tool_sniper_qr(request):
    e: eng.Engine = request.app["engine"]
    body = await read_json(request)
    name = "upload"
    try:
        img = decode_b64_image(body.get("image_base64", ""))
    except Exception as ex:
        return json_err(f"图片数据无效: {ex}")
    p = eng.TMP_DIR / f"{name}_{int(time.time())}.png"
    p.write_bytes(img)
    res = await e.run_job("单张二维码抢报名", [sys.executable, "-u", "sniper.py", "qr", str(p), "-c", "config.yaml"], timeout=120)
    return web.json_response(res)


async def api_tool_sniper_url(request):
    e: eng.Engine = request.app["engine"]
    body = await read_json(request)
    url = str(body.get("url") or "").strip()
    if not url.startswith(("http://", "https://")):
        return json_err("请输入 http(s) 链接")
    res = await e.run_job("直接链接抢报名", [sys.executable, "-u", "sniper.py", "url", url, "-c", "config.yaml"], timeout=120)
    return web.json_response(res)


async def api_mock_start(request):
    e: eng.Engine = request.app["engine"]
    return json_ok(await e.mock_start())


async def api_mock_stop(request):
    e: eng.Engine = request.app["engine"]
    return json_ok(await e.mock_stop())


async def api_mock_submissions(request):
    e: eng.Engine = request.app["engine"]
    return json_ok(await e.mock_submissions())


# =========================================================================== 微信接入


def _extract_wechat_image(data: dict, files: dict) -> tuple[bytes | None, str, str]:
    """从 webhook 载荷里取出图片字节，返回 (bytes, source, text)。"""
    src = str(data.get("group_name") or data.get("group") or "微信消息")
    sender = str(data.get("sender") or data.get("from") or "微信")
    text = str(data.get("text") or data.get("content") or "")
    source = f"{src}·{sender}"
    # multipart 上传
    for key in ("image", "file", "picture"):
        f = files.get(key)
        if f is not None and getattr(f, "file", None):
            return f.file.read(), source, text
    b64 = data.get("image_base64") or data.get("image") or data.get("base64")
    if isinstance(b64, str) and b64.strip():
        try:
            return decode_b64_image(b64), source, text
        except Exception:
            pass
    return None, source, text


async def _download(url: str) -> bytes:
    async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=10)) as s:
        async with s.get(url) as r:
            r.raise_for_status()
            return await r.read()


async def handle_wechat_image(e: eng.Engine, img: bytes, source: str, text: str = "", wait: bool = False) -> dict:
    p = eng.TMP_DIR / f"wechat_{int(time.time() * 1000)}.png"
    p.write_bytes(img)
    e._log(f"收到微信图片消息（{source}{'：' + text[:30] if text else ''}），{len(img)} 字节", "info", "微信")
    coro = e.run_job(f"微信图片·{source}", [sys.executable, "-u", "sniper.py", "qr", str(p), "-c", "config.yaml"], timeout=120)
    if wait:
        return await coro
    t = asyncio.create_task(coro)
    e._jobs.add(t)
    t.add_done_callback(lambda x: e._jobs.discard(x))
    return {"queued": True}


async def api_wechat_hook(request: web.Request):
    """通用微信图片消息 Webhook。

    鉴权：?secret=<webhook_secret> 或请求头 X-Webhook-Secret
    载荷（JSON）：{"image_base64": "...", "text": "...", "group": "群名", "sender": "张三"}
                 或 {"image_url": "https://..."}
    也支持 multipart/form-data：字段 image=图片文件，text/group/sender 可选。
    """
    e: eng.Engine = request.app["engine"]
    secret = (e.settings.get("wechat") or {}).get("webhook_secret", "")
    got = request.query.get("secret") or request.headers.get("X-Webhook-Secret") or ""
    if secret and got != secret:
        return json_err("webhook 密钥不正确", status=403)
    data: dict = {}
    files: dict = {}
    ctype = request.content_type or ""
    if ctype.startswith("multipart/"):
        try:
            post = await request.post()
            for k, v in post.items():
                if hasattr(v, "file"):
                    files[k] = v
                else:
                    data[k] = v
        except Exception as ex:
            return json_err(f"multipart 解析失败: {ex}", status=400)
    else:
        data = await read_json(request)
    img, source, text = _extract_wechat_image(data, files)
    if img is None:
        url = data.get("image_url") or data.get("url")
        if isinstance(url, str) and url.startswith(("http://", "https://")):
            try:
                img = await _download(url)
            except Exception as ex:
                return json_err(f"下载图片失败: {ex}", status=400)
    if not img:
        return json_err("没有找到图片：请提供 image_base64 / image_url / multipart 字段 image", status=400)
    res = await handle_wechat_image(e, img, source, text, wait=False)
    return json_ok({"accepted": True, **res})


async def api_wechat_test_hook(request):
    """面板内一键测试：把测试链接生成二维码，再按微信 webhook 同一条链路送入抢报名。"""
    e: eng.Engine = request.app["engine"]
    body = await read_json(request)
    url = str(body.get("url") or f"http://127.0.0.1:{e.mock_port}/form").strip()
    if not url.startswith(("http://", "https://")):
        return json_err("请输入 http(s) 链接")
    import qrcode

    buf = io.BytesIO()
    qrcode.make(url, box_size=9, border=3).save(buf, format="PNG")
    res = await handle_wechat_image(e, buf.getvalue(), "微信链路测试", "测试二维码", wait=True)
    return web.json_response(res)


async def api_wechat_test_notify(request):
    e: eng.Engine = request.app["engine"]
    body = await read_json(request)
    text = str(body.get("text") or "🔔 志愿突击测试通知：微信推送链路正常！")
    wx = e.settings.get("wechat") or {}
    if not wx.get("notify_enabled") or not wx.get("notify_webhook_url"):
        return json_err("请先开启微信通知并填写 Webhook 地址（企业微信群机器人等）")
    ok = await e.send_wechat_notify(text, reason="手动测试")
    return json_ok({"pushed": ok})


# =========================================================================== 设置


async def api_settings_get(request):
    e: eng.Engine = request.app["engine"]
    return json_ok({"settings": e.settings})


async def api_settings_save(request):
    e: eng.Engine = request.app["engine"]
    body = await read_json(request)
    patch = body.get("patch") if isinstance(body.get("patch"), dict) else body
    try:
        s = e.save_settings(patch)
        return json_ok({"settings": s, "note": "已保存；端口/监听地址修改需重启面板后生效"})
    except Exception as ex:
        return json_err(str(ex))


# =========================================================================== 应用装配


def create_app() -> web.Application:
    e = eng.Engine()
    app = web.Application(middlewares=[auth_mw], client_max_size=32 * 1024 * 1024)
    app["engine"] = e
    r = app.router

    async def _on_startup(app):
        e.loop = asyncio.get_running_loop()
        await e.start_watcher()
        e._log(f"可视化控制台已就绪 · 本机 http://127.0.0.1:{e.settings['server']['port']}/", "ok", "面板")
        for ip in eng.lan_ips():
            e._log(f"手机/平板访问（同一 WiFi）: http://{ip}:{e.settings['server']['port']}/?token={e.token}", "info", "面板")

    async def _on_cleanup(app):
        try:
            await e.stop_engine()
        except Exception:
            pass
        try:
            if e.mock_proc and e.mock_proc.returncode is None:
                e.mock_proc.terminate()
        except Exception:
            pass
        if e.watcher_task:
            e.watcher_task.cancel()

    app.on_startup.append(_on_startup)
    app.on_cleanup.append(_on_cleanup)

    r.add_get("/", index)
    r.add_get("/ws", ws_handler)

    r.add_get("/api/state", api_state)
    r.add_post("/api/engine/start", api_engine_start)
    r.add_post("/api/engine/stop", api_engine_stop)
    r.add_post("/api/engine/restart", api_engine_restart)

    r.add_get("/api/config", api_config_get)
    r.add_post("/api/config/raw", api_config_raw)
    r.add_post("/api/config/structured", api_config_structured)
    r.add_post("/api/config/restore", api_config_restore)

    r.add_get("/api/logs", api_logs)
    r.add_get("/api/results", api_results)
    r.add_get("/api/results/download", api_results_download)
    r.add_get("/api/logfile", api_logfile)

    r.add_get("/api/groups", api_groups)
    r.add_post("/api/groups/listen", api_groups_listen)

    r.add_get("/api/napcat/status", api_napcat_status)
    r.add_post("/api/napcat/qr", api_napcat_qr)
    r.add_post("/api/napcat/quicklogin", api_napcat_quicklogin)
    r.add_post("/api/napcat/launch", api_napcat_launch)
    r.add_post("/api/onebot/test", api_onebot_test)

    r.add_post("/api/tools/selftest", api_tool_selftest)
    r.add_post("/api/tools/qr_decode", api_tool_qr_decode)
    r.add_post("/api/tools/qr_make", api_tool_qr_make)
    r.add_post("/api/tools/probe", api_tool_probe)
    r.add_post("/api/tools/sniper_qr", api_tool_sniper_qr)
    r.add_post("/api/tools/sniper_url", api_tool_sniper_url)
    r.add_post("/api/tools/mock/start", api_mock_start)
    r.add_post("/api/tools/mock/stop", api_mock_stop)
    r.add_get("/api/tools/mock/submissions", api_mock_submissions)

    r.add_post("/api/wechat/hook", api_wechat_hook)
    r.add_post("/api/wechat/test_hook", api_wechat_test_hook)
    r.add_post("/api/wechat/test_notify", api_wechat_test_notify)

    r.add_get("/api/settings", api_settings_get)
    r.add_post("/api/settings", api_settings_save)

    if WEB_DIR.exists():
        r.add_static("/static/", str(WEB_DIR), show_index=False)
    return app


def open_app_window(url: str) -> None:
    """优先用 Chrome/Edge 的 --app 模式打开成独立窗口（没有就退回默认浏览器）。"""
    candidates = [
        r"C:\Program Files\Google\Chrome\Application\chrome.exe",
        r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
        os.path.expandvars(r"%LOCALAPPDATA%\Google\Chrome\Application\chrome.exe"),
        r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
        r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
    ]
    profile_dir = GUI_DIR / ".app_window_profile"
    for exe in candidates:
        if Path(exe).exists():
            try:
                subprocess.Popen([
                    exe, f"--app={url}", f"--user-data-dir={profile_dir}",
                    "--window-size=1440,940", "--no-first-run", "--no-default-browser-check",
                ])
                return
            except Exception:
                continue
    try:
        import webbrowser

        webbrowser.open(url)
    except Exception:
        pass


def main():
    ap = argparse.ArgumentParser(description="志愿突击可视化控制台")
    ap.add_argument("--host", default="")
    ap.add_argument("--port", type=int, default=0)
    ap.add_argument("--no-open", action="store_true")
    args = ap.parse_args()
    # 先实例化一次读取 settings（端口/主机可被参数覆盖）
    tmp = eng.Engine()
    host = args.host or (tmp.settings["server"].get("host") or "0.0.0.0")
    port = args.port or int(tmp.settings["server"].get("port") or 8788)
    app = create_app()

    async def _run():
        runner = web.AppRunner(app)
        await runner.setup()
        site = web.TCPSite(runner, host, port)
        await site.start()
        print(f"[志愿突击] 控制台已启动: http://127.0.0.1:{port}/  (手机访问见面板「设置」页)")
        if not args.no_open and tmp.settings["server"].get("open_browser", True):
            async def _open_later():
                await asyncio.sleep(0.9)
                open_app_window(f"http://127.0.0.1:{port}/")

            asyncio.create_task(_open_later())
        try:
            while True:
                await asyncio.sleep(3600)
        except (KeyboardInterrupt, asyncio.CancelledError):
            pass
        finally:
            await runner.cleanup()

    try:
        asyncio.run(_run())
    except KeyboardInterrupt:
        print("\n已退出控制台。")


if __name__ == "__main__":
    main()
