"""调度层：把"二维码/链接 -> 填写提交"串起来，负责去重、加锁、记录结果与耗时拆分。"""
from __future__ import annotations

import asyncio
import json
import time
from datetime import datetime
from pathlib import Path

from .extract import clean_url, normalize_url, payload_to_urls
from .filler import FillResult, FormFiller
from .log import Logger, fmt_s, stopwatch
from .qr import QrDecodeError, decode_qr_bytes

OUTCOME_TEXT = {
    "success": ("✔", "提交成功"),
    "already_submitted": ("☑", "已提交过（按完成处理）"),
    "closed": ("✖", "名额已满 / 已截止"),
    "validation_failed": ("✖", "表单校验未通过"),
    "submit_not_found": ("✖", "未找到提交按钮"),
    "no_fields": ("✖", "页面没有可填写的表单"),
    "timeout_unknown": ("?", "结果未知（请看截图确认）"),
    "error": ("✖", "执行出错"),
}


class Runner:
    def __init__(self, cfg: dict, logger: Logger):
        self.cfg = cfg
        self.log = logger
        self.filler = FormFiller(cfg, logger)
        self._lock = asyncio.Lock()
        self._seen: dict[str, float] = {}
        self.log_dir = self.filler.log_dir
        self.results_path = self.log_dir / "results.jsonl"

    async def start(self) -> None:
        await self.filler.start()

    async def stop(self) -> None:
        await self.filler.stop()

    # ------------------------------------------------------------------ 去重

    def _dedupe_window(self) -> float:
        try:
            return max(1.0, float(self.cfg["qq"].get("dedupe_seconds") or 600))
        except Exception:
            return 600.0

    def _is_dup(self, key: str) -> bool:
        ts = self._seen.get(key)
        if ts is None:
            return False
        if time.time() - ts > self._dedupe_window():
            self._seen.pop(key, None)
            return False
        return True

    # ------------------------------------------------------------------ 图片 -> 提交

    async def handle_image(self, data: bytes, source: str = "", t_arrival: float | None = None) -> FillResult | None:
        t_arrival = t_arrival if t_arrival is not None else stopwatch()
        try:
            payloads = decode_qr_bytes(data)
        except QrDecodeError as e:
            self.log.warn(f"[{source}] 二维码识别失败: {e}")
            return None
        t_dec = stopwatch()
        decode_ms = (t_dec - t_arrival) * 1000
        self.log.info(f"[{source}] 二维码解码成功（{fmt_s(decode_ms)}）: {payloads[0][:100]}")

        for payload in payloads:
            urls = payload_to_urls(payload)
            if not urls:
                self.log.warn(f"[{source}] 二维码内容不是链接，忽略: {payload[:80]!r}")
                continue
            for url in urls:
                res = await self.handle_url(url, source=source, t_arrival=t_arrival, extra={"decode_ms": decode_ms})
                if res is not None:
                    return res
        return None

    # ------------------------------------------------------------------ 链接 -> 提交

    async def handle_url(
        self, url: str, source: str = "", t_arrival: float | None = None, extra: dict | None = None
    ) -> FillResult | None:
        url = clean_url(url)
        key = normalize_url(url)
        if self._is_dup(key):
            self.log.info(f"重复链接，跳过（{int(self._dedupe_window())}s 内已处理过）: {url}")
            return None

        async with self._lock:
            if self._is_dup(key):
                return None
            self._seen[key] = time.time()
            t_arrival = t_arrival if t_arrival is not None else stopwatch()
            extra = dict(extra or {})
            self.log.stage(f"开始抢报名 ← {source or '手动触发'}")
            self.log.info(f"目标链接: {url}")

            res = await self.filler.fill_and_submit(url)
            latency_ms = (stopwatch() - t_arrival) * 1000

            # 失败类结果不占用去重额度：如果老师重发同一个二维码（比如修好了表单），还能再试
            if res.outcome not in ("success", "already_submitted", "closed"):
                self._seen.pop(key, None)

            self._print_result(res, latency_ms, extra)
            self._record(res, source, latency_ms, extra)
            return res

    # ------------------------------------------------------------------ 记录与展示

    def _print_result(self, res: FillResult, latency_ms: float, extra: dict) -> None:
        mark, label = OUTCOME_TEXT.get(res.outcome, ("?", res.outcome))
        parts: list[str] = []
        if extra.get("decode_ms") is not None:
            parts.append(f"下载+解码 {fmt_s(extra['decode_ms'])}")
        parts.append(f"页面 {fmt_s(res.page_ms)}")
        parts.append(f"填表 {fmt_s(res.fill_ms)}")
        parts.append(f"提交确认 {fmt_s(res.submit_ms)}")
        line = (
            f"{label} | 总耗时 {fmt_s(latency_ms)}（{' + '.join(parts)}）"
            f"| 已填 {res.filled}/{res.planned} 项"
        )
        if res.message:
            line += f" | {res.message}"
        if res.outcome == "success":
            self.log.ok(line)
        elif res.outcome in ("already_submitted", "closed", "timeout_unknown"):
            self.log.warn(line)
        else:
            self.log.error(line)
        if res.unmatched:
            self.log.warn("未被规则覆盖的必填/未知项: " + "；".join(res.unmatched[:6]))
        failures = (res.details or {}).get("fill_failures") or []
        if failures:
            self.log.warn("部分动作执行失败: " + "；".join(f"{x['selector']}({x['err']})" for x in failures[:5]))
        if res.screenshot:
            self.log.info(f"现场截图: {res.screenshot}")

    def _record(self, res: FillResult, source: str, latency_ms: float, extra: dict) -> None:
        row = {
            "time": datetime.now().isoformat(timespec="seconds"),
            "source": source,
            "latency_ms": round(latency_ms, 1),
            **{k: v for k, v in res.to_dict().items() if k != "details"},
            "submit_button": ((res.details or {}).get("submit_button") or {}).get("text"),
            "final_url": (res.details or {}).get("final_url", ""),
            "decode_ms": round(extra["decode_ms"], 1) if extra.get("decode_ms") is not None else None,
        }
        try:
            self.results_path.parent.mkdir(parents=True, exist_ok=True)
            with open(self.results_path, "a", encoding="utf-8") as f:
                f.write(json.dumps(row, ensure_ascii=False) + "\n")
        except Exception as e:
            self.log.warn(f"结果落盘失败: {e}")
