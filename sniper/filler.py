"""Playwright 自动填表引擎：打开链接 -> 识别字段 -> 一次 evaluate 填完 -> 提交 -> 判定结果。

设计要点（影响速度）：
  * 浏览器 / context 在 run 模式启动时预热，收到链接时只需 new_page + goto
  * 拦截图片/字体/媒体请求，页面更轻
  * 字段快照、填写各只用一次 page.evaluate，避免成百上千次 CDP 往返
  * 提交后用 80ms 轮询 + 基线文本对比，快速确认"提交成功"，同时避免被页面静态文案骗到
"""
from __future__ import annotations

import asyncio
import re
import time
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

from .config import render_template
from .log import Logger, fmt_s

try:
    from playwright.async_api import Browser, BrowserContext, Error as PlaywrightError, Page, TimeoutError as PlaywrightTimeoutError, async_playwright
except Exception as e:  # pragma: no cover
    raise SystemExit("缺少 playwright，请先执行: pip install -r requirements.txt && python -m playwright install chromium") from e


# --------------------------------------------------------------------------------------
# 页面内执行的 JS
# --------------------------------------------------------------------------------------

JS_SNAPSHOT = r"""
() => {
  const out = { url: location.href, title: document.title, fields: [], buttons: [] };
  const cssEsc = (s) => (window.CSS && CSS.escape) ? CSS.escape(s) : String(s).replace(/[^a-zA-Z0-9_-]/g, (c) => '\\' + c);
  const visible = (el) => {
    if (!el || !el.getClientRects) return false;
    const rects = el.getClientRects();
    if (!rects.length) return false;
    const cs = getComputedStyle(el);
    if (cs.display === 'none' || cs.visibility === 'hidden' || parseFloat(cs.opacity) === 0) return false;
    const r = el.getBoundingClientRect();
    return (r.width > 0 && r.height > 0);
  };
  const uniq = (el) => {
    if (el.id) {
      const s = '#' + cssEsc(el.id);
      try { if (document.querySelectorAll(s).length === 1) return s; } catch (e) {}
    }
    const tag = el.tagName.toLowerCase();
    const nm = el.getAttribute('name');
    const esc = (v) => String(v).replace(/\\/g, '\\\\').replace(/"/g, '\\"');
    if (nm && (el.type === 'radio' || el.type === 'checkbox')) {
      const s = 'input[type="' + el.type + '"][name="' + esc(nm) + '"][value="' + esc(el.value || '') + '"]';
      try { if (document.querySelectorAll(s).length === 1) return s; } catch (e) {}
    }
    if (nm) {
      const s = tag + '[name="' + esc(nm) + '"]';
      try { if (document.querySelectorAll(s).length === 1) return s; } catch (e) {}
    }
    const path = [];
    let cur = el;
    while (cur && cur.nodeType === 1 && cur !== document.documentElement) {
      if (cur !== el && cur.id) { path.unshift('#' + cssEsc(cur.id)); break; }
      let idx = 1, sib = cur;
      while ((sib = sib.previousElementSibling)) { if (sib.tagName === cur.tagName) idx++; }
      path.unshift(cur.tagName.toLowerCase() + ':nth-of-type(' + idx + ')');
      cur = cur.parentElement;
    }
    return path.join(' > ');
  };
  const txt = (el) => ((el && (el.innerText || el.textContent)) || '').replace(/\s+/g, ' ').trim();
  const labelOf = (el) => {
    const parts = [];
    const push = (t) => { t = (t || '').replace(/\s+/g, ' ').trim(); if (t && !parts.includes(t)) parts.push(t); };
    if (el.labels && el.labels.length) { for (const l of el.labels) push(txt(l)); }
    const cl = el.closest('label');
    if (cl) push(txt(cl));
    if (el.getAttribute('aria-label')) push(el.getAttribute('aria-label'));
    if (el.getAttribute('title')) push(el.getAttribute('title'));
    return parts.join(' ').slice(0, 120);
  };
  const nearOf = (el) => {
    const parts = [];
    let cur = el;
    for (let d = 0; d < 4 && cur && cur !== document.body; d++) {
      let sib = cur.previousElementSibling;
      let hops = 0;
      while (sib && hops < 3) {
        const hasCtl = sib.querySelector && sib.querySelector('input, select, textarea');
        if (!hasCtl) {
          const t = txt(sib);
          if (t && t.length <= 80) parts.push(t);
        }
        sib = sib.previousElementSibling;
        hops++;
        if (parts.length >= 2) break;
      }
      const parent = cur.parentElement;
      if (parent && parts.length < 2) {
        let own = '';
        for (const n of parent.childNodes) {
          if (n === cur) break;
          if (n.nodeType === 3) own += n.textContent;
          else if (n.nodeType === 1 && !n.matches('input, select, textarea, button') && !n.querySelector('input, select, textarea, button')) own += txt(n);
        }
        own = own.replace(/\s+/g, ' ').trim();
        if (own && own.length <= 80) parts.push(own);
      }
      if (parts.length) break;
      cur = cur.parentElement;
    }
    return parts.join(' ').replace(/\s+/g, ' ').trim().slice(0, 160);
  };
  const groupTextOf = (el) => {
    if (el.type !== 'radio' && el.type !== 'checkbox') return '';
    const nm = el.getAttribute('name');
    let cur = el.parentElement;
    for (let d = 0; d < 7 && cur && cur !== document.body; d++) {
      let same;
      if (nm) same = cur.querySelectorAll('input[type="' + el.type + '"][name="' + cssEsc(nm) + '"]');
      else same = cur.querySelectorAll('input[type="' + el.type + '"]');
      if (same.length >= 2) return txt(cur).slice(0, 300);
      cur = cur.parentElement;
    }
    return '';
  };
  const clickSelOf = (el) => {
    if (visible(el)) return uniq(el);
    const cl = el.closest('label');
    if (cl && visible(cl)) return uniq(cl);
    if (el.id) {
      try {
        const l = document.querySelector('label[for="' + cssEsc(el.id) + '"]');
        if (l && visible(l)) return uniq(l);
      } catch (e) {}
    }
    const wrap = el.closest('.radio, .checkbox, .custom-control, .custom-radio, .custom-checkbox, .el-radio, .el-checkbox, .ant-radio-wrapper, .ant-checkbox-wrapper, .weui-check__label, label');
    if (wrap && visible(wrap)) return uniq(wrap);
    return null;
  };

  const sel = 'input:not([type=hidden]):not([type=submit]):not([type=button]):not([type=reset]):not([type=image]):not([type=file]), textarea, select';
  let idx = 0;
  for (const el of document.querySelectorAll(sel)) {
    if (el.disabled || el.readOnly) continue;
    if (el.closest('[data-sniper-ignore]')) continue;
    const type = (el.tagName === 'SELECT') ? 'select' : (el.tagName === 'TEXTAREA' ? 'textarea' : (el.getAttribute('type') || 'text').toLowerCase());
    const vis = visible(el);
    let clickSel = null;
    if (type === 'radio' || type === 'checkbox') {
      clickSel = clickSelOf(el);
      if (!vis && !clickSel) continue;
    } else if (!vis) { continue; }
    const item = {
      i: idx++, tag: el.tagName.toLowerCase(), type,
      name: el.getAttribute('name') || '', id: el.id || '',
      value: (type === 'radio' || type === 'checkbox' || type === 'select') ? '' : (el.value || ''),
      placeholder: el.getAttribute('placeholder') || '',
      autocomplete: el.getAttribute('autocomplete') || '',
      required: !!el.required || el.getAttribute('aria-required') === 'true',
      maxlength: el.getAttribute('maxlength') ? parseInt(el.getAttribute('maxlength'), 10) : 0,
      selector: uniq(el), clickSelector: clickSel, visible: vis,
      label: labelOf(el), nearby: nearOf(el), groupText: groupTextOf(el),
      checked: !!el.checked,
    };
    if (type === 'radio' || type === 'checkbox') {
      item.optionText = (labelOf(el) || txt(el.closest('label') || el) || '').slice(0, 80);
    }
    if (type === 'select') {
      item.options = Array.from(el.options).map((o) => ({ value: o.value, text: (o.text || '').replace(/\s+/g, ' ').trim(), disabled: !!o.disabled })).slice(0, 200);
      item.value = el.value || '';
    }
    out.fields.push(item);
  }

  const btnSel = 'button, input[type=submit], input[type=button], a[role=button], [role=button], a.btn, a[onclick], div[onclick], span[onclick], a';
  const seen = new Set();
  for (const el of document.querySelectorAll(btnSel)) {
    if (!visible(el) || el.disabled) continue;
    if (el.closest('[data-sniper-ignore]')) continue;
    const t = (el.innerText || el.value || el.getAttribute('aria-label') || '').replace(/\s+/g, ' ').trim();
    if (!t || t.length > 30) continue;
    const s = uniq(el);
    if (seen.has(s)) continue;
    seen.add(s);
    out.buttons.push({ selector: s, text: t, tag: el.tagName.toLowerCase(), type: (el.getAttribute('type') || '').toLowerCase() });
    if (out.buttons.length >= 80) break;
  }
  return out;
}
"""

JS_FILL = r"""
(actions) => {
  const res = [];
  const fire = (el, type) => { try { el.dispatchEvent(new Event(type, { bubbles: true, cancelable: true })); } catch (e) {} };
  for (const a of actions) {
    const r = { action: a.action, selector: a.selector, ok: false };
    try {
      if (a.action === 'fill') {
        const el = document.querySelector(a.selector);
        if (!el) { r.err = 'not found'; res.push(r); continue; }
        try { el.scrollIntoView({ block: 'center' }); } catch (e) {}
        try { el.focus(); } catch (e) {}
        const proto = (el.tagName === 'TEXTAREA') ? HTMLTextAreaElement.prototype : HTMLInputElement.prototype;
        const desc = Object.getOwnPropertyDescriptor(proto, 'value');
        if (desc && desc.set) desc.set.call(el, a.value); else el.value = a.value;
        fire(el, 'input'); fire(el, 'change'); fire(el, 'blur');
        r.ok = true; r.value = String(el.value).slice(0, 40);
      } else if (a.action === 'check') {
        const el = document.querySelector(a.selector);
        if (!el) { r.err = 'not found'; res.push(r); continue; }
        if (!el.checked) {
          const target = (a.clickSelector && document.querySelector(a.clickSelector)) || el;
          try { target.scrollIntoView({ block: 'center' }); } catch (e) {}
          target.click();
        }
        r.ok = true; r.checked = !!el.checked;
      } else if (a.action === 'select') {
        const el = document.querySelector(a.selector);
        if (!el) { r.err = 'not found'; res.push(r); continue; }
        const opts = Array.from(el.options || []);
        const norm = (s) => String(s || '').replace(/\s+/g, '').toLowerCase();
        let opt = null;
        for (const w of (a.wants || [])) {
          if (w === null || w === undefined || w === '') continue;
          const ws = norm(w);
          if (!ws) continue;
          opt = opts.find((o) => norm(o.value) === ws)
             || opts.find((o) => norm(o.text) === ws)
             || opts.find((o) => norm(o.text).includes(ws));
          if (opt) break;
        }
        if (!opt && a.fallbackFirst !== false) {
          opt = opts.find((o) => !o.disabled && o.value !== '' && !/请选择|^--|^—/.test((o.text || '').trim()));
        }
        if (!opt) { r.err = 'no option'; res.push(r); continue; }
        el.value = opt.value;
        fire(el, 'input'); fire(el, 'change');
        r.ok = true; r.value = (opt.text || '').trim();
      } else if (a.action === 'click') {
        const el = document.querySelector(a.selector);
        if (!el) { r.err = 'not found'; res.push(r); continue; }
        try { el.scrollIntoView({ block: 'center' }); } catch (e) {}
        el.click();
        r.ok = true;
      } else if (a.action === 'click_text') {
        const all = Array.from(document.querySelectorAll(a.selector || 'body *'));
        const want = String(a.text || '').replace(/\s+/g, '').toLowerCase();
        let target = null;
        for (const el of all) {
          const rects = el.getClientRects();
          if (!rects.length) continue;
          const cs = getComputedStyle(el);
          if (cs.display === 'none' || cs.visibility === 'hidden' || parseFloat(cs.opacity) === 0) continue;
          const t = (el.innerText || el.textContent || '').replace(/\s+/g, '').toLowerCase();
          if (!t) continue;
          if (!want || (a.exact ? t === want : t.includes(want))) {
            target = el;
            break;
          }
        }
        if (!target) { r.err = 'text not found'; res.push(r); continue; }
        let clickEl = target;
        if (a.inner_selector) {
          const inner = target.querySelector(a.inner_selector);
          if (inner) clickEl = inner;
        } else {
          const inner = target.querySelector('a.jqradio, input[type=radio], input[type=checkbox]');
          if (inner) clickEl = inner;
        }
        try { clickEl.scrollIntoView({ block: 'center' }); } catch (e) {}
        clickEl.click();
        r.ok = true; r.value = (target.innerText || '').replace(/\s+/g, ' ').trim().slice(0, 40);
      } else {
        r.err = 'unknown action';
      }
    } catch (e) { r.err = String(e); }
    res.push(r);
  }
  return res;
}
"""

JS_POLL = r"""
() => {
  const body = (document.body && document.body.innerText) || '';
  const vis = (el) => {
    const rects = el.getClientRects();
    if (!rects.length) return false;
    const cs = getComputedStyle(el);
    return cs.display !== 'none' && cs.visibility !== 'hidden' && parseFloat(cs.opacity) !== 0;
  };
  const errs = [];
  const nodes = document.querySelectorAll('.error, .error-msg, .errmsg, .invalid, .invalid-feedback, [class*="error"], [class*="errmsg"], [class*="err-tip"], [role="alert"], .el-form-item__error, .ant-form-item-explain-error, .layui-layer-content, .el-message, .ant-message-notice-content, .weui-msg__title, .toast, .tips, .tip');
  for (const el of nodes) {
    if (!vis(el)) continue;
    const t = (el.innerText || '').replace(/\s+/g, ' ').trim();
    if (t && t.length <= 120 && !errs.includes(t)) errs.push(t);
    if (errs.length >= 10) break;
  }
  return { url: location.href, text: body.slice(0, 30000), errs: errs };
}
"""

JS_FORM_SUBMIT = r"""
() => {
  const forms = Array.from(document.forms || []).filter((f) => f.querySelector('input:not([type=hidden]), textarea, select'));
  if (forms.length === 1) {
    const f = forms[0];
    if (f.requestSubmit) { f.requestSubmit(); return true; }
    f.submit(); return true;
  }
  return false;
}
"""

JS_CLICK_SELECTOR = r"""
(s) => {
  const el = document.querySelector(s);
  if (!el) return false;
  el.click();
  return true;
}
"""


# --------------------------------------------------------------------------------------
# 匹配规则（纯函数，便于单独测试）
# --------------------------------------------------------------------------------------

AGREE_RE = re.compile(
    r"同意|承诺|我已阅读|已阅读|知悉|知晓|遵守|声明|保证|确认.{0,8}(真实|无误|以上)|以上.{0,8}(真实|无误)|接受",
    re.IGNORECASE,
)
PLACEHOLDER_OPT_RE = re.compile(r"请选择|^--|^——|^\s*$")


@dataclass
class FillResult:
    url: str
    outcome: str  # success | already_submitted | closed | validation_failed | submit_not_found | no_fields | timeout_unknown | error
    message: str = ""
    elapsed_ms: float = 0.0
    page_ms: float = 0.0
    fill_ms: float = 0.0
    submit_ms: float = 0.0
    filled: int = 0
    planned: int = 0
    unmatched: list[str] = field(default_factory=list)
    details: dict[str, Any] = field(default_factory=dict)
    screenshot: str | None = None

    @property
    def ok(self) -> bool:
        return self.outcome in ("success", "already_submitted")

    def to_dict(self) -> dict:
        return {
            "url": self.url, "outcome": self.outcome, "ok": self.ok, "message": self.message,
            "elapsed_ms": round(self.elapsed_ms, 1), "page_ms": round(self.page_ms, 1),
            "fill_ms": round(self.fill_ms, 1), "submit_ms": round(self.submit_ms, 1),
            "filled": self.filled, "planned": self.planned, "unmatched": self.unmatched,
            "details": self.details, "screenshot": self.screenshot,
        }


def _norm(s: Any) -> str:
    return re.sub(r"\s+", "", str(s or "")).lower()


def _match_rules(primary: str | list[str], secondary: str, rules: list[dict]) -> dict | None:
    """先在所有规则的"主要特征"（name/id/placeholder/type 等，逐个+拼接）上找，
    再退到"次要特征"（标签/邻近文本），降低误匹配。"""
    parts = [primary] if isinstance(primary, str) else [p for p in primary if p]
    joined = " ".join(parts).lower()
    for r in rules:
        rx = r["_rx"]
        if any(rx.search(p.lower()) for p in parts):
            return r
        if len(parts) > 1 and rx.search(joined):
            return r
    if secondary:
        for r in rules:
            if r["_rx"].search(secondary):
                return r
    return None


def _rule_value(rule: dict, profile: dict) -> str:
    if rule.get("value") is not None:
        return render_template(rule["value"], profile)
    key = rule.get("field") or ""
    v = profile.get(key)
    return "" if v is None else str(v)


def _match_choice(text: str, rules: list[dict], profile: dict) -> dict | None:
    """返回 {'prefers': [...], 'multi': bool, 'pattern': str} 或 None。"""
    if not text:
        return None
    for r in rules:
        if r["_rx"].search(text):
            prefers: list[str] = []
            v = _rule_value(r, profile) if (r.get("value") is not None or r.get("field")) else ""
            if v:
                prefers.append(v)
            for p in r.get("prefer") or []:
                p = str(p)
                if p not in prefers:
                    prefers.append(p)
            return {"prefers": prefers, "multi": bool(r.get("multi")), "pattern": r["pattern"]}
    return None


def _describe_field(f: dict) -> str:
    label = f.get("label") or f.get("nearby") or f.get("placeholder") or "无标签"
    key = f.get("name") or f.get("id") or "?"
    return f"{f.get('type', '?')}[{key}]「{label[:28]}」"


def _same_field(f: dict, selector: str) -> bool:
    if f.get("selector") == selector:
        return True
    if selector.startswith("#") and f.get("id") == selector[1:]:
        return True
    nm = f.get("name")
    if nm and selector in (f'[name="{nm}"]', f'input[name="{nm}"]', f'input[type="radio"][name="{nm}"]', f'input[type="checkbox"][name="{nm}"]'):
        return True
    return False


def resolve_actions(snap: dict, profile: dict, cfg: dict, url: str) -> dict:
    """根据页面快照 + 配置，生成填写计划。不接触浏览器，纯计算。"""
    fill = cfg["fill"]
    match_rules = cfg.get("match_rules") or []
    choice_rules = cfg.get("choice_rules") or []
    default_first = str(fill.get("choice_default", "first")).lower() == "first"
    overwrite = bool(fill.get("overwrite_existing"))
    fields: list[dict] = snap.get("fields") or []

    actions: list[dict] = []
    unmatched: list[str] = []
    notes: list[str] = []
    handled: set[str] = set()

    # ---------- 1. 显式覆盖（优先级最高，支持按 URL 正则生效） ----------
    for ov in (cfg.get("overrides") or {}).get("fields") or []:
        rx_s = ov.get("url_regex")
        if rx_s and not re.search(rx_s, url, re.IGNORECASE):
            continue
        selector = ov.get("selector")
        if not selector:
            continue
        act = str(ov.get("action") or "fill").lower()
        if act == "fill":
            val = render_template(ov.get("value", ""), profile)
            actions.append({"action": "fill", "selector": selector, "value": val, "why": "override"})
        elif act == "select":
            wants: list[str] = []
            if ov.get("value") not in (None, ""):
                wants.append(render_template(ov["value"], profile))
            wants += [str(x) for x in (ov.get("prefer") or [])]
            actions.append({
                "action": "select", "selector": selector, "wants": wants,
                "fallbackFirst": bool(ov.get("fallback_first", default_first)), "why": "override",
            })
        elif act == "check":
            actions.append({
                "action": "check", "selector": selector,
                "clickSelector": ov.get("click_selector"), "why": "override",
            })
        elif act == "click":
            actions.append({"action": "click", "selector": selector, "why": "override"})
        elif act == "click_text":
            actions.append({
                "action": "click_text", "selector": ov.get("selector", ""), "text": ov.get("text", ""),
                "exact": bool(ov.get("exact")), "inner_selector": ov.get("inner_selector"), "why": "override",
            })
        for f in fields:
            if _same_field(f, selector):
                handled.add(f["selector"])

    # ---------- 2. 文本类输入框 ----------
    for f in fields:
        if f["selector"] in handled:
            continue
        if f["type"] in ("select", "radio", "checkbox"):
            continue
        primary_parts = [
            f.get("name", ""), f.get("id", ""), f.get("placeholder", ""),
            f.get("autocomplete", ""), f.get("type", ""),
        ]
        secondary = " ".join([f.get("label", ""), f.get("nearby", "")]).lower()
        rule = _match_rules(primary_parts, secondary, match_rules)
        if not rule:
            if f.get("required"):
                unmatched.append(_describe_field(f) + "（未匹配到任何规则）")
            continue
        val = _rule_value(rule, profile)
        if val == "":
            if f.get("required"):
                unmatched.append(_describe_field(f) + f"（命中规则 {rule.get('field') or rule['pattern']} 但 profile 未配置）")
            continue
        if f.get("value") and not overwrite:
            notes.append(f"跳过已有内容的字段: {_describe_field(f)}")
            continue
        ml = int(f.get("maxlength") or 0)
        if ml > 0 and len(val) > ml:
            val = val[:ml]
        actions.append({"action": "fill", "selector": f["selector"], "value": val, "why": f"rule:{rule['pattern']}"})

    # ---------- 3. 下拉框 ----------
    for f in fields:
        if f["selector"] in handled or f["type"] != "select":
            continue
        combined = " ".join([f.get("name", ""), f.get("id", ""), f.get("label", ""), f.get("nearby", "")]).lower()
        wants: list[str] = []
        cr = _match_choice(combined, choice_rules, profile)
        if cr:
            wants += cr["prefers"]
        mr = _match_rules("", combined, match_rules)
        if mr:
            v = _rule_value(mr, profile)
            if v:
                wants.append(v)
        actions.append({
            "action": "select", "selector": f["selector"], "wants": wants,
            "fallbackFirst": default_first, "why": f"select:{wants[0] if wants else 'first'}",
        })

    # ---------- 4. 单选 / 复选 ----------
    groups: dict[tuple[str, str], list[dict]] = {}
    for f in fields:
        if f["type"] not in ("radio", "checkbox"):
            continue
        key = f.get("name") or f.get("id") or f["selector"]
        groups.setdefault((f["type"], key), []).append(f)

    for (typ, key), items in groups.items():
        items = [it for it in items if it["selector"] not in handled]
        if not items:
            continue
        first = items[0]
        opts = [(it, (it.get("optionText") or it.get("label") or "").strip()) for it in items]
        group_label = first.get("groupText") or ""
        gtext_raw = " ".join([key if isinstance(key, str) else "", group_label])
        gtext = gtext_raw.lower()

        # 单个复选框：多为"同意协议/承诺"
        if typ == "checkbox" and len(items) == 1:
            it, ot = opts[0]
            combo = (gtext + " " + ot).lower()
            cr = _match_choice(combo, choice_rules, profile)
            mr = _match_rules("", combo, match_rules)
            agree = bool(AGREE_RE.search(gtext_raw + " " + ot))
            want = agree
            if cr or mr:
                cand: list[str] = list(cr["prefers"]) if cr else []
                if mr:
                    v = _rule_value(mr, profile)
                    if v:
                        cand.append(v)
                if any(c and _norm(c) in _norm(ot) for c in cand):
                    want = True
            elif it.get("required") and fill.get("check_required_single_checkbox", True):
                want = True
            if want and not it.get("checked"):
                actions.append({
                    "action": "check", "selector": it["selector"],
                    "clickSelector": it.get("clickSelector"), "why": "checkbox:agree",
                })
            continue

        # 单选组 / 多选组
        cr = _match_choice(gtext, choice_rules, profile)
        mr = _match_rules("", gtext, match_rules)
        wants = list(cr["prefers"]) if cr else []
        if mr:
            v = _rule_value(mr, profile)
            if v:
                wants.append(v)
        wants = [w for w in wants if str(w).strip()]

        chosen: list[dict] = []
        if wants:
            if typ == "checkbox" and cr and cr["multi"]:
                for it, ot in opts:
                    if any(_norm(w) in _norm(ot) for w in wants):
                        chosen.append(it)
            else:
                for w in wants:
                    wl = _norm(w)
                    hit = next((it for it, ot in opts if _norm(ot) == wl), None)
                    if hit is None:
                        hit = next((it for it, ot in opts if wl and wl in _norm(ot)), None)
                    if hit is not None:
                        chosen = [hit]
                        break
        if not chosen and default_first:
            for it, ot in opts:
                if ot and not PLACEHOLDER_OPT_RE.search(ot):
                    chosen = [it]
                    if wants:
                        notes.append(f"选项组[{key}] 未找到偏好 {wants}，回退选第一项「{ot}」")
                    break
        if chosen:
            for it in chosen:
                if not it.get("checked"):
                    actions.append({
                        "action": "check", "selector": it["selector"],
                        "clickSelector": it.get("clickSelector"),
                        "why": f"{typ}:{(it.get('optionText') or '')[:16]}",
                    })
        elif any(it.get("required") for it in items):
            unmatched.append(f"{typ}组[{key}]「{group_label[:30]}」无可用选项")

    return {"actions": actions, "unmatched": unmatched, "notes": notes}


# 按钮文字末尾常见的装饰符号
_SUBMIT_TRIM_RE = re.compile(r"^[\s\u3000»›>→▶·•\-]+|[\s\u3000»›>→▶·•\-!！。.]+$")


def pick_submit_button(buttons: list[dict], fill_cfg: dict) -> dict | None:
    """从按钮候选里挑最像"提交"的那一个。"""
    texts = [t.strip() for t in fill_cfg.get("submit_texts", []) if str(t).strip()]
    negs = [t.strip() for t in fill_cfg.get("submit_negative_texts", []) if str(t).strip()]
    best: dict | None = None
    best_score = -1e9
    for i, b in enumerate(buttons or []):
        text = re.sub(r"\s+", "", str(b.get("text", "")))
        text = _SUBMIT_TRIM_RE.sub("", text)
        if not text or len(text) > 16:
            continue
        if any(n in text for n in negs):
            continue
        tag, typ = b.get("tag", ""), b.get("type", "")
        if tag == "button" or (tag == "input" and typ == "submit"):
            base = 300
        elif tag == "input" or b.get("role") == "button":
            base = 200
        else:
            base = 0
        match: float | None = None
        for k, t in enumerate(texts):
            if text == t:
                match = 100 - k
                break
            if t in text and len(text) <= len(t) + 4:
                match = 50 - k
                break
        if match is None:
            continue
        if base == 0 and match < 100:
            # 普通 <a>/<div> 只接受完全匹配，避免点到导航链接
            continue
        score = base + match
        if base == 0:
            score -= 100  # 同等文字下，按钮永远优先于链接
        score += i * 0.001  # 同分偏向 DOM 靠后的（提交通常在表单底部）
        if score >= best_score:
            best_score = score
            best = b
    return best


def _count(text: str, needle: str) -> int:
    if not needle:
        return 0
    return text.count(needle)


# --------------------------------------------------------------------------------------
# 浏览器引擎
# --------------------------------------------------------------------------------------


class FormFiller:
    def __init__(self, cfg: dict, logger: Logger):
        self.cfg = cfg
        self.log = logger
        self.fill_cfg = cfg["fill"]
        self.profile = cfg.get("profile") or {}
        self._pw = None
        self._browser: Browser | None = None
        self._context: BrowserContext | None = None
        self._warm_page: Page | None = None
        self._started = False
        base = Path(cfg.get("_base_dir") or ".")
        log_dir = Path(cfg["runtime"].get("log_dir") or "run_logs")
        self.log_dir = log_dir if log_dir.is_absolute() else base / log_dir
        self.shot_dir = self.log_dir / "shots"

    # ---------------------------- 生命周期 ----------------------------

    async def start(self) -> None:
        if self._started:
            return
        f = self.fill_cfg
        self._pw = await async_playwright().start()
        args = [
            "--disable-blink-features=AutomationControlled",
            "--disable-background-timer-throttling",
            "--disable-renderer-backgrounding",
            "--disable-backgrounding-occluded-windows",
        ]
        channel = (f.get("browser_channel") or "").strip()
        attempts: list[dict] = []
        if channel and channel.lower() != "auto":
            attempts.append({"channel": channel})
        else:
            attempts.append({})  # Playwright 自带 Chromium
            attempts.append({"channel": "chrome"})
            attempts.append({"channel": "msedge"})
        t0 = time.perf_counter()
        last_err: Exception | None = None
        for kw in attempts:
            try:
                self._browser = await self._pw.chromium.launch(
                    headless=bool(f.get("headless", True)),
                    slow_mo=int(f.get("slow_mo_ms") or 0),
                    args=args,
                    **kw,
                )
                self.log.info(f"浏览器已启动（{kw.get('channel') or 'chromium'}），预热耗时 {fmt_s((time.perf_counter() - t0) * 1000)}")
                break
            except Exception as e:  # 尝试下一个渠道
                last_err = e
                continue
        if self._browser is None:
            raise RuntimeError(
                "无法启动浏览器。请执行 `python -m playwright install chromium`，"
                f"或在配置 fill.browser_channel 指定 chrome / msedge。原始错误: {last_err}"
            )
        ctx_kw: dict[str, Any] = {
            "viewport": f.get("viewport") or {"width": 1280, "height": 900},
            "locale": f.get("locale") or "zh-CN",
            "timezone_id": f.get("timezone") or "Asia/Shanghai",
            "ignore_https_errors": bool(f.get("ignore_https_errors", False)),
        }
        if f.get("user_agent"):
            ctx_kw["user_agent"] = f["user_agent"]
        if f.get("extra_headers"):
            ctx_kw["extra_http_headers"] = dict(f["extra_headers"])
        self._context = await self._browser.new_context(**ctx_kw)
        blocked = {str(x).lower() for x in (f.get("block_resources") or [])}
        if blocked:
            async def _route(route):
                try:
                    if route.request.resource_type in blocked:
                        await route.abort()
                    else:
                        await route.continue_()
                except Exception:
                    pass
            await self._context.route("**/*", _route)
        self._warm_page = await self._context.new_page()
        await self._warm_page.goto("about:blank")
        self._started = True

    async def stop(self) -> None:
        self._started = False
        for closer in (
            lambda: self._warm_page.close() if self._warm_page else None,
            lambda: self._context.close() if self._context else None,
            lambda: self._browser.close() if self._browser else None,
        ):
            try:
                await closer()
            except Exception:
                pass
        self._warm_page = self._context = self._browser = None
        if self._pw is not None:
            try:
                await self._pw.stop()
            except Exception:
                pass
            self._pw = None

    # ---------------------------- 工具 ----------------------------

    async def _screenshot(self, page: Page, tag: str) -> str | None:
        try:
            self.shot_dir.mkdir(parents=True, exist_ok=True)
            name = f"{datetime.now().strftime('%Y%m%d-%H%M%S')}-{tag}-{int(time.time() * 1000) % 1000}.png"
            path = self.shot_dir / name
            await page.screenshot(path=str(path))
            return str(path)
        except Exception:
            return None

    async def _open(self, url: str) -> tuple[Page, dict]:
        """新开标签页并打开 URL，等待表单控件出现。"""
        assert self._context is not None
        f = self.fill_cfg
        page = await self._context.new_page()
        page.set_default_timeout(int(f.get("form_wait_ms") or 2500))
        nav_err = ""
        try:
            await page.goto(url, wait_until=f.get("wait_until") or "domcontentloaded", timeout=int(f.get("nav_timeout_ms") or 8000))
        except PlaywrightTimeoutError:
            nav_err = "页面加载超时，继续尝试"
        except PlaywrightError as e:
            nav_err = f"打开页面失败: {str(e).splitlines()[0][:160]}"
        # 等真正可填的控件出现（button 不算，避免导航栏按钮提前触发）
        try:
            await page.wait_for_selector(
                "input:not([type=hidden]):not([type=submit]):not([type=button]):not([type=reset]), textarea, select",
                state="visible", timeout=int(f.get("form_wait_ms") or 2500),
            )
        except Exception:
            pass
        return page, {"nav_error": nav_err, "url_now": page.url}

    # ---------------------------- 核心流程 ----------------------------

    async def fill_and_submit(self, url: str) -> FillResult:
        if not self._started:
            await self.start()
        t0 = time.perf_counter()
        res = FillResult(url=url, outcome="error", planned=0)
        page: Page | None = None
        f = self.fill_cfg
        try:
            page, meta = await self._open(url)
            t_nav = time.perf_counter()

            snap = await page.evaluate(JS_SNAPSHOT)
            fields = snap.get("fields") or []
            if not fields and not (snap.get("buttons") or []):
                res.outcome = "no_fields"
                res.message = meta.get("nav_error") or "页面没有可填写的表单控件"
                res.page_ms = (t_nav - t0) * 1000
                res.details["title"] = snap.get("title", "")
                if f.get("screenshot_on_unknown", True):
                    res.screenshot = await self._screenshot(page, "no-fields")
                return res

            plan = resolve_actions(snap, self.profile, self.cfg, page.url)
            actions = plan["actions"]
            res.planned = len(actions)
            res.unmatched = plan["unmatched"]
            res.details["notes"] = plan["notes"]
            if self.cfg["runtime"].get("print_snapshot"):
                self.log.info(f"字段快照: {len(fields)} 个控件, 计划填写 {len(actions)} 项")

            results: list[dict] = []
            if actions:
                results = await page.evaluate(JS_FILL, actions)
            t_fill = time.perf_counter()
            res.filled = sum(1 for r in results if r.get("ok"))
            res.details["fill_failures"] = [
                {"selector": a.get("selector"), "action": a.get("action"), "err": r.get("err"), "why": a.get("why")}
                for a, r in zip(actions, results) if not r.get("ok")
            ]
            res.page_ms = (t_nav - t0) * 1000
            res.fill_ms = (t_fill - t_nav) * 1000
            if res.unmatched:
                res.details["unmatched"] = res.unmatched

            # ---------- 提交 ----------
            baseline = await page.evaluate(JS_POLL)
            dialogs: list[str] = []

            def on_dialog(d):
                try:
                    dialogs.append(d.message)
                except Exception:
                    dialogs.append("")
                try:
                    asyncio.create_task(d.accept())
                except Exception:
                    pass

            page.on("dialog", on_dialog)

            btn = pick_submit_button(snap.get("buttons") or [], f)
            res.details["submit_button"] = btn
            clicked = False
            if btn:
                sel = btn["selector"]
                loc = page.locator(sel).first
                try:
                    await loc.click(timeout=1500)
                    clicked = True
                except Exception:
                    try:
                        await loc.click(timeout=900, force=True)
                        clicked = True
                    except Exception:
                        try:
                            clicked = bool(await page.evaluate(JS_CLICK_SELECTOR, sel))
                        except Exception:
                            clicked = False
            else:
                try:
                    clicked = bool(await page.evaluate(JS_FORM_SUBMIT))
                except Exception:
                    clicked = False
                if clicked:
                    res.details["submit_mode"] = "form.requestSubmit()"

            if not clicked:
                res.outcome = "submit_not_found"
                res.message = "没有找到可点击的提交按钮"
                res.submit_ms = (time.perf_counter() - t_fill) * 1000
                if f.get("screenshot_on_unknown", True):
                    res.screenshot = await self._screenshot(page, "no-submit")
                res.details["buttons"] = snap.get("buttons")
                return res

            # ---------- 等待并判定结果 ----------
            outcome, message, extra = await self._await_outcome(page, baseline, dialogs, f)
            res.outcome = outcome
            res.message = message
            res.details.update(extra)
            res.submit_ms = (time.perf_counter() - t_fill) * 1000
            if outcome in ("timeout_unknown", "error") and f.get("screenshot_on_unknown", True):
                res.screenshot = await self._screenshot(page, outcome)
            return res
        except Exception as e:
            res.outcome = "error"
            res.message = f"{type(e).__name__}: {str(e).splitlines()[0][:200]}"
            return res
        finally:
            res.elapsed_ms = (time.perf_counter() - t0) * 1000
            if page is not None:
                try:
                    await page.close()
                except Exception:
                    pass

    async def _await_outcome(self, page: Page, baseline: dict, dialogs: list[str], f: dict) -> tuple[str, str, dict]:
        """轮询页面，判断提交结果。成功文案/失败文案/弹窗都会参与判断，并与提交前基线对比出现次数。"""
        loop = asyncio.get_running_loop()
        wait_s = max(0.3, float(f.get("submit_wait_ms") or 5000) / 1000.0)
        deadline = loop.time() + wait_s
        poll_interval = 0.08
        success_texts = [str(x) for x in f.get("success_texts") or [] if str(x)]
        closed_texts = [str(x) for x in f.get("closed_texts") or [] if str(x)]
        error_texts = [str(x) for x in f.get("error_texts") or [] if str(x)]
        dup_texts = [t for t in error_texts if ("已提交" in t or "重复" in t)]
        success_url_rx = [re.compile(p, re.IGNORECASE) for p in f.get("success_url_regex") or []]
        base_url = baseline.get("url", "")
        base_text = baseline.get("text", "") or ""
        base_errs = set(baseline.get("errs") or [])
        last_poll: dict | None = None
        last_err = ""

        def from_dialogs() -> tuple[str, str] | None:
            for msg in list(dialogs):
                if not msg:
                    continue
                if any(t in msg for t in dup_texts):
                    return "already_submitted", f"弹窗: {msg}"
                if any(t in msg for t in closed_texts):
                    return "closed", f"弹窗: {msg}"
                if any(t in msg for t in success_texts):
                    return "success", f"弹窗: {msg}"

        while True:
            # 1) 弹窗信号（最快）
            d = from_dialogs()
            if d:
                return d[0], d[1], {"dialogs": dialogs[:5]}
            # 2) 页面信号
            poll = None
            try:
                poll = await page.evaluate(JS_POLL)
                last_poll = poll
            except PlaywrightError as e:
                last_err = str(e).splitlines()[0][:120]  # 导航中 context destroyed 属于正常现象
            if poll is not None:
                text = poll.get("text") or ""
                cur_url = poll.get("url") or ""
                url_changed = cur_url != base_url
                base_text_eff = "" if url_changed else base_text

                # 成功：文案计数增加（或跳转后重新出现）
                for t in success_texts:
                    if _count(text, t) > _count(base_text_eff, t):
                        return "success", f"页面出现「{t}」", {"signal": t, "final_url": cur_url}
                if url_changed and any(rx.search(cur_url) for rx in success_url_rx):
                    return "success", f"跳转到成功页: {cur_url}", {"final_url": cur_url}
                # 名额已满 / 已截止
                for t in closed_texts:
                    if _count(text, t) > _count(base_text_eff, t):
                        return "closed", f"页面出现「{t}」", {"signal": t, "final_url": cur_url}
                # 新出现的错误提示
                new_errs = [e for e in (poll.get("errs") or []) if e and e not in base_errs]
                dup_hit = next((t for t in dup_texts if _count(text, t) > _count(base_text_eff, t)), None)
                if dup_hit:
                    return "already_submitted", f"页面提示: {dup_hit}", {"signal": dup_hit, "errs": new_errs[:5]}
                if new_errs:
                    return "validation_failed", "；".join(new_errs[:3]), {"errs": new_errs[:8]}
                for t in error_texts:
                    if t in dup_texts:
                        continue
                    if _count(text, t) > _count(base_text_eff, t):
                        return "validation_failed", f"页面出现「{t}」", {"signal": t, "errs": new_errs[:5]}
            if loop.time() >= deadline:
                break
            await asyncio.sleep(poll_interval)

        extra = {"dialogs": dialogs[:5], "final_url": (last_poll or {}).get("url", ""), "poll_error": last_err}
        if f.get("unknown_as_success"):
            return "success", "未检测到明确结果，按配置视为成功", extra
        return "timeout_unknown", f"等待 {wait_s:.1f}s 未检测到明确成功/失败信号", extra

    # ---------------------------- 诊断 ----------------------------

    async def probe(self, url: str) -> dict:
        """打开页面并输出字段清单 + 自动匹配预览，用于配置调优。"""
        if not self._started:
            await self.start()
        page, meta = await self._open(url)
        try:
            snap = await page.evaluate(JS_SNAPSHOT)
            plan = resolve_actions(snap, self.profile, self.cfg, page.url)
            btn = pick_submit_button(snap.get("buttons") or [], self.fill_cfg)
            plan_by_sel = {}
            for a in plan["actions"]:
                plan_by_sel.setdefault(a.get("selector"), []).append({
                    k: v for k, v in a.items() if k != "selector"
                })
            fields_out = []
            for f in snap.get("fields") or []:
                item = {
                    "selector": f["selector"],
                    "type": f["type"],
                    "name": f.get("name", ""),
                    "id": f.get("id", ""),
                    "label": f.get("label") or f.get("nearby") or f.get("placeholder") or "",
                    "required": bool(f.get("required")),
                    "options": [o["text"] for o in (f.get("options") or [])][:30] if f.get("options") else None,
                    "current_value": f.get("value", "") if f["type"] not in ("radio", "checkbox") else f.get("checked"),
                    "planned": plan_by_sel.get(f["selector"]),
                }
                if item["options"] is None:
                    item.pop("options")
                fields_out.append(item)
            return {
                "url": page.url,
                "requested_url": url,
                "title": snap.get("title", ""),
                "nav_error": meta.get("nav_error", ""),
                "fields": fields_out,
                "actions": plan["actions"],
                "unmatched": plan["unmatched"],
                "notes": plan["notes"],
                "buttons": snap.get("buttons") or [],
                "suggested_submit": btn,
            }
        finally:
            try:
                await page.close()
            except Exception:
                pass
