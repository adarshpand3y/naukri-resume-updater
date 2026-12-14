"""Runs the real browser flow against a small local imitation of the profile page."""
import sys
import threading
from datetime import date, datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import unquote

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import naukri_updater as app

TODAY = datetime.now(app.IST).date()
YESTERDAY = TODAY - timedelta(days=1)

DIRECT = '<input type="file" id="attachCV" onchange="send(this)">'
LAZY = """<input type="button" value="Update resume" onclick="
  const i = document.createElement('input'); i.type = 'file'; i.onchange = () => send(i); i.click()">"""


@pytest.fixture
def site(monkeypatch, tmp_path):
    state = {"mode": "ok", "control": DIRECT, "shown": YESTERDAY, "received": None, "login": "ok", "attempts": 0}

    class Handler(BaseHTTPRequestHandler):
        def reply(self, body, status=200):
            self.send_response(status)
            self.send_header("Content-Type", "text/html")
            self.send_header("Set-Cookie", "renewed=yes; Path=/; Max-Age=9999")
            self.end_headers()
            self.wfile.write(body.encode())

        def do_GET(self):
            if self.path.startswith("/nlogin"):
                return self.reply("login page")
            if state["mode"] == "blocked":
                return self.reply("Access Denied", 403)
            if self.path == "/mnjuser/homepage":
                return self.reply('<a href="/mnjuser/profile">View profile</a>')
            if self.path == "/" and state["mode"] != "expired":
                # A login button that shows briefly before the redirect must not cause a login.
                return self.reply("""<a id="login_Layer">Login</a>
                    <script>setTimeout(() => location = '/mnjuser/homepage', 700)</script>""")
            if self.path == "/":
                return self.reply("""<a id="login_Layer" onclick="panel.hidden = false">Login</a><div id="panel" hidden>
                    <form name="login-form"><div role="alert" id="err"></div><input type="text" id="user">
                    <input type="password" id="pass"><button type="submit" class="loginButton">Login</button>
                    <button class="otpButton">Use OTP to Login</button></form></div>
                    <p id="otp"></p><iframe src="/recaptcha/bframe" id="cap" style="visibility:hidden"></iframe>
                    <script>document.forms[0].onsubmit = async (e) => {
                      e.preventDefault();
                      const body = user.value + '|' + pass.value;
                      const t = await (await fetch('/login', {method: 'POST', body})).text();
                      if (t == 'ok') location = '/mnjuser/homepage';
                      if (t == 'wrong') err.textContent = 'Invalid details';
                      if (t == 'otp') otp.textContent = 'Enter the OTP sent to your phone';
                      if (t == 'captcha') cap.style.visibility = 'visible';
                    }</script>""")
            if self.path != "/mnjuser/profile":
                return self.reply("other page")
            if state["mode"] in ("expired", "profile_expired"):
                return self.reply("<script>setTimeout(() => location = '/nlogin/login', 300)</script>")
            self.reply(f"""<div class="updateOn">Uploaded on {state['shown']:%b %d, %Y}</div>
                {state['control']}<p id="msg"></p><script>
                async function send(i) {{
                  const r = await fetch('/upload', {{method: 'POST', body: i.files[0], headers: {{'X-Name': encodeURIComponent(i.files[0].name)}}}});
                  if (r.ok) msg.textContent = 'Resume has been successfully uploaded.';
                }}</script>""")

        def do_POST(self):
            body = self.rfile.read(int(self.headers["Content-Length"]))
            if self.path == "/login":
                state["attempts"] += 1
                outcome = state["login"] if body == b"me@example.com|p%w;#d" else "wrong"
                if outcome == "ok":
                    state["mode"] = "ok"
                return self.reply(outcome)
            if state["mode"] == "rejects":
                return self.reply("no", 500)
            state.update(received=body, shown=TODAY, name=unquote(self.headers["X-Name"]))
            self.reply("ok")

        def log_message(self, *args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    monkeypatch.setattr(app, "PAUSE_SECONDS", (0, 0))
    monkeypatch.setattr(app, "HOME_URL", f"http://127.0.0.1:{server.server_port}/")
    monkeypatch.setattr(app, "DATA", tmp_path)
    monkeypatch.setattr(app, "SESSION", tmp_path / "session.json")
    app.SESSION.write_text('{"cookies": [], "origins": []}')
    state["resume"] = tmp_path / "resume.pdf"
    state["resume"].write_bytes(b"%PDF-1.4 test")
    yield state
    server.shutdown()
    server.server_close()


GOOD = ("me@example.com", "p%w;#d")


def run(site, credentials=None):
    resume = app.resume_payload(site["resume"], "My Name - Developer")
    return app.command_with_session(
        lambda page: app.upload_resume(page, resume, confirm_timeout=4), credentials, headless=True
    )


@pytest.mark.parametrize("control", [DIRECT, LAZY])
def test_uploads_file_and_saves_renewed_session(site, control):
    site["control"] = control
    assert "uploaded" in run(site)
    assert site["received"] == b"%PDF-1.4 test"
    assert site["name"] == "My Name - Developer.pdf"
    assert "renewed" in app.SESSION.read_text()


@pytest.mark.parametrize(
    "mode, error", [("expired", app.SessionExpired), ("blocked", app.Blocked), ("rejects", app.UpdaterError)]
)
def test_failures_are_reported_and_keep_the_old_session(site, mode, error):
    site["mode"] = mode
    with pytest.raises(error):
        run(site)
    assert list(app.DATA.glob("failure-*.png"))
    assert "renewed" not in app.SESSION.read_text()


def test_rejected_upload_is_not_hidden_by_an_earlier_one_today(site):
    site.update(mode="rejects", shown=TODAY)
    with pytest.raises(app.UpdaterError):
        run(site)


@pytest.mark.parametrize("has_session", [True, False])
def test_logs_in_when_session_is_expired_or_missing(site, has_session):
    site["mode"] = "expired"
    if not has_session:
        app.SESSION.unlink()
    assert "uploaded" in run(site, GOOD)
    assert site["received"] and site["attempts"] == 1
    assert app.SESSION.is_file()


def test_pauses_before_each_step(site, monkeypatch):
    waits = []
    monkeypatch.setattr(app, "PAUSE_SECONDS", (0.01, 0.05))
    monkeypatch.setattr(app, "pause", lambda page, real=app.pause: (waits.append(1), real(page)))
    site["mode"] = "expired"
    run(site, GOOD)
    # homepage, login button, email, password, submit, profile, file, reload
    assert len(waits) == 8


def test_logs_in_again_when_only_the_profile_says_expired(site, monkeypatch):
    site["mode"] = "profile_expired"
    homes = []
    real = app.open_home

    def open_home(page):
        homes.append(1)
        if len(homes) == 2:
            site["mode"] = "expired"
        return real(page)

    monkeypatch.setattr(app, "open_home", open_home)
    assert "uploaded" in run(site, GOOD)
    assert len(homes) == 2 and site["attempts"] == 1


def test_dropped_connection_is_reported_as_blocked(site, monkeypatch):
    class Page:
        def wait_for_timeout(self, ms):
            pass

        def goto(self, *args, **kwargs):
            raise app.PlaywrightError("Page.goto: net::ERR_HTTP2_PROTOCOL_ERROR at https://example.com")

    with pytest.raises(app.Blocked):
        app.visit(Page(), "https://example.com")


def test_does_not_log_in_while_session_works(site):
    run(site, GOOD)
    assert site["attempts"] == 0


@pytest.mark.parametrize("outcome, text", [("wrong", "rejected"), ("otp", "OTP"), ("captcha", "CAPTCHA")])
def test_refused_login_stops_after_one_attempt(site, caplog, outcome, text):
    site.update(mode="expired", login=outcome)
    with pytest.raises(app.LoginFailed, match=text):
        run(site, GOOD)
    assert site["attempts"] == 1 and site["received"] is None
    assert GOOD[1] not in caplog.text


def test_config(monkeypatch, tmp_path):
    for name in ("EMAIL", "PASSWORD", "RESUME", "UPLOAD_NAME", "NTFY_URL", "START_DELAY_MINUTES", "PAUSE_SECONDS"):
        monkeypatch.delenv(f"NAUKRI_{name}", raising=False)
    monkeypatch.setattr(app, "ROOT", tmp_path)
    env = tmp_path / ".env"
    assert app.load_config()["credentials"] is None  # no file yet
    assert (app.load_config()["start_delay"], app.load_config()["pause"]) == ((1, 10), (2, 6))
    env.write_text("NAUKRI_START_DELAY_MINUTES=5-20\nNAUKRI_PAUSE_SECONDS=0\n")
    assert (app.load_config()["start_delay"], app.load_config()["pause"]) == ((5, 20), (0, 0))

    env.write_text("NAUKRI_EMAIL=me@example.com\nNAUKRI_PASSWORD=p%w;#d\n", encoding="utf-8-sig")
    assert app.load_config()["credentials"] == GOOD
    env.write_text("NAUKRI_EMAIL=me@example.com\nNAUKRI_PASSWORD='a #${HOME}$b'\nNAUKRI_RESUME=cv.pdf\n")
    assert app.load_config()["credentials"][1] == "a #${HOME}$b"
    assert app.load_config()["resume"] == tmp_path / "cv.pdf"
    env.write_text("NAUKRI_EMAIL=\nNAUKRI_PASSWORD=\n")
    assert app.load_config()["credentials"] is None
    env.write_text("NAUKRI_EMAIL=me@example.com\n")
    with pytest.raises(app.UpdaterError):
        app.load_config()

    monkeypatch.setenv("NAUKRI_PASSWORD", "from-environment")
    assert app.load_config()["credentials"][1] == "from-environment"


@pytest.mark.parametrize("args, waits", [(["update"], 1), (["update", "--now"], 0), (["check"], 0)])
def test_only_update_waits_at_the_start(site, monkeypatch, args, waits):
    slept = []
    monkeypatch.setattr(app, "PAUSE_SECONDS", (0, 0))
    monkeypatch.setattr(app.time, "sleep", slept.append)
    monkeypatch.setattr(app, "command_with_session", lambda *a: "done")
    monkeypatch.setattr(
        app, "load_config",
        lambda: {"credentials": None, "resume": site["resume"], "upload_name": "", "ntfy_url": "",
                 "start_delay": (1, 10), "pause": (3, 4)},
    )
    assert app.main(args) == 0
    assert app.PAUSE_SECONDS == (3, 4)
    assert len(slept) == waits
    assert all(60 <= seconds <= 600 for seconds in slept)


def test_judge_needs_evidence():
    assert "uploaded" in app.judge(None, TODAY, True, TODAY)
    assert "uploaded" in app.judge(YESTERDAY, TODAY, False, TODAY)
    for before in (None, TODAY):
        with pytest.raises(app.UpdaterError):
            app.judge(before, TODAY, False, TODAY)


def test_parse_range():
    assert app.parse_range("X", "1.5 - 3") == (1.5, 3)
    for bad in ("6-2", "abc", "-5", "2-", "1-61"):
        with pytest.raises(app.UpdaterError):
            app.parse_range("X", bad)


def test_parse_date():
    assert app.parse_date("Uploaded on Dec 14, 2026") == date(2026, 12, 14)
    assert app.parse_date("Uploaded on Dec 4, 2026") == date(2026, 12, 4)
    assert app.parse_date("Last updated today") == TODAY
    assert app.parse_date("nothing here") is None


@pytest.mark.parametrize(
    "custom, sent",
    [("", "cv.pdf"), ("Jane_Doe", "Jane_Doe.pdf"), ("Jane.pdf", "Jane.pdf"), ("Jane.docx", "Jane.pdf"), ("J. Doe", "J. Doe.pdf")],
)
def test_upload_name(tmp_path, custom, sent):
    path = tmp_path / "cv.pdf"
    path.write_bytes(b"x")
    assert app.resume_payload(path, custom)["name"] == sent


@pytest.mark.parametrize("custom", ["a/b", "a\\b", "what?", ".pdf", "..."])
def test_bad_upload_name(tmp_path, custom):
    path = tmp_path / "cv.pdf"
    path.write_bytes(b"x")
    with pytest.raises(app.UpdaterError):
        app.resume_payload(path, custom)


def test_validate_resume(tmp_path):
    with pytest.raises(app.UpdaterError):
        app.validate_resume(tmp_path / "missing.pdf")
    bad = tmp_path / "resume.exe"
    bad.write_bytes(b"x")
    with pytest.raises(app.UpdaterError):
        app.validate_resume(bad)
