#!/usr/bin/env python3
"""qq-volunteer-sniper 命令行入口。

用法示例:
  python sniper.py run                 # 监听 QQ 群，收到二维码自动抢报名（主力模式）
  python sniper.py watch ./inbox       # 监听文件夹里新出现的二维码图片（不装 QQ 机器人的替代方案）
  python sniper.py qr ./qr.png         # 用一张本地二维码图片走一遍完整流程（测试用）
  python sniper.py url https://...     # 直接对一个报名链接执行 填写+提交
  python sniper.py probe https://...   # 探测表单字段与自动匹配结果，生成 probe_report.yaml
"""
from __future__ import annotations

import argparse
import asyncio
import sys
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

import yaml

from sniper.config import load_config
from sniper.extract import payload_to_urls
from sniper.filler import FormFiller
from sniper.log import Logger, setup_console, stopwatch
from sniper.qq import OneBotClient
from sniper.qr import QrDecodeError, decode_qr_file
from sniper.runner import Runner

IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".bmp", ".webp", ".gif"}


def _load_cfg(args):
    try:
        return load_config(args.config)
    except FileNotFoundError as e:
        print(f"[错误] {e}")
        print("请先把 config.example.yaml 复制为 config.yaml，并填好个人信息。")
        raise SystemExit(2)


def _make_logger(cfg: dict) -> Logger:
    log_dir = Path(cfg["runtime"].get("log_dir") or "run_logs")
    if not log_dir.is_absolute():
        log_dir = Path(cfg["_base_dir"]) / log_dir
    return Logger(log_dir / "sniper.log")


def _mask(s: str) -> str:
    s = str(s)
    if len(s) <= 4:
        return s
    return s[:3] + "*" * max(1, len(s) - 5) + s[-2:]


def _banner(cfg: dict, log: Logger) -> None:
    p = cfg.get("profile") or {}
    groups = cfg["qq"].get("group_ids") or []
    log.stage("================ 抢志愿模式已启动 ================")
    log.info(
        f"我的信息: 姓名={p.get('name', '未填')} | 学号={p.get('student_id', '未填')} | 手机={_mask(p.get('phone', '')) or '未填'}"
    )
    log.info(
        f"监听群: {'全部群（建议在 qq.group_ids 限定志愿群）' if not groups else groups}"
        f" | 去重窗口: {cfg['qq'].get('dedupe_seconds', 600)}s"
        f" | 无头模式: {cfg['fill'].get('headless', True)}"
    )
    log.info(
        f"匹配规则 {len(cfg.get('match_rules') or [])} 条 | 选项偏好 {len(cfg.get('choice_rules') or [])} 条"
        f" | 提交按钮词: {', '.join(cfg['fill'].get('submit_texts') or [])}"
    )
    log.stage("==================================================")


# ---------------------------------------------------------------------------- run


async def cmd_run(args) -> int:
    cfg = _load_cfg(args)
    log = _make_logger(cfg)
    _banner(cfg, log)
    runner = Runner(cfg, log)
    await runner.start()
    client = OneBotClient(cfg, runner, log)
    try:
        await client.run_forever()
    finally:
        try:
            await runner.stop()
        except Exception:
            pass
    return 0


# ---------------------------------------------------------------------------- url


async def cmd_url(args) -> int:
    cfg = _load_cfg(args)
    log = _make_logger(cfg)
    runner = Runner(cfg, log)
    await runner.start()
    try:
        res = await runner.handle_url(args.url, source="命令行", t_arrival=stopwatch())
    finally:
        await runner.stop()
    return 0 if (res and res.ok) else 2


# ---------------------------------------------------------------------------- qr


async def cmd_qr(args) -> int:
    cfg = _load_cfg(args)
    log = _make_logger(cfg)
    path = Path(args.image)
    if not path.exists():
        log.error(f"图片不存在: {path}")
        return 2
    try:
        payloads = decode_qr_file(str(path))
    except QrDecodeError as e:
        log.error(f"二维码解码失败: {e}")
        return 2
    log.ok(f"二维码解码成功: {payloads[0][:160]}")
    urls: list[str] = []
    for p in payloads:
        for u in payload_to_urls(p):
            if u not in urls:
                urls.append(u)
    if not urls:
        log.error("二维码内容里没有可识别的链接（可能不是报名二维码，或小程序码需要手动复制链接）")
        return 2
    runner = Runner(cfg, log)
    await runner.start()
    last = None
    try:
        for u in urls:
            res = await runner.handle_url(u, source=f"图片:{path.name}", t_arrival=stopwatch())
            if res is not None:
                last = res
                if res.ok:
                    break
    finally:
        await runner.stop()
    return 0 if (last and last.ok) else 2


# ---------------------------------------------------------------------------- watch


async def cmd_watch(args) -> int:
    cfg = _load_cfg(args)
    log = _make_logger(cfg)
    folder = Path(args.dir)
    if not folder.is_dir():
        log.error(f"文件夹不存在: {folder.resolve()}")
        return 2
    runner = Runner(cfg, log)
    await runner.start()
    seen: dict[str, tuple[int, int]] = {}
    for p in folder.iterdir():
        try:
            if p.is_file() and p.suffix.lower() in IMAGE_EXTS:
                st = p.stat()
                seen[p.name] = (st.st_mtime_ns, st.st_size)
        except OSError:
            pass
    log.ok(f"监听文件夹: {folder.resolve()} —— 把 QQ 群里的二维码图片另存/拖进这个文件夹即可（Ctrl+C 退出）")
    try:
        while True:
            try:
                entries = [p for p in folder.iterdir() if p.suffix.lower() in IMAGE_EXTS and p.is_file()]
            except OSError:
                entries = []
            for p in sorted(entries, key=lambda x: seen.get(x.name, (0, 0))[0]):
                try:
                    st = p.stat()
                except OSError:
                    continue
                sig = (st.st_mtime_ns, st.st_size)
                if seen.get(p.name) == sig:
                    continue
                await asyncio.sleep(0.15)  # 等文件写完
                try:
                    data = p.read_bytes()
                    st2 = p.stat()
                except OSError:
                    continue
                seen[p.name] = (st2.st_mtime_ns, st2.st_size)
                if not data:
                    continue
                log.info(f"发现新图片 {p.name}（{len(data) / 1024:.0f} KB）")
                await runner.handle_image(data, source=f"文件夹/{p.name}")
            await asyncio.sleep(max(0.1, args.interval))
    finally:
        try:
            await runner.stop()
        except Exception:
            pass


# ---------------------------------------------------------------------------- probe


async def cmd_probe(args) -> int:
    cfg = _load_cfg(args)
    log = _make_logger(cfg)
    filler = FormFiller(cfg, log)
    await filler.start()
    try:
        report = await filler.probe(args.url)
    finally:
        try:
            await filler.stop()
        except Exception:
            pass
    out = Path(args.output) if args.output else (Path(cfg["_base_dir"]) / "probe_report.yaml")
    out.write_text(yaml.safe_dump(report, allow_unicode=True, sort_keys=False, width=120), encoding="utf-8")
    log.ok(f"探测完成: {report['title'][:50]!r} | 最终 URL: {report['url']}")
    log.info(
        f"共 {len(report['fields'])} 个控件，自动计划填写 {len(report['actions'])} 项，"
        f"未匹配 {len(report['unmatched'])} 项"
    )
    for a in report["actions"]:
        val = a.get("value") if "value" in a else (a.get("wants") if "wants" in a else a.get("text", ""))
        log.info(f"  {a['action']:<10} {str(a['selector'])[:50]:<50} -> {val}  ({a.get('why', '')})")
    for u in report["unmatched"]:
        log.warn(f"  未匹配: {u}")
    btn = report.get("suggested_submit")
    if btn:
        log.info(f"建议提交按钮: 「{btn['text']}」 {btn['selector']}")
    else:
        log.warn("没有找到提交按钮！请在 probe_report.yaml 的 buttons 里找，然后用 overrides 指定")
    log.ok(f"详细报告: {out.resolve()}")
    return 0


# ---------------------------------------------------------------------------- main


EPILOG = """\
典型流程:
  1. 复制 config.example.yaml 为 config.yaml 并填写个人信息
  2. python sniper.py probe <报名链接>     # 先看字段匹配情况（可选，但强烈建议）
  3. python sniper.py qr <测试二维码.png>   # 用一张二维码图片走完整流程验证
  4. python sniper.py run                  # 正式监听 QQ 群
"""


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="sniper.py",
        description="QQ 群二维码 -> 自动填写并提交学校志愿报名表单",
        epilog=EPILOG,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    sub = parser.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("run", help="监听 QQ 群，收到二维码自动抢报名（主力模式）")
    p.add_argument("-c", "--config", default="config.yaml")
    p.set_defaults(func=cmd_run)

    p = sub.add_parser("url", help="直接对一个链接执行 填写+提交")
    p.add_argument("url")
    p.add_argument("-c", "--config", default="config.yaml")
    p.set_defaults(func=cmd_url)

    p = sub.add_parser("qr", help="用本地二维码图片走一遍完整流程")
    p.add_argument("image")
    p.add_argument("-c", "--config", default="config.yaml")
    p.set_defaults(func=cmd_qr)

    p = sub.add_parser("watch", help="监听文件夹中的新二维码图片（无 QQ 机器人时使用）")
    p.add_argument("dir")
    p.add_argument("-c", "--config", default="config.yaml")
    p.add_argument("--interval", type=float, default=0.25, help="轮询间隔秒，默认 0.25")
    p.set_defaults(func=cmd_watch)

    p = sub.add_parser("probe", help="探测表单字段，生成 probe_report.yaml 便于配置")
    p.add_argument("url")
    p.add_argument("-c", "--config", default="config.yaml")
    p.add_argument("-o", "--output", default="", help="报告输出路径，默认与配置文件同目录的 probe_report.yaml")
    p.set_defaults(func=cmd_probe)
    return parser


def main(argv: list[str] | None = None) -> None:
    setup_console()
    args = build_parser().parse_args(argv)
    try:
        rc = asyncio.run(args.func(args))
    except KeyboardInterrupt:
        print("\n已停止。")
        rc = 130
    sys.exit(int(rc or 0))


if __name__ == "__main__":
    main()
