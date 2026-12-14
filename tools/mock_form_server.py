"""本地模拟"学校志愿报名表"（仅用于离线自测，不依赖外网）。

  python tools/mock_form_server.py 8765
  浏览器打开 http://127.0.0.1:8765/form 即可看到表单
  POST /api/submit 会记录提交内容；GET /api/submissions 查看记录
  http://127.0.0.1:8765/form?closed=1 模拟"名额已满"
"""
from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

FORM_HTML = r"""<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>校青年志愿者协会 · 志愿服务报名</title>
<style>
  body { font-family: "Microsoft YaHei", system-ui, sans-serif; background: #f4f6fb; margin: 0; color: #222; }
  .page { max-width: 620px; margin: 24px auto; background: #fff; border-radius: 14px; padding: 26px 30px 34px; box-shadow: 0 8px 28px rgba(20,40,90,.08); }
  h1 { font-size: 21px; margin: 0 0 8px; }
  .notice { font-size: 13px; color: #8a6d3b; background: #fff8e6; border: 1px solid #ffe1a8; padding: 8px 12px; border-radius: 8px; }
  .field { margin: 16px 0; }
  .field > label:first-child, .qtitle { display: block; font-size: 14px; font-weight: 600; margin-bottom: 6px; }
  input[type=text], input[type=tel], select { width: 100%; box-sizing: border-box; padding: 9px 12px; border: 1px solid #cfd6e4; border-radius: 8px; font-size: 14px; }
  .field label { margin-right: 16px; font-size: 14px; }
  .custom-radio span { display: inline-block; padding: 6px 14px; border: 1px solid #cfd6e4; border-radius: 18px; }
  .actions { margin-top: 24px; display: flex; gap: 12px; }
  button { padding: 10px 26px; font-size: 15px; border-radius: 8px; border: 0; cursor: pointer; }
  #btn-reset { background: #eef1f6; color: #333; }
  #btn-submit { background: #2563eb; color: #fff; }
  .error-msg { margin-top: 14px; padding: 10px 12px; background: #fdecec; color: #b42318; border-radius: 8px; font-size: 14px; }
  .result { text-align: center; padding: 26px 0 10px; }
  .result h2 { color: #15803d; margin: 0 0 8px; }
</style>
</head>
<body>
<div class="page">
  <h1>校青年志愿者协会 · 志愿服务报名</h1>
  <p class="notice">说明：报名成功后请留意群通知；名额有限，先到先得。</p>
  <form id="signup">
    <div class="field"><label for="q1">姓名</label><input id="q1" name="name" type="text" placeholder="请输入姓名" maxlength="20"></div>
    <div class="field"><label for="q2">学号</label><input id="q2" name="student_id" type="text" placeholder="请输入学号"></div>
    <div class="field"><label for="q3">手机号</label><input id="q3" name="phone" type="tel" placeholder="请输入手机号"></div>
    <div class="field"><label for="q4">班级</label><input id="q4" name="class" type="text" placeholder="如：软工2301"></div>
    <div class="field"><span class="qtitle">性别</span>
      <label><input type="radio" name="gender" value="男"> 男</label>
      <label><input type="radio" name="gender" value="女"> 女</label>
    </div>
    <div class="field"><label for="q5">意向时段</label>
      <select id="q5" name="slot">
        <option value="">请选择</option>
        <option value="am">上午 8:30-11:30</option>
        <option value="pm">下午 14:00-17:30</option>
        <option value="night">晚上 18:00-21:00</option>
      </select>
    </div>
    <div class="field"><span class="qtitle">可参与日期（多选）</span>
      <label><input type="checkbox" name="days" value="Mon"> 周一</label>
      <label><input type="checkbox" name="days" value="Tue"> 周二</label>
      <label><input type="checkbox" name="days" value="Wed"> 周三</label>
    </div>
    <div class="field"><span class="qtitle">是否服从调剂</span>
      <label class="custom-radio" for="q6a"><input type="radio" id="q6a" name="adjust" value="yes" style="display:none"><span>服从调剂</span></label>
      <label class="custom-radio" for="q6b"><input type="radio" id="q6b" name="adjust" value="no" style="display:none"><span>不服从</span></label>
    </div>
    <div class="field"><label><input type="checkbox" id="q7" name="agree"> 我已阅读并同意《志愿者服务承诺》</label></div>
    <div class="actions">
      <button type="reset" id="btn-reset">重置</button>
      <button type="submit" id="btn-submit">提交报名</button>
    </div>
    <div id="err" class="error-msg" style="display:none"></div>
  </form>
  <div id="done" class="result" style="display:none"></div>
</div>
<script>
(function () {
  var CLOSED = __CLOSED__;
  var form = document.getElementById('signup');
  var errBox = document.getElementById('err');
  function val(id) { return (document.getElementById(id).value || '').trim(); }
  function radio(name) {
    var el = document.querySelector('input[name="' + name + '"]:checked');
    return el ? el.value : '';
  }
  function collect() {
    var days = [];
    document.querySelectorAll('input[name="days"]:checked').forEach(function (e) { days.push(e.value); });
    return {
      name: val('q1'), student_id: val('q2'), phone: val('q3'), "class": val('q4'),
      gender: radio('gender'), slot: val('q5'), days: days, adjust: radio('adjust'),
      agree: document.getElementById('q7').checked
    };
  }
  function showErr(msg) { errBox.textContent = msg; errBox.style.display = 'block'; }
  form.addEventListener('submit', function (e) {
    e.preventDefault();
    errBox.style.display = 'none';
    if (CLOSED) { showErr('名额已满，报名已结束'); return; }
    if (!val('q1') || !val('q2') || !val('q3')) { showErr('请填写姓名、学号、手机号'); return; }
    if (!/^1\d{10}$/.test(val('q3'))) { showErr('手机号格式不正确'); return; }
    if (!document.getElementById('q7').checked) { showErr('请先勾选同意《志愿者服务承诺》'); return; }
    var payload = collect();
    setTimeout(function () {
      fetch('/api/submit', {
        method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(payload)
      }).then(function (r) { return r.json(); }).then(function (res) {
        if (!res.ok) { showErr(res.error || '提交失败，请重试'); return; }
        form.style.display = 'none';
        var done = document.getElementById('done');
        done.innerHTML = '<h2>提交成功</h2><p>感谢您的参与！你的报名已收到。</p>';
        done.style.display = 'block';
      }).catch(function () { showErr('网络异常，请稍后重试'); });
    }, 260);
  });
})();
</script>
</body>
</html>
"""


class MockState:
    def __init__(self):
        self.lock = threading.Lock()
        self.submissions: list[dict] = []


class _Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    state: MockState = None  # type: ignore

    def log_message(self, fmt, *args):  # 静默
        pass

    def _send(self, code: int, ctype: str, body: bytes) -> None:
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("Connection", "close")
        self.end_headers()
        try:
            self.wfile.write(body)
        except Exception:
            pass

    def do_GET(self):
        path, _, query = self.path.partition("?")
        if path in ("/", "/form"):
            closed = "closed=1" in query
            html = FORM_HTML.replace("__CLOSED__", "true" if closed else "false")
            self._send(200, "text/html; charset=utf-8", html.encode("utf-8"))
        elif path == "/api/submissions":
            with self.state.lock:
                body = json.dumps({"submissions": self.state.submissions}, ensure_ascii=False)
            self._send(200, "application/json; charset=utf-8", body.encode("utf-8"))
        else:
            self._send(404, "text/plain; charset=utf-8", b"not found")

    def do_POST(self):
        path = self.path.partition("?")[0]
        if path != "/api/submit":
            self._send(404, "text/plain; charset=utf-8", b"not found")
            return
        length = int(self.headers.get("Content-Length") or 0)
        try:
            data = json.loads(self.rfile.read(length).decode("utf-8"))
            if not (data.get("name") and data.get("student_id") and data.get("phone")):
                raise ValueError("missing required fields")
        except Exception as e:
            body = json.dumps({"ok": False, "error": f"提交失败：{e}"}, ensure_ascii=False)
            self._send(400, "application/json; charset=utf-8", body.encode("utf-8"))
            return
        with self.state.lock:
            self.state.submissions.append(data)
        self._send(200, "application/json; charset=utf-8", b'{"ok": true}')


def start_server(port: int = 0) -> tuple[ThreadingHTTPServer, MockState]:
    state = MockState()
    handler = type("BoundHandler", (_Handler,), {"state": state})
    httpd = ThreadingHTTPServer(("127.0.0.1", port), handler)
    t = threading.Thread(target=httpd.serve_forever, daemon=True)
    t.start()
    return httpd, state


if __name__ == "__main__":
    import sys

    port = int(sys.argv[1]) if len(sys.argv) > 1 else 8765
    srv, st = start_server(port)
    print(f"模拟报名表已启动: http://127.0.0.1:{srv.server_address[1]}/form  (Ctrl+C 退出)")
    try:
        threading.Event().wait()
    except KeyboardInterrupt:
        srv.shutdown()
