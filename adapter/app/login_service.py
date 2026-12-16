"""Browser-assisted collector-account login service for the XPENG adapter.

The first login needs human interaction: the SMS code arrives on the owner's
phone, and both NetEase Yidun slider tickets must be produced by a real drag.
After this service saves AT/RT/uid, the background adapter can refresh and poll
without repeating the browser flow.
"""

from __future__ import annotations

import json
import os
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

APP_DIR = Path(__file__).resolve().parent
VENDOR_DIR = APP_DIR / "vendor"
sys.path.insert(0, str(VENDOR_DIR))

import login as vendor_login  # noqa: E402

from xpeng_adapter.secrets_store import save_tokens, token_audit  # noqa: E402

CAPTCHA_ID = "f6c14777879d4a75b683b29be6709db6"
STATE: dict[str, Any] = {
    "mobile": os.environ.get("XPENG_MOBILE", ""),
    "xid": None,
    "verified": False,
    "logged_in": False,
    "audit": {},
}

PAGE = """<!doctype html>
<html lang="zh-CN"><head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>XPENG 采集账号登录</title>
<script src="https://cstaticdun.126.net/load.min.js"></script>
<style>
:root { color-scheme: light; }
body { margin:0; min-height:100vh; display:flex; align-items:center; justify-content:center;
       font:15px/1.6 -apple-system,"PingFang SC",sans-serif; background:#eef1f6; color:#1a1a1a; }
.card { width:360px; padding:28px 24px; background:#fff; border-radius:16px;
        box-shadow:0 8px 32px rgba(0,0,0,.08); }
h1 { margin:0 0 6px; font-size:19px; }
.sub { margin:0 0 20px; color:#8a8f99; font-size:13px; }
button { width:100%; padding:13px; border:0; border-radius:10px; background:#111; color:#fff;
         font-size:15px; cursor:pointer; }
button:disabled { background:#c9ced6; cursor:default; }
input { width:100%; box-sizing:border-box; padding:13px; margin-bottom:12px;
        border:1px solid #e2e5ea; border-radius:10px; font-size:17px; letter-spacing:4px; text-align:center; }
#msg { margin-top:14px; font-size:13px; color:#8a8f99; min-height:20px; }
#msg.err { color:#d93025; } #msg.ok { color:#1a7f37; }
.hide { display:none; } #captcha, #captcha2 { margin-top:16px; }
</style></head>
<body><div class="card">
<h1>手机号登录</h1>
<p class="sub">验证码发送至采集账号手机号；两道滑块均需真人拖动。</p>
<div id="step1">
<input id="mobile" inputmode="tel" maxlength="11" placeholder="采集账号手机号" autocomplete="tel">
<button id="go">开始验证</button><div id="captcha"></div>
</div>
<div id="step2" class="hide">
<input id="code" inputmode="numeric" maxlength="6" placeholder="短信验证码" autocomplete="one-time-code">
<button id="submit">登录</button>
</div>
<div id="step3" class="hide">
<p class="sub" style="margin:16px 0 10px">第二道滑块：验证码已通过，请再拖一次。</p>
<button id="go2">拖动第二道滑块</button><div id="captcha2"></div>
</div>
<p id="msg"></p>
</div>
<script>
const msg = (t, k) => { const e = document.getElementById('msg'); e.textContent = t; e.className = k || ''; };
let inst = null, inst2 = null;
const mobileInput = document.getElementById('mobile');
mobileInput.value = window.PHONE || '';

fetch('/api/state').then(r => r.json()).then(s => {
  if (s.mobile) mobileInput.value = s.mobile;
  if (s.xid) { document.getElementById('step1').classList.add('hide');
               document.getElementById('step2').classList.remove('hide'); }
  if (s.logged_in) msg('采集账号会话已保存，可关闭本页面。', 'ok');
});

initNECaptcha({ captchaId: '%CAPTCHA_ID%', element: '#captcha', mode: 'popup', width: '329px',
  onVerify: async (err, data) => {
    if (err) { msg('滑块出错：' + (err.message || JSON.stringify(err)), 'err'); return; }
    msg('滑块通过，正在发送短信…');
    const r = await fetch('/api/validate', { method:'POST', headers:{'Content-Type':'application/json'},
      body: JSON.stringify({ mobile: mobileInput.value.trim(), validate: data.validate }) });
    const j = await r.json();
    if (!j.ok) { msg('发码失败：' + j.error, 'err'); return; }
    document.getElementById('step1').classList.add('hide');
    document.getElementById('step2').classList.remove('hide');
    document.getElementById('code').focus(); msg('验证码已发送，请查收短信', 'ok');
  } }, instance => { inst = instance; msg('点击「开始验证」弹出滑块'); });

document.getElementById('go').onclick = () => {
  if (!inst) { msg('滑块尚未就绪，请稍候', 'err'); return; }
  if (!mobileInput.value.trim()) { msg('请先输入采集账号手机号', 'err'); return; }
  msg('请拖动滑块'); inst.popUp();
};

document.getElementById('submit').onclick = async () => {
  const code = document.getElementById('code').value.trim();
  if (!code) { msg('请输入验证码', 'err'); return; }
  const b = document.getElementById('submit'); b.disabled = true; msg('正在校验验证码…');
  const r = await fetch('/api/code', { method:'POST', headers:{'Content-Type':'application/json'},
    body: JSON.stringify({ code }) });
  const j = await r.json();
  if (!j.ok) { msg('登录失败：' + j.error, 'err'); b.disabled = false; return; }
  if (j.need_drag) { msg('验证码通过，请拖第二道滑块', 'ok');
    document.getElementById('step2').classList.add('hide');
    document.getElementById('step3').classList.remove('hide'); return; }
  msg('登录成功，token 已保存', 'ok'); b.textContent = '已登录';
};

initNECaptcha({ captchaId: '%CAPTCHA_ID%', element: '#captcha2', mode: 'popup', width: '329px',
  onVerify: async (err, data) => {
    if (err) { msg('第二道滑块出错：' + (err.message || JSON.stringify(err)), 'err'); return; }
    msg('正在提交第二道滑块票据…');
    const r = await fetch('/api/drag2', { method:'POST', headers:{'Content-Type':'application/json'},
      body: JSON.stringify({ validate: data.validate }) });
    const j = await r.json();
    if (!j.ok) { msg('换 token 失败：' + j.error, 'err'); return; }
    msg('登录成功，采集账号会话已保存', 'ok');
  } }, instance => { inst2 = instance; });

document.getElementById('go2').onclick = () => {
  if (!inst2) { msg('第二道滑块尚未就绪，请稍候', 'err'); return; }
  msg('请拖动第二道滑块'); inst2.popUp();
};
</script></body></html>"""


class LoginHandler(BaseHTTPRequestHandler):
    server_version = "xpeng-adapter-login/0.1"

    def log_message(self, fmt: str, *args: Any) -> None:
        return

    def _json(self, status: int, payload: dict[str, Any]) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _body(self) -> dict[str, Any]:
        length = int(self.headers.get("Content-Length") or 0)
        if length == 0:
            return {}
        return json.loads(self.rfile.read(length) or b"{}")

    def do_GET(self) -> None:
        path = self.path.split("?", 1)[0]
        if path in ("/", "/login", "/index.html"):
            body = PAGE.replace("%CAPTCHA_ID%", CAPTCHA_ID).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        if path == "/api/state":
            self._json(200, {
                "mobile": STATE["mobile"],
                "xid": STATE["xid"],
                "verified": STATE["verified"],
                "logged_in": STATE["logged_in"],
                "audit": STATE["audit"],
            })
            return
        self._json(404, {"error": "not_found", "path": path})

    def do_POST(self) -> None:
        path = self.path.split("?", 1)[0]
        body = self._body()
        try:
            if path == "/api/validate":
                mobile = (body.get("mobile") or STATE["mobile"]).strip()
                validate = (body.get("validate") or "").strip()
                if not mobile:
                    return self._json(400, {"ok": False, "error": "缺少采集账号手机号"})
                if not validate:
                    return self._json(400, {"ok": False, "error": "没有拿到滑块票据"})
                STATE["mobile"] = mobile
                STATE["xid"] = vendor_login.send_code(mobile, validate)
                return self._json(200, {"ok": True, "xid": STATE["xid"]})

            if path == "/api/code":
                code = (body.get("code") or "").strip()
                if not STATE["xid"]:
                    return self._json(400, {"ok": False, "error": "还没有发码会话，请重新拖动滑块"})
                vendor_login.verify_code(STATE["mobile"], code, STATE["xid"])
                STATE["verified"] = True
                return self._json(200, {"ok": True, "need_drag": True})

            if path == "/api/drag2":
                validate = (body.get("validate") or "").strip()
                if not STATE["verified"]:
                    return self._json(400, {"ok": False, "error": "验证码还没通过，先填验证码"})
                if not validate:
                    return self._json(400, {"ok": False, "error": "没有拿到第二道滑块票据"})
                trials, data = vendor_login.try_second_drag(STATE["mobile"], STATE["xid"], validate)
                if not data:
                    return self._json(200, {"ok": False, "error": trials[-1] if trials else "换 token 失败",
                                            "trials": trials})
                at, rt = vendor_login.tokens_of({**data, "_keypool": data.get("_keypool")})
                uid = data.get("_uid") or data.get("uid")
                if not at or not rt or not uid:
                    return self._json(200, {"ok": False, "error": "登录返回 200 但缺少 AT/RT/uid",
                                            "keys": sorted(data.keys())})
                pool = data.get("_keypool")
                access_jwt = refresh_jwt = ""
                try:
                    access_jwt = vendor_login.unwrap_token_weeb(at, pool=pool)
                    refresh_jwt = vendor_login.unwrap_token_weeb(rt, pool=pool)
                except Exception:
                    # Keep the envelope for audit; the REST session reports the missing JWT on use.
                    access_jwt = refresh_jwt = ""
                token_payload = {
                    "accessToken": at,
                    "refreshToken": rt,
                    "uid": uid,
                    "accessJwt": access_jwt,
                    "refreshJwt": refresh_jwt,
                    "expiresIn": data.get("expiresIn") or 7200,
                    "minted_at": time.time(),
                }
                STATE["audit"] = save_tokens(token_payload)
                STATE["logged_in"] = True
                return self._json(200, {"ok": True, "audit": STATE["audit"]})

            self._json(404, {"error": "not_found", "path": path})
        except Exception as exc:  # noqa: BLE001 - surface a safe error to the login page
            self._json(500, {"ok": False, "error": f"{type(exc).__name__}: {exc}"})


def create_login_server(host: str, port: int) -> ThreadingHTTPServer:
    server = ThreadingHTTPServer((host, port), LoginHandler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return server


if __name__ == "__main__":
    login_host = os.environ.get("LOGIN_HOST", "0.0.0.0")
    login_port = int(os.environ.get("LOGIN_PORT", "8765"))
    server = create_login_server(login_host, login_port)
    print(f"XPENG adapter login page: http://{login_host}:{login_port}")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        server.server_close()
