"""配置加载：默认值 + config.yaml 深度合并，并预编译匹配规则。"""
from __future__ import annotations

import copy
import re
from pathlib import Path
from typing import Any

import yaml

DEFAULTS: dict[str, Any] = {
    "qq": {
        "ws_url": "ws://127.0.0.1:3001",
        "access_token": "",
        "group_ids": [],
        "ignore_self": True,
        "text_keywords": [],
        "handle_text_url": False,
        "url_allow_regex": [],
        "dedupe_seconds": 600,
    },
    "profile": {},
    "match_rules": [],
    "choice_rules": [],
    "overrides": {"fields": []},
    "fill": {
        "headless": True,
        "browser_channel": "",
        "slow_mo_ms": 0,
        "wait_until": "domcontentloaded",
        "nav_timeout_ms": 8000,
        "form_wait_ms": 2500,
        "submit_wait_ms": 5000,
        "submit_texts": [
            "提交报名", "立即报名", "立即提交", "确认提交", "提交", "报名", "确定", "确认",
        ],
        "submit_negative_texts": [
            "重置", "清空", "取消", "返回", "上一步", "保存草稿", "暂存", "关闭", "删除", "退出", "登录",
        ],
        "success_texts": [
            "提交成功", "报名成功", "提交完成", "申请成功", "感谢您的参与", "感谢参与",
            "感谢填写", "已收到您的", "已提交", "填写完成", "问卷已提交", "报名已完成",
        ],
        "closed_texts": [
            "名额已满", "人数已满", "已满员", "报名已结束", "报名结束", "已截止", "已抢完",
            "名额不足", "库存不足", "活动已结束", "问卷已停止", "已停止收集", "来晚了",
        ],
        "error_texts": [
            "请填写", "请选择", "不能为空", "必填", "格式不正确", "请输入正确", "请输入有效",
            "已提交过", "请勿重复提交", "重复提交",
        ],
        "unknown_as_success": False,
        "check_required_single_checkbox": True,
        "overwrite_existing": False,
        "choice_default": "first",
        "block_resources": ["image", "media", "font"],
        "ignore_https_errors": False,
        "viewport": {"width": 1280, "height": 900},
        "user_agent": "",
        "extra_headers": {},
        "locale": "zh-CN",
        "timezone": "Asia/Shanghai",
        "screenshot_on_unknown": True,
        "save_har": False,
    },
    "runtime": {
        "log_dir": "run_logs",
        "print_snapshot": False,
    },
}


def deep_merge(base: dict, extra: dict) -> dict:
    out = copy.deepcopy(base)
    for k, v in (extra or {}).items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = deep_merge(out[k], v)
        else:
            out[k] = copy.deepcopy(v)
    return out


def load_config(path: str | Path) -> dict:
    p = Path(path)
    if not p.exists():
        raise FileNotFoundError(f"找不到配置文件: {p}")
    with open(p, "r", encoding="utf-8") as f:
        user_cfg = yaml.safe_load(f) or {}
    cfg = deep_merge(DEFAULTS, user_cfg)
    cfg["_config_path"] = str(p.resolve())
    cfg["_base_dir"] = str(p.resolve().parent)
    _compile(cfg)
    return cfg


def _compile(cfg: dict) -> None:
    """预编译正则，避免热路径上重复编译。"""
    for rule in cfg.get("match_rules") or []:
        if "pattern" not in rule:
            continue
        rule["_rx"] = re.compile(rule["pattern"], re.IGNORECASE)
    for rule in cfg.get("choice_rules") or []:
        if "pattern" not in rule:
            continue
        rule["_rx"] = re.compile(rule["pattern"], re.IGNORECASE)
    allow = []
    for pat in cfg["qq"].get("url_allow_regex") or []:
        try:
            allow.append(re.compile(pat, re.IGNORECASE))
        except re.error:
            pass
    cfg["qq"]["_allow_rx"] = allow


def render_template(text: Any, profile: dict) -> str:
    """把 "{{name}}" 替换为 profile["name"]。"""
    if text is None:
        return ""
    s = str(text)

    def repl(m: re.Match) -> str:
        key = m.group(1).strip()
        return str(profile.get(key, ""))

    return re.sub(r"\{\{\s*([\w.-]+)\s*\}\}", repl, s)
