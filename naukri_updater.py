"""Re-upload your resume to your own Naukri.com profile.

    python naukri_updater.py login    log in by hand and save the session (only
                                      needed if automatic login is off or refused)
    python naukri_updater.py check    confirm the saved session still works
    python naukri_updater.py update   wait a few random minutes, upload the resume
                                      and confirm it was accepted (--now: no wait)
"""
import argparse
import logging
import os
import random
import re
import sys
import time
import urllib.request
from datetime import datetime, timedelta, timezone
from logging.handlers import RotatingFileHandler
from pathlib import Path

from dotenv import dotenv_values
from playwright.sync_api import Error as PlaywrightError
from playwright.sync_api import TimeoutError as PlaywrightTimeout
from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parent
DATA = ROOT / "data"
SESSION = DATA / "session.json"

HOME_URL = "https://www.naukri.com/"

# If Naukri changes its profile page, these are the lines to fix.
FILE_INPUT = "#attachCV"
UPDATE_BUTTON = "input[value='Update resume' i], button:has-text('Update resume')"
UPLOAD_DATE = "[class*='updateOn']"
PROFILE_LINK = "a[href*='/mnjuser/profile']"  # on the homepage only when logged in
LOGIN_BUTTON = "#login_Layer"  # on the homepage only when logged out; opens the login panel
LOGIN_FORM = "form[name='login-form']"
LOGIN_EMAIL = f"{LOGIN_FORM} input[type='text']"
LOGIN_PASSWORD = f"{LOGIN_FORM} input[type='password']"
LOGIN_SUBMIT = f"{LOGIN_FORM} button.loginButton"
LOGIN_ERROR = f"{LOGIN_FORM} [role='alert'], [class*='server-err'], .erLbl"
CAPTCHA = "iframe[src*='recaptcha'][src*='bframe']"  # in the page but hidden until a challenge is shown
OTP_TEXT = re.compile(r"enter (the |your )?(\d.digit )?(otp|verification code)", re.I)
SUCCESS_TEXT = re.compile(r"successfully (uploaded|updated)|(uploaded|updated) successfully", re.I)

PAUSE_SECONDS = (2, 6)  # shortest, longest; main() replaces this with NAUKRI_PAUSE_SECONDS from .env

ALLOWED_TYPES = {
    ".pdf": "application/pdf",
    ".doc": "application/msword",
    ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    ".rtf": "application/rtf",
}
MAX_BYTES = 2 * 1024 * 1024
IST = timezone(timedelta(hours=5, minutes=30))  # Naukri shows Indian dates; the server may be on UTC

log = logging.getLogger("naukri")


class UpdaterError(Exception):
    exit_code = 1


class SessionExpired(UpdaterError):
    exit_code = 2


class Blocked(UpdaterError):
    exit_code = 3


class LoginFailed(UpdaterError):
    exit_code = 4


def parse_range(name, text):
    """Read '2-6' as (2, 6), or a single number such as '5' as (5, 5)."""
    match = re.fullmatch(r"(\d+(?:\.\d+)?)(?:\s*-\s*(\d+(?:\.\d+)?))?", text)
    if match:
        low = float(match[1])
        high = float(match[2] or match[1])
        if low <= high <= 60:
            return low, high
    raise UpdaterError(f"Invalid {name}={text!r} in .env: use a range such as 2-6, from 0 up to 60.")


def load_config():
    """Read settings from .env; real environment variables take priority."""
    values = {**dotenv_values(ROOT / ".env", interpolate=False, encoding="utf-8-sig"), **os.environ}

    def setting(name, default=""):
        return (values.get(f"NAUKRI_{name}") or default).strip()

    email, password = setting("EMAIL"), setting("PASSWORD")
    if bool(email) != bool(password):
        raise UpdaterError("Set both NAUKRI_EMAIL and NAUKRI_PASSWORD in .env, or leave both empty.")
    resume = Path(setting("RESUME", "data/resume.pdf")).expanduser()
    return {
        "credentials": (email, password) if email else None,
        "resume": resume if resume.is_absolute() else ROOT / resume,
        "upload_name": setting("UPLOAD_NAME"),
        "ntfy_url": setting("NTFY_URL"),
        "start_delay": parse_range("NAUKRI_START_DELAY_MINUTES", setting("START_DELAY_MINUTES", "1-10")),
        "pause": parse_range("NAUKRI_PAUSE_SECONDS", setting("PAUSE_SECONDS", "2-6")),
    }


def validate_resume(path):
    if not path.is_file():
        raise UpdaterError(f"Resume not found: {path}")
    if path.suffix.lower() not in ALLOWED_TYPES:
        raise UpdaterError(f"Unsupported resume type {path.suffix!r}; use one of {sorted(ALLOWED_TYPES)}")
    if not 0 < path.stat().st_size <= MAX_BYTES:
        raise UpdaterError("Resume must be non-empty and at most 2 MB")


def resume_payload(path, upload_name=""):
    """Build the upload under its custom name, leaving the file on disk as it is."""
    name = upload_name or path.stem
    stem, dot, extension = name.rpartition(".")
    if dot + extension.lower() in ALLOWED_TYPES:
        name = stem
    if not name.strip(" .") or re.search(r'[<>:"/\\|?*\x00-\x1f]', name):
        raise UpdaterError(f"Invalid NAUKRI_UPLOAD_NAME {upload_name!r}: use a plain file name without \\ / : * ? \" < > |")
    suffix = path.suffix.lower()  # always the real type, whatever extension the custom name had
    return {"name": name + suffix, "mimeType": ALLOWED_TYPES[suffix], "buffer": path.read_bytes()}


def parse_date(text):
    """Read a date out of text such as 'Uploaded on Dec 14, 2026'."""
    if re.search(r"\btoday\b", text, re.I):
        return datetime.now(IST).date()
    match = re.search(r"\b([A-Za-z]{3})[a-z]*\.? (\d{1,2}),? (\d{4})\b", text)
    if not match:
        return None
    try:
        return datetime.strptime(" ".join(match.groups()), "%b %d %Y").date()
    except ValueError:
        return None


def read_upload_date(page):
    try:
        page.locator(UPLOAD_DATE).first.wait_for(state="attached", timeout=10_000)
    except PlaywrightTimeout:
        return None
    for text in page.locator(UPLOAD_DATE).all_inner_texts():
        found = parse_date(text)
        if found:
            return found
    return None


def launch(playwright, headless=False):
    log.info("Starting the browser")
    # Naukri answers headless browsers with 403, so a real window is used.
    # On a server that window lives on a virtual display provided by xvfb-run.
    if not headless and sys.platform.startswith("linux") and not (
        os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY")
    ):
        raise UpdaterError("No display found. Run it as: xvfb-run -a python naukri_updater.py ...")
    return playwright.chromium.launch(headless=headless)


def new_context(browser, use_session=True):
    return browser.new_context(
        storage_state=str(SESSION) if use_session else None,
        locale="en-IN",
        timezone_id="Asia/Kolkata",
        viewport={"width": 1366, "height": 768},
    )


def save_session(context):
    """Write atomically, so an interrupted run cannot corrupt the saved login."""
    DATA.mkdir(exist_ok=True)
    temp = SESSION.with_suffix(".tmp")
    temp.unlink(missing_ok=True)
    temp.touch(mode=0o600)
    context.storage_state(path=str(temp))
    os.replace(temp, SESSION)


def start_delay(minutes):
    seconds = random.uniform(*minutes) * 60
    log.info("Starting in %d min %d s (use --now to skip the wait)", *divmod(int(seconds), 60))
    time.sleep(seconds)


def pause(page):
    page.wait_for_timeout(random.uniform(*PAUSE_SECONDS) * 1000)


def visit(page, url):
    pause(page)
    log.info("Opening %s", url)
    try:
        response = page.goto(url, wait_until="domcontentloaded", timeout=60_000)
    except PlaywrightError as error:
        if re.search(r"ERR_(HTTP2_PROTOCOL_ERROR|CONNECTION_RESET)", str(error)):
            raise Blocked("Naukri closed the connection; it may be refusing this computer's IP address.") from None
        raise
    if response and response.status in (403, 429):
        raise Blocked(f"Naukri refused the request (HTTP {response.status}).")


def open_home(page, timeout=30):
    """Open the homepage and return whether we are logged in."""
    visit(page, HOME_URL)
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if page.locator(PROFILE_LINK).count():
            log.info("Already logged in")
            return True
        if page.locator(LOGIN_BUTTON).filter(visible=True).count():
            # The button could show briefly before a logged-in visitor is redirected.
            page.wait_for_timeout(3000)
            logged_in = page.locator(PROFILE_LINK).count() > 0
            log.info("Already logged in" if logged_in else "Not logged in")
            return logged_in
        page.wait_for_timeout(500)
    raise UpdaterError("The homepage opened but no login button was found; its layout may have changed.")


def open_profile(page):
    """Click through from the homepage to the profile page, where the resume is uploaded."""
    pause(page)
    log.info("Opening your profile")
    page.locator(PROFILE_LINK).filter(visible=True).first.click()
    wait_for_profile(page)


def reload_profile(page):
    visit(page, page.url.split("#")[0])
    wait_for_profile(page)


def wait_for_profile(page, timeout=45):
    """Wait for the upload control, or raise an error that says why it is unavailable."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        # An expired session is sent to the login page by script, after the page loads.
        if "/nlogin" in page.url:
            raise SessionExpired("The session has expired. Set NAUKRI_EMAIL and NAUKRI_PASSWORD in .env, or run 'login' again.")
        if page.locator("h1", has_text="Access Denied").count():
            raise Blocked("Naukri refused the profile page.")
        on_profile = "/profile" in page.url  # false until the click has taken effect
        if on_profile and (page.locator(FILE_INPUT).count() or page.locator(UPDATE_BUTTON).count()):
            return
        page.wait_for_timeout(500)
    raise UpdaterError("Profile page opened but no resume upload control was found; its layout may have changed.")


def log_in(page, credentials):
    """Submit the homepage login panel once. Never retries, so a wrong password cannot lock the account."""
    if not credentials:
        raise SessionExpired("Not logged in. Set NAUKRI_EMAIL and NAUKRI_PASSWORD in .env, or run 'login'.")
    log.info("Logging in with the email and password from .env")
    email, password = credentials
    try:
        pause(page)
        page.locator(LOGIN_BUTTON).click()
        pause(page)
        page.locator(LOGIN_EMAIL).fill(email)
        pause(page)
        page.locator(LOGIN_PASSWORD).fill(password)
        pause(page)
        page.locator(LOGIN_SUBMIT).click()
    except PlaywrightError:
        # Playwright's message can contain the typed password, so it must not reach the log.
        raise LoginFailed("Could not fill in the login form; its layout may have changed.") from None
    wait_for_login(page)
    save_session(page.context)  # now, so a failed upload does not cost another login


def wait_for_login(page, timeout=45):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        page.wait_for_timeout(500)
        if page.locator(CAPTCHA).filter(visible=True).count():
            raise LoginFailed("Naukri asked for a CAPTCHA. Run 'login' and complete it by hand.")
        if page.get_by_text(OTP_TEXT).filter(visible=True).count():
            raise LoginFailed("Naukri asked for an OTP. Run 'login' and enter it by hand.")
        if page.locator(PROFILE_LINK).count():
            return
        errors = page.locator(LOGIN_ERROR).filter(visible=True).all_inner_texts()
        if any(text.strip() for text in errors):
            log.error("Naukri said: %s", " ".join(" ".join(errors).split()))
            raise LoginFailed("Naukri rejected the login. Check email and password in .env.")
    raise LoginFailed("Login did not finish. Run 'login' and complete it by hand.")


def choose_file(page, resume):
    if page.locator(FILE_INPUT).count():
        page.locator(FILE_INPUT).first.set_input_files(resume)
        return
    with page.expect_file_chooser(timeout=15_000) as chooser:
        page.locator(UPDATE_BUTTON).first.click()
    chooser.value.set_files(resume)


def upload_resume(page, resume, confirm_timeout=30):
    open_profile(page)
    today = datetime.now(IST).date()
    before = read_upload_date(page)
    message = page.get_by_text(SUCCESS_TEXT)
    messages_before = message.count()

    log.info("Uploading %s (date on profile: %s)", resume["name"], before or "unknown")
    pause(page)
    choose_file(page, resume)
    log.info("Waiting for Naukri to confirm the upload")

    accepted = False
    deadline = time.monotonic() + confirm_timeout
    while time.monotonic() < deadline and not accepted:
        page.wait_for_timeout(500)
        accepted = message.count() > messages_before

    # Reload, so the date comes from Naukri and not from the page's own state.
    reload_profile(page)
    after = read_upload_date(page)
    return judge(before, after, accepted, today)


def judge(before, after, accepted, today):
    """Decide whether the upload worked; never report success without evidence."""
    if after and after < today:
        raise UpdaterError(f"Upload not confirmed: the profile still shows {after}.")
    if accepted:
        return f"Resume uploaded; profile shows {after or 'no readable date'}."
    # An unknown earlier date proves nothing: today's date may come from an earlier run today.
    if before and after and before != after:
        return f"Resume uploaded; profile date changed from {before} to {after}."
    raise UpdaterError("Upload not confirmed: no success message and no change in the upload date.")


def notify(url, text):
    if not url:
        return
    try:
        request = urllib.request.Request(url, data=text.encode(), headers={"Title": "Resume updater"})
        urllib.request.urlopen(request, timeout=15).close()
    except (OSError, ValueError) as error:
        log.warning("Could not send the notification: %s", error)


def save_screenshot(page):
    target = DATA / f"failure-{datetime.now(IST):%Y%m%d-%H%M%S}.png"
    try:
        page.screenshot(path=str(target))
        log.info("Screenshot: %s", target)
    except PlaywrightError as error:
        log.warning("Could not take a screenshot: %s", error)
    for old in sorted(DATA.glob("failure-*.png"))[:-5]:
        old.unlink()


def command_login():
    with sync_playwright() as playwright:
        browser = launch(playwright)
        context = new_context(browser, use_session=False)
        page = context.new_page()
        page.goto(HOME_URL, wait_until="domcontentloaded", timeout=60_000)
        input("Log in in the browser window (including any OTP), then press Enter here... ")
        if not open_home(page):
            raise LoginFailed("Naukri still shows you as logged out. Run 'login' again.")
        save_session(context)
        browser.close()
    return f"Session saved to {SESSION}. Treat this file like a password."


def command_with_session(action, credentials=None, headless=False):
    with sync_playwright() as playwright:
        browser = launch(playwright, headless)
        context = new_context(browser, use_session=SESSION.is_file())
        page = context.new_page()
        try:
            fresh_login = not open_home(page)
            if fresh_login:
                log_in(page, credentials)
            try:
                result = action(page)
            except SessionExpired:
                if fresh_login or not credentials:
                    raise
                # The homepage looked logged in but the profile disagreed: start clean, once.
                context.clear_cookies()
                open_home(page)
                log_in(page, credentials)
                result = action(page)
            save_session(context)  # keep any cookies Naukri renewed during this run
            return result
        except (UpdaterError, PlaywrightError):
            save_screenshot(page)
            raise
        finally:
            browser.close()


def check(page):
    open_profile(page)
    return f"Session works; profile shows {read_upload_date(page) or 'no readable date'}."


def setup_logging():
    DATA.mkdir(exist_ok=True)
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(message)s",
        handlers=[
            logging.StreamHandler(),
            RotatingFileHandler(DATA / "updater.log", maxBytes=500_000, backupCount=2, encoding="utf-8"),
        ],
    )


def main(argv=None):
    global PAUSE_SECONDS
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("command", choices=["login", "check", "update"])
    parser.add_argument("--now", action="store_true", help="update without the random wait at the start")
    args = parser.parse_args(argv)
    command = args.command
    setup_logging()
    config = {}
    try:
        config = load_config()
        PAUSE_SECONDS = config["pause"]
        if command == "login":
            result = command_login()
        elif command == "check":
            result = command_with_session(check, config["credentials"])
        else:
            validate_resume(config["resume"])
            resume = resume_payload(config["resume"], config["upload_name"])
            if not args.now:
                start_delay(config["start_delay"])
            result = command_with_session(lambda page: upload_resume(page, resume), config["credentials"])
        log.info(result)
        return 0
    except UpdaterError as error:
        log.error("%s", error)
        code, summary = error.exit_code, str(error)
    except PlaywrightError as error:
        log.error("Browser error: %s", error)
        code, summary = 1, "Browser error; see the log."
    if command == "update":
        notify(config.get("ntfy_url"), f"Resume update failed: {summary}")
    return code


if __name__ == "__main__":
    sys.exit(main())
