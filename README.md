# Naukri resume updater

Re-uploads your resume to your own Naukri.com profile on a schedule. It reuses a
saved session and, when that expires, logs in with the email and password in
`.env`. If Naukri asks for an OTP or CAPTCHA it stops and reports it.

## Windows (development)

```powershell
python -m venv .venv
.venv\Scripts\pip install -r requirements-dev.txt
.venv\Scripts\playwright install chromium
copy .env.example .env

.venv\Scripts\python naukri_updater.py update --now
.venv\Scripts\python -m pytest                  # uses a local fake page, not Naukri
```

Fill in `NAUKRI_EMAIL` and `NAUKRI_PASSWORD` in `.env`, or leave both empty and run
`naukri_updater.py login` to log in by hand. The password is stored as plain text.

`update` waits a random 1-10 minutes before it starts; `--now` skips that wait.
Change `NAUKRI_START_DELAY_MINUTES` and `NAUKRI_PAUSE_SECONDS` in `.env` to adjust the waits.

Put your resume at `data/resume.pdf`, or set another path in `.env`.
Set `NAUKRI_UPLOAD_NAME` there to choose the file name recruiters see.

## Linux server

See [DEPLOYMENT.md](DEPLOYMENT.md) for installing it and scheduling it with cron.

## When it fails

Details are in `data/updater.log`, with a screenshot in `data/failure-*.png`.

| Exit code | Meaning | What to do |
|---|---|---|
| 1 | Upload not confirmed, or another error | Look at the screenshot; the selectors at the top of `naukri_updater.py` may need changing |
| 2 | Session missing or expired | Set `NAUKRI_EMAIL` and `NAUKRI_PASSWORD`, or run `login` on Windows and copy `session.json` over |
| 3 | Naukri refused the request | Remove the cron lines; the server's IP address may be blocked |
| 4 | Automatic login refused (wrong password, OTP or CAPTCHA) | Fix `.env`, or run `login` on Windows and copy `session.json` over |

`data/` holds your login session, resume and screenshots. `.env` holds your password.
Keep both private and out of Git.
Check Naukri's terms on automated access before you schedule this.
