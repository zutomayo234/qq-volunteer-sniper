# -*- coding: utf-8 -*-
"""打包 PC 便携版（给其他 Windows 电脑直接用）：python tools/make_release.py

产物：dist/志愿突击-PC便携版-v1.1.0.zip
包含：完整程序 + 依赖清单 + 一键启动/安装脚本 + 防火墙放行脚本 + Android APK + 说明。
不包含：你的个人配置 config.yaml、面板令牌、settings.yaml、运行日志、缓存。
打包前会做一次隐私扫描，发现真实手机号/学号/QQ/令牌就中止。
"""
from __future__ import annotations

import os
import re
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
VERSION = "1.1.0"
ZIP_NAME = f"志愿突击-PC便携版-v{VERSION}.zip"
APK_NAME = f"志愿突击-v{VERSION}.apk"

INCLUDE_FILES = [
    "sniper.py",
    "config.example.yaml",
    "requirements.txt",
    "README.md",
    "LICENSE",
    "启动面板.bat",
    "安装依赖.bat",
    "放行防火墙.bat",
    APK_NAME,
]
INCLUDE_DIRS = ["sniper", "tools", "gui", "android"]

# 这些目录/文件不进包（个人数据、缓存、构建中间产物、测试临时文件）
EXCLUDE_DIR_NAMES = {"__pycache__", ".venv", "build", "tmp", ".app_window_profile", "dist", "run_logs", ".pytest_cache", "keystore"}
EXCLUDE_REL = {
    "gui/settings.yaml",
    "gui/.app_token",
    "gui/.napcat_cred",
    "config.yaml",
    "config.yaml.bak",
    "probe_report.yaml",
    "tools/make_release.py",  # 打包脚本自身含隐私扫描词表，不进发布包
}
# ===== 隐私扫描 =====
# 你自己的真实信息不会硬编码在这个开源脚本里，而是放在本地词表（不进 Git、不进发布包）：
#   1) 同目录下的 .privacy_words.txt（每行一个词，# 开头为注释；已被 .gitignore 忽略）
#   2) 或环境变量 SNIPER_PRIVACY_WORDS（逗号分隔）
# 再叠加通用规则：11 位手机号、18 位数字学号、32 位十六进制令牌。
PRIVACY_WORDS_FILE = ROOT / "tools" / ".privacy_words.txt"
# 通用规则会命中的示例值（config.example.yaml 里的脱敏样例，不算泄露）
GENERIC_ALLOW = {"13800000000"}


def load_forbidden() -> list[str]:
    words: list[str] = []
    if PRIVACY_WORDS_FILE.exists():
        for line in PRIVACY_WORDS_FILE.read_text(encoding="utf-8", errors="ignore").splitlines():
            w = line.strip()
            if w and not w.startswith("#"):
                words.append(w)
    for w in os.environ.get("SNIPER_PRIVACY_WORDS", "").split(","):
        if w.strip():
            words.append(w.strip())
    return words


FORBIDDEN_PATTERNS = [
    (re.compile(r"(?<!\d)1[3-9]\d{9}(?!\d)"), "疑似手机号"),
    (re.compile(r"(?<!\d)\d{18}(?!\d)"), "疑似 18 位学号/证件号"),
    (re.compile(r"(?<![0-9a-fA-F])[0-9a-fA-F]{32}(?![0-9a-fA-F])"), "疑似 32 位令牌"),
]
TEXT_EXT = {".py", ".md", ".txt", ".yaml", ".yml", ".json", ".bat", ".sh", ".xml", ".java", ".html", ".css", ".js", ".example", ".gitignore", ".cfg", ".ini"}

README_TXT = f"""============================================================
  志愿突击 · PC 便携版 v{VERSION}  —— 先看我
============================================================

【这是什么】
  一个可视化「抢志愿」控制台：监听 QQ 群里的报名二维码 → 自动解码 → 自动填表 → 秒级提交，
  并把结果推送到微信。手机端有 Android APK（见压缩包里的「{APK_NAME}」）。

【换一台 Windows 电脑怎么用（3 步）】
  1. 把整个文件夹解压到任意位置（路径别带特殊符号最好）。
  2. 双击「启动面板.bat」：
     - 首次会自动安装依赖（需要联网，约 1~3 分钟，耐心等它跑完）；
     - 没装 Python 的话会自动尝试用 winget 安装 Python 3.12，失败时会提示你去 python.org 安装（记得勾选 Add to PATH）。
  3. 浏览器自动弹出控制台（http://127.0.0.1:8788/）。按面板里「使用教程」页一步步做：
     填「信息与配置」→ 登录 QQ 小号 → 打开「群组监听」→ 仪表盘点「开始」。

【QQ 机器人（NapCat）】
  需要在这台电脑上另外安装 NapCatQQ + QQ（它不在压缩包里，体积大且需管理员权限）：
  1. 安装并登录 QQ（建议专门的小号），把 NapCat 装好并启动一次，开启「正向 WebSocket」。
  2. 面板「账号」页会自动探测 NapCat 的安装目录（常见位置都能认出来）；认不出来就去「设置」页手动填路径。
  3. 「账号」页点「获取二维码」→ 用手机 QQ 扫码登录小号 → 把「群组监听」里志愿群的开关打开。

【让局域网里的其他电脑 / 手机也能用这个面板】
  1. 双击「放行防火墙.bat」（会弹 UAC，点「是」），放行 8788 端口。
  2. 打开面板「设置 → 手机访问」，复制里面的地址（形如 http://电脑IP:8788/?token=xxx）。
  3. 同一局域网的其他电脑/手机浏览器打开这个地址即可（已带访问令牌保护，没令牌打不开）。
  4. 不在同一个网络？用 cpolar / SakuraFRP / frp / Cloudflare Tunnel 把 8788 端口映射到公网即可。
  5. Android 手机安装「{APK_NAME}」：首次打开会自动弹出「服务器地址」对话框，
     把电脑面板「设置 → 手机访问」里的带 token 链接粘贴进去即可（之后随时可在右上角 ⋮ → 「服务器地址…」修改）。

【常见问题】
  - 双击「启动面板.bat」一闪而过：右键以管理员身份运行，或先双击「安装依赖.bat」看报错。
  - 浏览器没弹出：手动打开 http://127.0.0.1:8788/ 。
  - 依赖装不上：换网络重试（脚本会自动切换清华/阿里云镜像）。
  - 数据都在本地：配置是 config.yaml，日志与结果在 run_logs/，不会上传任何服务器。
  - 仅用于本人真实信息、个人报名；请遵守学校与报名平台规则。
"""


def iter_dir_files(d: Path):
    for p in sorted(d.rglob("*")):
        if not p.is_file():
            continue
        rel = p.relative_to(ROOT).as_posix()
        parts = set(p.relative_to(ROOT).parts)
        if parts & EXCLUDE_DIR_NAMES:
            continue
        if p.name.startswith(".") and p.name != ".gitignore":
            continue
        if rel in EXCLUDE_REL or rel.endswith((".pyc", ".pyo", ".log", ".bak")):
            continue
        if any(seg.startswith(".") and seg != ".gitignore" for seg in p.relative_to(ROOT).parts[:-1]):
            continue
        yield p, rel


def main() -> int:
    dist = ROOT / "dist"
    dist.mkdir(exist_ok=True)
    out = dist / ZIP_NAME
    if out.exists():
        out.unlink()

    entries: list[tuple[Path, str]] = []
    for name in INCLUDE_FILES:
        p = ROOT / name
        if not p.exists():
            print(f"[跳过] 缺少 {name}")
            continue
        entries.append((p, name))
    for d in INCLUDE_DIRS:
        folder = ROOT / d
        if folder.is_dir():
            entries.extend(iter_dir_files(folder))

    # 隐私扫描（本地词表 + 通用规则）
    forbidden = load_forbidden()
    leaks = []
    for p, rel in entries:
        if p.suffix.lower() in TEXT_EXT or p.name in ("README.md", ".gitignore"):
            try:
                text = p.read_text(encoding="utf-8", errors="ignore")
            except Exception:
                continue
            for kw in forbidden:
                if kw in text:
                    leaks.append((rel, f"本地敏感词（末尾 …{kw[-4:]}）" if len(kw) > 4 else "本地敏感词"))
            for rx, label in FORBIDDEN_PATTERNS:
                for m in rx.finditer(text):
                    if m.group(0) in GENERIC_ALLOW:
                        continue
                    leaks.append((rel, f"{label} {m.group(0)[:3]}…{m.group(0)[-2:]}"))
    if leaks:
        print("[中止] 隐私扫描发现敏感内容，不能打包（请清理后重试；误报可加进 GENERIC_ALLOW）：")
        for rel, what in leaks:
            print(f"  - {rel} 含有 {what}")
        return 1

    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as z:
        z.writestr("志愿突击/使用说明-先看我.txt", README_TXT.replace("\r\n", "\n"))
        for p, rel in entries:
            z.write(p, f"志愿突击/{rel}")
    size = out.stat().st_size / 1024
    print(f"✔ 打包完成：{out}  ({size:.0f} KB，{len(entries)} 个文件)")
    for p, rel in entries[:12]:
        print("   +", rel)
    return 0


if __name__ == "__main__":
    sys.exit(main())
