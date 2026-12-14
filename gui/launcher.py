# -*- coding: utf-8 -*-
"""一键启动器（傻瓜化引导）。

双击「启动面板.bat」时实际执行本文件：
1) 检查 Python 版本（需要 3.10+）
2) 检查依赖是否齐全；缺了就自动创建项目内的 .venv 虚拟环境并 pip 安装
3) 启动 gui/server.py（其余参数原样透传，如 --port 8788 --no-open）

    python gui/launcher.py --install-only     # 只安装依赖不启动
"""
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

GUI_DIR = Path(__file__).resolve().parent
ROOT = GUI_DIR.parent
VENV = ROOT / ".venv"
VENV_PY = VENV / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
REQ = ROOT / "requirements.txt"
IMPORT_CHECK = "import aiohttp, yaml, qrcode, playwright, PIL, zxingcpp"

MIRRORS = [
    None,  # 默认官方源
    "https://pypi.tuna.tsinghua.edu.cn/simple",
    "https://mirrors.aliyun.com/pypi/simple",
]


def say(msg: str = "") -> None:
    print(msg, flush=True)


def deps_ok(py: str) -> bool:
    try:
        r = subprocess.run([py, "-c", IMPORT_CHECK], capture_output=True, timeout=60)
        return r.returncode == 0
    except Exception:
        return False


def ensure_venv() -> str | None:
    """确保 .venv 存在，返回其中的 python；失败返回 None。"""
    if VENV_PY.exists():
        return str(VENV_PY)
    say("首次使用：正在创建独立运行环境 .venv（不会污染系统 Python）…")
    try:
        subprocess.check_call([sys.executable, "-m", "venv", str(VENV)])
    except Exception as e:
        say(f"创建虚拟环境失败：{e}")
        return None
    return str(VENV_PY) if VENV_PY.exists() else None


def pip_install(py: str) -> bool:
    for mirror in MIRRORS:
        cmd = [py, "-m", "pip", "install", "--disable-pip-version-check", "-r", str(REQ)]
        if mirror:
            cmd += ["-i", mirror, "--trusted-host", mirror.split("/")[2]]
        say(f"正在安装依赖{'（' + mirror.split('/')[2] + ' 镜像）' if mirror else '（PyPI 官方源）'}…")
        try:
            r = subprocess.run(cmd)
            if r.returncode == 0 and deps_ok(py):
                return True
        except Exception as e:
            say(f"  安装出错：{e}")
    return False


def main() -> int:
    args = sys.argv[1:]
    install_only = "--install-only" in args
    forward = [a for a in args if a != "--install-only"]

    if sys.version_info < (3, 10):
        say(f"当前 Python 是 {sys.version.split()[0]}，需要 3.10 或更高版本。请升级 Python 后重试。")
        return 1

    if deps_ok(sys.executable):
        py = sys.executable
    else:
        # 优先复用已有 .venv
        py = str(VENV_PY) if VENV_PY.exists() else None
        if not py or not deps_ok(py):
            vpy = ensure_venv()
            if vpy:
                py = vpy
            else:
                py = sys.executable  # 没有 venv 能力就装到当前 Python
            if not deps_ok(py):
                if not pip_install(py):
                    say("\n[失败] 依赖安装失败。请检查网络后重试，或手动执行：")
                    say(f"  {py} -m pip install -r requirements.txt")
                    return 1
                if not deps_ok(py):
                    say("[失败] 依赖安装完成但仍无法导入，请检查上面的报错信息。")
                    return 1

    if install_only:
        say("\n✔ 依赖已就绪！现在可以双击「启动面板.bat」打开控制台。")
        return 0

    env = dict(os.environ)
    env.setdefault("PYTHONUTF8", "1")
    env.setdefault("PYTHONIOENCODING", "utf-8")
    cmd = [py, "-u", str(GUI_DIR / "server.py"), *forward]
    try:
        return subprocess.call(cmd, cwd=str(ROOT), env=env)
    except KeyboardInterrupt:
        return 0


if __name__ == "__main__":
    sys.exit(main())
