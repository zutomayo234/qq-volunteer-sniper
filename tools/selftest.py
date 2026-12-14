#!/usr/bin/env python3
"""端到端自测：本地模拟报名表 + 生成二维码图片 + 真正走 CLI 全流程。

覆盖场景：
  A. 正常报名：二维码图片 -> 解码 -> 打开表单 -> 自动填写 -> 提交 -> 判定成功 -> 校验服务端收到的数据
  B. probe 探测：字段匹配、提交按钮选择是否符合预期
  C. 名额已满：正确识别为 closed
  D. 信息缺失触发校验错误：正确识别为 validation_failed
  E. 进程内去重：同一链接第二次直接跳过

用法: python tools/selftest.py
"""
from __future__ import annotations

import asyncio
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tools"))

import qrcode  # type: ignore
import yaml

from mock_form_server import start_server
from sniper.config import load_config
from sniper.extract import payload_to_urls
from sniper.qr import decode_qr_bytes
from sniper.runner import Runner

FAILS: list[str] = []
PASSES = 0


def check(name: str, cond: bool, detail: str = "") -> None:
    global PASSES
    if cond:
        PASSES += 1
    else:
        FAILS.append(name)
    print(f"  [{'PASS' if cond else 'FAIL'}] {name}" + (f"  -> {detail}" if detail else ""))


def base_cfg() -> dict:
    with open(ROOT / "config.example.yaml", encoding="utf-8") as f:
        cfg = yaml.safe_load(f)
    cfg["fill"]["headless"] = True
    cfg["fill"]["browser_channel"] = os.environ.get("SNIPER_BROWSER", "") or "auto"
    cfg["runtime"]["log_dir"] = "run_logs"
    return cfg


def write_cfg(folder: Path, name: str, cfg: dict) -> Path:
    p = folder / name
    p.write_text(yaml.safe_dump(cfg, allow_unicode=True, sort_keys=False), encoding="utf-8")
    return p


def run_cli(args: list[str], cwd: Path) -> tuple[int, str, float]:
    env = dict(os.environ, PYTHONIOENCODING="utf-8")
    t0 = time.perf_counter()
    proc = subprocess.run(
        [sys.executable, str(ROOT / "sniper.py"), *args], cwd=str(cwd), capture_output=True, env=env
    )
    wall = time.perf_counter() - t0
    out = (proc.stdout + proc.stderr).decode("utf-8", errors="replace")
    return proc.returncode, out, wall


def read_results(cfg_path: Path) -> list[dict]:
    p = cfg_path.parent / "run_logs" / "results.jsonl"
    if not p.exists():
        return []
    return [json.loads(line) for line in p.read_text(encoding="utf-8").splitlines() if line.strip()]


def submissions(port: int) -> list[dict]:
    import urllib.request

    with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/submissions", timeout=3) as r:
        return json.loads(r.read().decode("utf-8"))["submissions"]


def show_output(out: str, title: str) -> None:
    print(f"  ---- {title} ----")
    for line in out.strip().splitlines():
        print("  | " + line)
    print("  ----------------")


def main() -> int:
    httpd, _state = start_server(0)
    port = httpd.server_address[1]
    url = f"http://127.0.0.1:{port}/form"
    tmp = Path(tempfile.mkdtemp(prefix="sniper-selftest-"))
    print(f"模拟表单: {url}")
    print(f"临时目录: {tmp}\n")

    # ------------------------------------------------------------------ 单元：链接提取
    print("== 单元测试：二维码内容 -> 链接 ==")
    cases = [
        ("志愿报名：https://www.wjx.cn/vm/abc.aspx，快来", ["https://www.wjx.cn/vm/abc.aspx"]),
        ("www.wjx.cn/vm/abc.aspx", ["https://www.wjx.cn/vm/abc.aspx"]),
        ('{"url":"https://docs.qq.com/form/page/abc"}', ["https://docs.qq.com/form/page/abc"]),
        ("https://www.wjx.cn/vm/a.aspx?x=1&amp;y=2", ["https://www.wjx.cn/vm/a.aspx?x=1&y=2"]),
        ("只是一段文字没有链接", []),
    ]
    for raw, expect in cases:
        got = payload_to_urls(raw)
        check(f"payload_to_urls({raw[:28]!r})", got == expect, str(got))

    # ------------------------------------------------------------------ A. 正常报名
    print("\n== A. 正常报名（二维码图片 -> 提交成功） ==")
    cfg_a = base_cfg()
    cfg_a_path = write_cfg(tmp, "config_a.yaml", cfg_a)
    qr_path = tmp / "qr.png"
    qrcode.make(url).save(qr_path)
    texts = decode_qr_bytes(qr_path.read_bytes())
    check("二维码图片解码", texts and texts[0] == url, str(texts))
    check("二维码内容转链接", payload_to_urls(texts[0]) == [url] if texts else False)

    rc, out, wall = run_cli(["qr", str(qr_path), "-c", str(cfg_a_path)], tmp)
    show_output(out, f"python sniper.py qr qr.png  (进程总耗时 {wall:.2f}s)")
    rows = read_results(cfg_a_path)
    row = rows[-1] if rows else {}
    check("退出码为 0", rc == 0, f"rc={rc}")
    check("结果判定为 success", row.get("outcome") == "success", f"outcome={row.get('outcome')} msg={row.get('message')}")
    check("记录到了提交按钮", bool(row.get("submit_button")), str(row.get("submit_button")))
    if row:
        print(
            f"  [INFO] 收到链接后的耗时拆分: 总 {row['latency_ms']:.0f}ms = "
            f"解码 {row.get('decode_ms') or 0:.0f}ms + 页面 {row['page_ms']:.0f}ms + "
            f"填表 {row['fill_ms']:.0f}ms + 提交确认 {row['submit_ms']:.0f}ms；"
            f"填写 {row['filled']}/{row['planned']} 项；CLI 进程墙钟 {wall:.2f}s"
        )
    subs = submissions(port)
    sub = subs[-1] if subs else {}
    check("服务端收到 1 条提交", len(subs) == 1, f"{len(subs)} 条")
    check("姓名", sub.get("name") == "张三", str(sub.get("name")))
    check("学号", sub.get("student_id") == "20230001", str(sub.get("student_id")))
    check("手机号", sub.get("phone") == "13800000000", str(sub.get("phone")))
    check("班级", sub.get("class") == "软工2301", str(sub.get("class")))
    check("性别单选", sub.get("gender") == "男", str(sub.get("gender")))
    check("意向时段下拉（偏好上午）", sub.get("slot") == "am", str(sub.get("slot")))
    check("可参与日期多选（偏好周一/周二）", sub.get("days") == ["Mon", "Tue"], str(sub.get("days")))
    check("自定义样式单选（display:none 的 input + label）", sub.get("adjust") == "yes", str(sub.get("adjust")))
    check("同意协议复选框", sub.get("agree") is True, str(sub.get("agree")))

    # ------------------------------------------------------------------ B. probe
    print("\n== B. probe 探测报告 ==")
    report_path = tmp / "probe.yaml"
    rc, out, _ = run_cli(["probe", url, "-c", str(cfg_a_path), "-o", str(report_path)], tmp)
    show_output(out, "python sniper.py probe <url>")
    check("probe 退出码为 0", rc == 0, f"rc={rc}")
    report = yaml.safe_load(report_path.read_text(encoding="utf-8"))
    check("识别到 12 个控件（4 文本+1 下拉+2 性别+3 日期+2 调剂…）", len(report["fields"]) >= 12, f"{len(report['fields'])} 个")
    btn = report.get("suggested_submit") or {}
    check("建议提交按钮为 #btn-submit（没有误点 重置）", btn.get("selector") == "#btn-submit", str(btn))
    acts = report["actions"]
    fills = {a["selector"]: a.get("value") for a in acts if a["action"] == "fill"}
    check("姓名规则 #q1 -> 张三", fills.get("#q1") == "张三", str(fills.get("#q1")))
    check("学号规则 #q2 -> 20230001", fills.get("#q2") == "20230001", str(fills.get("#q2")))
    check("手机规则 #q3 -> 13800000000", fills.get("#q3") == "13800000000", str(fills.get("#q3")))
    check("班级规则 #q4 -> 软工2301", fills.get("#q4") == "软工2301", str(fills.get("#q4")))
    sel_act = next((a for a in acts if a["action"] == "select"), {})
    check("下拉 #q5 偏好 上午", sel_act.get("selector") == "#q5" and (sel_act.get("wants") or [""])[0] == "上午", str(sel_act.get("wants")))
    checks = {a["selector"]: a for a in acts if a["action"] == "check"}
    check(
        "单选 性别=男",
        'input[type="radio"][name="gender"][value="男"]' in checks,
        str([k for k in checks if "gender" in k]),
    )
    check(
        "多选 周一/周二",
        'input[type="checkbox"][name="days"][value="Mon"]' in checks
        and 'input[type="checkbox"][name="days"][value="Tue"]' in checks
        and 'input[type="checkbox"][name="days"][value="Wed"]' not in checks,
        str([k for k in checks if "days" in k]),
    )
    adj = next((a for a in acts if a["action"] == "check" and a["selector"] == "#q6a"), None)
    check(
        "隐藏 input 的自定义单选可点击（label 作为 clickSelector）",
        bool(adj and adj.get("clickSelector")),
        str(adj and adj.get("clickSelector")),
    )
    check("同意协议复选框 #q7", "#q7" in checks, str([k for k in checks if "q7" in k]))
    check("没有未匹配的必填项", report.get("unmatched") == [], str(report.get("unmatched")))

    # ------------------------------------------------------------------ C. 名额已满
    print("\n== C. 名额已满场景 ==")
    cfg_c = base_cfg()
    cfg_c_path = write_cfg(tmp, "config_c.yaml", cfg_c)
    rc, out, wall = run_cli(["url", url + "?closed=1", "-c", str(cfg_c_path)], tmp)
    show_output(out, f"python sniper.py url <closed>  (进程总耗时 {wall:.2f}s)")
    rows = read_results(cfg_c_path)
    row = rows[-1] if rows else {}
    check("退出码为 2（未成功）", rc == 2, f"rc={rc}")
    check("结果判定为 closed", row.get("outcome") == "closed", f"outcome={row.get('outcome')} msg={row.get('message')}")

    # ------------------------------------------------------------------ D. 校验失败
    print("\n== D. 信息缺失 -> 校验失败场景 ==")
    cfg_d = base_cfg()
    cfg_d["profile"]["phone"] = ""
    cfg_d_path = write_cfg(tmp, "config_d.yaml", cfg_d)
    before = len(submissions(port))
    rc, out, wall = run_cli(["url", url, "-c", str(cfg_d_path)], tmp)
    show_output(out, f"python sniper.py url <表单>  (手机号留空，进程总耗时 {wall:.2f}s)")
    rows = read_results(cfg_d_path)
    row = rows[-1] if rows else {}
    check("退出码为 2（未成功）", rc == 2, f"rc={rc}")
    check("结果判定为 validation_failed", row.get("outcome") == "validation_failed", f"outcome={row.get('outcome')} msg={row.get('message')}")
    check("校验失败时不产生脏提交", len(submissions(port)) == before, f"{len(submissions(port))} vs {before}")

    # ------------------------------------------------------------------ E. 进程内去重
    print("\n== E. 进程内去重 ==")
    cfg_e = load_config(cfg_a_path)

    async def _dedupe() -> tuple:
        runner = Runner(cfg_e, _SilentLogger())
        await runner.start()
        try:
            r1 = await runner.handle_url(url, source="去重测试-1")
            r2 = await runner.handle_url(url, source="去重测试-2")
        finally:
            await runner.stop()
        return r1, r2

    from sniper.log import Logger

    r1, r2 = asyncio.run(_dedupe())
    check("第一次正常提交成功", bool(r1 and r1.ok), f"{r1.outcome if r1 else None}")
    check("第二次相同链接被去重跳过（返回 None）", r2 is None, f"{type(r2).__name__}")

    # ------------------------------------------------------------------ 汇总
    httpd.shutdown()
    print("\n" + "=" * 60)
    print(f"自测完成: {PASSES} 项通过, {len(FAILS)} 项失败")
    if FAILS:
        print("失败项: " + "; ".join(FAILS))
    print(f"临时目录保留于: {tmp}（可删除）")
    shutil.rmtree(tmp, ignore_errors=True)
    return 1 if FAILS else 0


class _SilentLogger:
    """去重测试里不打印噪音日志。"""

    def _noop(self, *a, **k):
        return None

    info = ok = warn = error = stage = _noop


if __name__ == "__main__":
    sys.exit(main())
