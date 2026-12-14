# -*- coding: utf-8 -*-
"""可视化面板后端核心：配置读写/校验、引擎子进程管理、工具任务、结果监听、微信通知。"""
from __future__ import annotations

import asyncio
import json
import os
import re
import secrets
import shutil
import socket
import subprocess
import sys
import time
from collections import deque
from datetime import datetime
from pathlib import Path

import yaml

import napcat

GUI_DIR = Path(__file__).resolve().parent
ROOT = GUI_DIR.parent
CONFIG_PATH = ROOT / "config.yaml"
EXAMPLE_PATH = ROOT / "config.example.yaml"
SETTINGS_PATH = GUI_DIR / "settings.yaml"
TOKEN_PATH = GUI_DIR / ".app_token"
RESULTS_PATH = ROOT / "run_logs" / "results.jsonl"
TMP_DIR = GUI_DIR / "tmp"

ANSI_RE = re.compile(r"\x1b\[[0-9;]*[A-Za-z]")

DEFAULT_SETTINGS = {
    "server": {"host": "0.0.0.0", "port": 8788, "open_browser": True},
    # NapCat 路径留空 = 启动时自动探测本机安装位置（换电脑也能直接用）
    "napcat": {"dir": "", "launcher": "", "account_uin": ""},
    "wechat": {"webhook_secret": "", "notify_enabled": False, "notify_webhook_url": ""},
    "mock_form": {"port": 8765},
}

CONFIG_HEADER = (
    "# ============================================================\n"
    "# 志愿突击 · 配置文件（可视化面板与 config.yaml 双向实时同步）\n"
    "# 每次在面板保存后，运行中的引擎会自动热重载。\n"
    "# 高级字段（match_rules / overrides）请用面板的「高级 YAML」编辑。\n"
    "# ============================================================\n"
)


def now_ts() -> str:
    return datetime.now().strftime("%H:%M:%S")


class Engine:
    def __init__(self):
        TMP_DIR.mkdir(parents=True, exist_ok=True)
        self.settings: dict = self._load_settings()
        napcat.NAPCAT_DIR = Path(self.settings["napcat"]["dir"])
        self.token: str = self._load_token()
        self.logs: deque[dict] = deque(maxlen=1200)
        self.ws_clients: set = set()
        self.loop: asyncio.AbstractEventLoop | None = None

        # 抢名额引擎（sniper.py run）
        self.proc: asyncio.subprocess.Process | None = None
        self.proc_task: asyncio.Task | None = None
        self.engine_started_at: float | None = None
        self.engine_start_count = 0

        # 一次性工具任务（probe / qr / url / selftest ...）
        self.job_lock = asyncio.Lock()
        self.job_label: str | None = None
        self.job_proc: asyncio.subprocess.Process | None = None
        self.job_output: str = ""

        # 本地 mock 表单服务
        self.mock_proc: asyncio.subprocess.Process | None = None
        self.mock_port = int(self.settings["mock_form"].get("port") or 8765)

        self.results_offset: int = 0
        self.watcher_task: asyncio.Task | None = None
        self.groups_cache: dict = {"data": [], "ts": 0.0}
        self._jobs: set[asyncio.Task] = set()

    # ------------------------------------------------------------------ 设置/令牌

    def _load_settings(self) -> dict:
        data = json.loads(json.dumps(DEFAULT_SETTINGS))  # deep copy
        if SETTINGS_PATH.exists():
            try:
                user = yaml.safe_load(SETTINGS_PATH.read_text(encoding="utf-8")) or {}
                for sec, val in user.items():
                    if isinstance(val, dict) and isinstance(data.get(sec), dict):
                        data[sec].update(val)
                    else:
                        data[sec] = val
            except Exception:
                pass
        changed = False
        # NapCat 路径：空或失效时自动探测本机安装位置（从别的电脑拷过来也能用）
        nap = data.setdefault("napcat", {})
        cur_dir = str(nap.get("dir") or "").strip()
        if not cur_dir or not Path(cur_dir).exists():
            detected = str(napcat.detect_napcat_dir())
            if detected != cur_dir:
                nap["dir"] = detected
                changed = True
        cur_launcher = str(nap.get("launcher") or "").strip()
        if not cur_launcher or not Path(cur_launcher).exists():
            detected_l = napcat.detect_launcher(Path(nap["dir"]))
            if detected_l != cur_launcher:
                nap["launcher"] = detected_l
                changed = True
        if not data["wechat"].get("webhook_secret"):
            data["wechat"]["webhook_secret"] = secrets.token_hex(8)
            changed = True
        if changed:
            self._write_settings(data)
        return data

    def _write_settings(self, data: dict) -> None:
        SETTINGS_PATH.write_text(
            "# 面板自身的设置（端口、NapCat 路径、微信推送等），可在面板「设置」页修改\n"
            + yaml.safe_dump(data, allow_unicode=True, sort_keys=False, width=200),
            encoding="utf-8",
        )

    def save_settings(self, patch: dict) -> dict:
        for sec, val in (patch or {}).items():
            if isinstance(val, dict) and isinstance(self.settings.get(sec), dict):
                self.settings[sec].update(val)
            else:
                self.settings[sec] = val
        self._write_settings(self.settings)
        napcat.NAPCAT_DIR = Path(self.settings["napcat"]["dir"])
        self.mock_port = int(self.settings["mock_form"].get("port") or 8765)
        return self.settings

    def _load_token(self) -> str:
        if TOKEN_PATH.exists():
            t = TOKEN_PATH.read_text(encoding="utf-8").strip()
            if t:
                return t
        t = secrets.token_urlsafe(12)
        TOKEN_PATH.write_text(t, encoding="utf-8")
        return t

    # ------------------------------------------------------------------ 日志广播

    def _log(self, msg: str, level: str = "info", tag: str = "面板") -> None:
        item = {"type": "log", "t": now_ts(), "level": level, "tag": tag, "msg": msg}
        self.logs.append(item)
        self.broadcast(item)

    def broadcast(self, obj: dict) -> None:
        if not self.ws_clients:
            return
        data = json.dumps(obj, ensure_ascii=False)
        try:
            asyncio.get_running_loop().create_task(self._send_all(data))
        except RuntimeError:
            pass

    async def _send_all(self, data: str) -> None:
        for ws in list(self.ws_clients):
            try:
                await ws.send_str(data)
            except Exception:
                self.ws_clients.discard(ws)

    def recent_logs(self, n: int = 200) -> list[dict]:
        return list(self.logs)[-n:]

    # ------------------------------------------------------------------ 配置读写/校验

    def load_config_raw(self) -> str:
        if not CONFIG_PATH.exists():
            if EXAMPLE_PATH.exists():
                shutil.copyfile(EXAMPLE_PATH, CONFIG_PATH)
            else:
                CONFIG_PATH.write_text(CONFIG_HEADER + "qq: {}\nprofile: {}\n", encoding="utf-8")
        return CONFIG_PATH.read_text(encoding="utf-8")

    def parse_config(self) -> tuple[dict, list[str]]:
        errors: list[str] = []
        try:
            data = yaml.safe_load(self.load_config_raw()) or {}
        except Exception as e:
            return {}, [f"YAML 语法错误: {e}"]
        if not isinstance(data, dict):
            return {}, ["配置文件顶层必须是键值映射"]
        return data, errors

    def validate_config(self, data: dict) -> list[str]:
        warns: list[str] = []
        for section in ("match_rules", "choice_rules"):
            for i, rule in enumerate(data.get(section) or []):
                pat = (rule or {}).get("pattern")
                if pat:
                    try:
                        re.compile(pat, re.IGNORECASE)
                    except re.error as e:
                        warns.append(f"{section}[{i}].pattern 正则错误: {e}")
                if section == "match_rules" and not (rule or {}).get("field") and "value" not in (rule or {}):
                    warns.append(f"match_rules[{i}] 缺少 field 或 value")
        for pat in ((data.get("qq") or {}).get("url_allow_regex") or []):
            try:
                re.compile(pat, re.IGNORECASE)
            except re.error as e:
                warns.append(f"qq.url_allow_regex 正则错误 {pat!r}: {e}")
        prof = data.get("profile") or {}
        for key, label in (("name", "姓名"), ("student_id", "学号"), ("phone", "手机号")):
            if not str(prof.get(key) or "").strip():
                warns.append(f"profile.{key}（{label}）为空，表单里对应字段会填不上")
        qq = data.get("qq") or {}
        if not qq.get("ws_url"):
            warns.append("qq.ws_url 为空，连不上 QQ 机器人")
        if not qq.get("group_ids"):
            warns.append("qq.group_ids 为空：会监听所有群消息，建议在「群组监听」里只勾选志愿群")
        if not qq.get("access_token"):
            warns.append("qq.access_token 为空（若 NapCat 配了 token 会连不上）")
        if not (data.get("match_rules") or []):
            warns.append("match_rules 为空，表单字段不会被自动匹配")
        return warns

    def save_config_raw(self, raw: str) -> dict:
        try:
            data = yaml.safe_load(raw) or {}
        except Exception as e:
            return {"ok": False, "error": f"YAML 语法错误: {e}"}
        if not isinstance(data, dict):
            return {"ok": False, "error": "配置文件顶层必须是键值映射"}
        # 先写盘再用 sniper 自己的 load_config 校验一遍
        if CONFIG_PATH.exists():
            try:
                shutil.copyfile(CONFIG_PATH, CONFIG_PATH.with_suffix(".yaml.bak"))
            except Exception:
                pass
        CONFIG_PATH.write_text(raw, encoding="utf-8")
        try:
            sys.path.insert(0, str(ROOT))
            from sniper.config import load_config as _lc

            _lc(CONFIG_PATH)
        except Exception as e:
            return {"ok": False, "error": f"配置校验失败: {e}"}
        warns = self.validate_config(data)
        self._log("配置已保存" + ("，正在热重载运行中的引擎…" if self.is_running() else ""), "ok")
        self._schedule_task(self._reload_if_running())
        return {"ok": True, "warnings": warns, "data": data}

    def save_config_structured(self, patch: dict) -> dict:
        data, errs = self.parse_config()
        if errs:
            return {"ok": False, "error": errs[0]}
        for key in ("qq", "profile", "fill", "runtime", "choice_rules"):
            if key in (patch or {}):
                val = patch[key]
                if key == "qq" and isinstance(val, dict):
                    cur = data.get("qq") or {}
                    cur.update(val)
                    data["qq"] = cur
                elif key == "fill" and isinstance(val, dict):
                    cur = data.get("fill") or {}
                    cur.update(val)
                    data["fill"] = cur
                elif key == "runtime" and isinstance(val, dict):
                    cur = data.get("runtime") or {}
                    cur.update(val)
                    data["runtime"] = cur
                else:
                    data[key] = val
        text = CONFIG_HEADER + yaml.safe_dump(data, allow_unicode=True, sort_keys=False, width=200)
        res = self.save_config_raw(text)
        return res

    # ------------------------------------------------------------------ 引擎（sniper.py run）

    def is_running(self) -> bool:
        return self.proc is not None and self.proc.returncode is None

    def engine_info(self) -> dict:
        return {
            "running": self.is_running(),
            "pid": self.proc.pid if self.is_running() else None,
            "started_at": self.engine_started_at,
            "uptime_s": round(time.time() - self.engine_started_at, 1) if (self.is_running() and self.engine_started_at) else 0,
        }

    async def start_engine(self) -> dict:
        if self.is_running():
            return {"ok": True, "message": "引擎已经在运行中"}
        data, errs = self.parse_config()
        if errs:
            return {"ok": False, "error": errs[0]}
        # 自检：关键依赖
        env = dict(os.environ)
        env["PYTHONIOENCODING"] = "utf-8"
        env["PYTHONUTF8"] = "1"
        proc = await asyncio.create_subprocess_exec(
            sys.executable, "-u", "sniper.py", "run", "-c", "config.yaml",
            cwd=str(ROOT), stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT, env=env,
        )
        self.proc = proc
        self.engine_started_at = time.time()
        self.engine_start_count += 1
        gen = self.engine_start_count
        self.proc_task = asyncio.create_task(self._pump(proc, gen))
        self._log(f"抢名额引擎已启动（PID {proc.pid}）", "ok", "引擎")
        self.broadcast({"type": "engine", **self.engine_info()})
        return {"ok": True, "pid": proc.pid}

    async def _pump(self, proc: asyncio.subprocess.Process, gen: int) -> None:
        try:
            async for raw in proc.stdout:
                line = ANSI_RE.sub("", raw.decode("utf-8", "replace")).rstrip()
                if not line:
                    continue
                self._log(line, "raw", "引擎")
        except Exception as e:
            self._log(f"读取引擎输出失败: {e}", "error", "引擎")
        finally:
            rc = await proc.wait()
            if self.proc is proc:
                self.proc = None
                self.engine_started_at = None
            if gen == self.engine_start_count:
                if rc == 0:
                    self._log("抢名额引擎已停止", "warn", "引擎")
                else:
                    self._log(f"抢名额引擎已退出（退出码 {rc}）", "error", "引擎")
                self.broadcast({"type": "engine", **self.engine_info()})

    async def stop_engine(self) -> dict:
        proc = self.proc
        if not proc or proc.returncode is not None:
            return {"ok": True, "message": "引擎没有在运行"}
        self._log("正在停止抢名额引擎…", "info", "引擎")
        try:
            proc.terminate()
        except ProcessLookupError:
            pass
        try:
            await asyncio.wait_for(proc.wait(), timeout=5)
        except asyncio.TimeoutError:
            try:
                proc.kill()
            except ProcessLookupError:
                pass
        self.proc = None
        self.engine_started_at = None
        self.engine_start_count += 1  # 让旧 pump 不再发退出日志
        self.broadcast({"type": "engine", **self.engine_info()})
        self._log("抢名额引擎已停止", "warn", "引擎")
        return {"ok": True}

    async def restart_engine(self) -> dict:
        await self.stop_engine()
        await asyncio.sleep(0.4)
        return await self.start_engine()

    async def _reload_if_running(self) -> None:
        if self.is_running():
            r = await self.restart_engine()
            if r.get("ok"):
                self._log("配置已热重载生效", "ok", "引擎")

    # ------------------------------------------------------------------ 一次性工具任务

    def _schedule_task(self, coro):
        t = asyncio.create_task(coro)
        self._jobs.add(t)
        t.add_done_callback(lambda x: self._jobs.discard(x))
        return t

    async def run_job(self, label: str, cmd: list[str], timeout: float = 240.0) -> dict:
        if self.job_label:
            return {"ok": False, "error": f"已有任务在执行中：{self.job_label}，请稍候"}
        await self.job_lock.acquire()
        self.job_label = label
        self.broadcast({"type": "job", "state": "start", "label": label})
        self._log(f"开始执行：{label}", "stage", "工具")
        env = dict(os.environ)
        env["PYTHONIOENCODING"] = "utf-8"
        env["PYTHONUTF8"] = "1"
        lines: list[str] = []
        rc = -1
        try:
            proc = await asyncio.create_subprocess_exec(
                *cmd, cwd=str(ROOT), stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT, env=env,
            )
            self.job_proc = proc

            async def pump():
                async for raw in proc.stdout:
                    clean = ANSI_RE.sub("", raw.decode("utf-8", "replace")).rstrip()
                    if clean:
                        lines.append(clean)
                        self._log(clean, "raw", "工具")

            try:
                await asyncio.wait_for(asyncio.gather(pump(), proc.wait()), timeout=timeout)
                rc = proc.returncode or 0
            except asyncio.TimeoutError:
                try:
                    proc.kill()
                except Exception:
                    pass
                rc = 124
                lines.append(f"⏱ 超时（{timeout:.0f}s），已终止")
        except Exception as e:
            lines.append(f"执行失败: {e}")
        finally:
            self.job_proc = None
            self.job_label = None
            self.job_lock.release()
        output = "\n".join(lines)
        self.job_output = output
        self._log(f"任务结束：{label}（退出码 {rc}）", "ok" if rc in (0, 2) else "warn", "工具")
        self.broadcast({"type": "job", "state": "end", "label": label, "rc": rc})
        return {"ok": rc == 0, "rc": rc, "output": output, "tail": output[-6000:]}

    # ------------------------------------------------------------------ 结果监听 + 微信通知

    def recent_results(self, n: int = 40) -> list[dict]:
        rows: list[dict] = []
        if RESULTS_PATH.exists():
            try:
                with open(RESULTS_PATH, "r", encoding="utf-8") as f:
                    for line in f:
                        line = line.strip()
                        if not line:
                            continue
                        try:
                            rows.append(json.loads(line))
                        except Exception:
                            pass
            except Exception:
                pass
        return rows[-n:]

    def result_stats(self) -> dict:
        rows = self.recent_results(500)
        ok = [r for r in rows if r.get("ok")]
        lat = [float(r.get("latency_ms") or 0) for r in ok]
        return {
            "total": len(rows),
            "success": len(ok),
            "last_latency_ms": lat[-1] if lat else None,
            "avg_latency_ms": round(sum(lat) / len(lat), 1) if lat else None,
        }

    async def start_watcher(self) -> None:
        try:
            self.results_offset = RESULTS_PATH.stat().st_size if RESULTS_PATH.exists() else 0
        except Exception:
            self.results_offset = 0
        self.watcher_task = asyncio.create_task(self._watch_results())

    async def _watch_results(self) -> None:
        while True:
            await asyncio.sleep(0.5)
            try:
                if not RESULTS_PATH.exists():
                    continue
                size = RESULTS_PATH.stat().st_size
                if size < self.results_offset:  # 文件被截断
                    self.results_offset = 0
                if size == self.results_offset:
                    continue
                with open(RESULTS_PATH, "r", encoding="utf-8") as f:
                    f.seek(self.results_offset)
                    chunk = f.read()
                    self.results_offset = f.tell()
                for line in chunk.splitlines():
                    line = line.strip()
                    if not line:
                        continue
                    try:
                        row = json.loads(line)
                    except Exception:
                        continue
                    self.broadcast({"type": "result", "row": row})
                    if row.get("ok"):
                        self._log(f"新结果 ✔ {row.get('source', '')} 耗时 {row.get('latency_ms', '?')}ms", "ok", "结果")
                    else:
                        self._log(f"新结果 ✖ {row.get('source', '')} 状态 {row.get('outcome', '')}", "warn", "结果")
                    if row.get("ok"):
                        asyncio.create_task(self.send_wechat_notify(
                            f"✅ 志愿报名提交成功\n来源：{row.get('source', '')}\n耗时：{row.get('latency_ms', '?')} ms\n方式：{row.get('message', '')}",
                            reason="提交成功",
                        ))
                    else:
                        asyncio.create_task(self.send_wechat_notify(
                            f"⚠️ 志愿报名未成功\n来源：{row.get('source', '')}\n状态：{row.get('outcome', '')}\n说明：{row.get('message', '')}",
                            reason="提交异常",
                        ))
            except Exception:
                pass

    async def send_wechat_notify(self, text: str, reason: str = "") -> bool:
        wx = self.settings.get("wechat") or {}
        if not wx.get("notify_enabled") or not wx.get("notify_webhook_url"):
            return False
        url = str(wx["notify_webhook_url"]).strip()
        try:
            import aiohttp

            async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=6)) as s:
                async with s.post(url, json={"msgtype": "text", "text": {"content": text}}) as r:
                    ok = r.status == 200
            self._log(f"微信通知已推送（{reason}）" if ok else f"微信通知推送返回 HTTP {r.status}", "info" if ok else "warn", "微信")
            return ok
        except Exception as e:
            self._log(f"微信通知推送失败: {e}", "warn", "微信")
            return False

    # ------------------------------------------------------------------ 本地 mock 表单

    def mock_running(self) -> bool:
        if self.mock_proc is not None and self.mock_proc.returncode is None:
            return True
        return napcat.tcp_open("127.0.0.1", self.mock_port, 0.3)

    async def mock_start(self) -> dict:
        if napcat.tcp_open("127.0.0.1", self.mock_port, 0.4):
            return {"ok": True, "message": f"模拟表单已在 http://127.0.0.1:{self.mock_port}/form 运行"}
        env = dict(os.environ)
        env["PYTHONIOENCODING"] = "utf-8"
        env["PYTHONUTF8"] = "1"
        self.mock_proc = await asyncio.create_subprocess_exec(
            sys.executable, "-u", "tools/mock_form_server.py", str(self.mock_port),
            cwd=str(ROOT), stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.DEVNULL, env=env,
        )
        for _ in range(20):
            await asyncio.sleep(0.15)
            if napcat.tcp_open("127.0.0.1", self.mock_port, 0.3):
                self._log(f"本地模拟表单已启动: http://127.0.0.1:{self.mock_port}/form", "ok", "工具")
                return {"ok": True, "url": f"http://127.0.0.1:{self.mock_port}/form"}
        return {"ok": False, "error": "模拟表单启动失败"}

    async def mock_stop(self) -> dict:
        proc = self.mock_proc
        if proc and proc.returncode is None:
            try:
                proc.terminate()
            except Exception:
                pass
            self.mock_proc = None
        # 兜底：杀掉占用端口的 python
        try:
            out = subprocess.run(
                ["netstat", "-ano", "-p", "tcp"], capture_output=True, text=True, timeout=5
            ).stdout
            for line in out.splitlines():
                if f"127.0.0.1:{self.mock_port}" in line and "LISTENING" in line:
                    pid = int(line.split()[-1])
                    subprocess.run(["taskkill", "/PID", str(pid), "/F"], capture_output=True, timeout=5)
        except Exception:
            pass
        self._log("本地模拟表单已停止", "info", "工具")
        return {"ok": True}

    async def mock_submissions(self) -> dict:
        try:
            import aiohttp

            async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=2)) as s:
                async with s.get(f"http://127.0.0.1:{self.mock_port}/api/submissions") as r:
                    return await r.json(content_type=None)
        except Exception:
            return {"submissions": []}


# --------------------------------------------------------------------------- 网络信息


def _ip_rank(ip: str) -> int:
    if ip.startswith("192.168."):
        return 0
    if ip.startswith("10."):
        return 1
    if ip.startswith("172."):
        return 2
    return 3


def lan_ips() -> list[str]:
    ips: list[str] = []
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.settimeout(0.2)
        s.connect(("10.255.255.255", 1))
        ip = s.getsockname()[0]
        s.close()
        if ip and not ip.startswith("127.") and not ip.startswith("169.254."):
            ips.append(ip)
    except Exception:
        pass
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            ip = info[4][0]
            if not ip or ip.startswith("127.") or ip.startswith("169.254.") or ip in ips:
                continue
            # 过滤常见的虚拟机/容器虚拟网卡网段
            if ip.startswith(("192.168.56.", "192.168.72.", "192.168.181.")):
                continue
            ips.append(ip)
    except Exception:
        pass
    return sorted(ips, key=_ip_rank)
