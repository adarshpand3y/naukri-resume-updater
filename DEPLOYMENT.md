# Deployment guide

Installs the updater on a Linux server and runs it every day at 08:50 and 14:00 India time.

**You need**
- Ubuntu 22.04+ or Debian 12+, with about 1 GB of RAM and 2 GB of free disk space
- SSH access as root or as a user who can use `sudo`. Use the same user for every step
- The updater already working on your Windows PC

Replace `USER`, `SERVER` and `YOUR_RESUME.pdf` in the commands below.

## 1. Copy the files (on Windows)

In PowerShell, from the project folder:

```powershell
ssh USER@SERVER "mkdir -p naukri-updater/data"
scp -r naukri_updater.py requirements.txt .env.example .env deploy USER@SERVER:naukri-updater/
scp data/session.json data/YOUR_RESUME.pdf USER@SERVER:naukri-updater/data/
```

- Do not copy `.venv`. The Windows one does not work on Linux; the installer makes a new one.
- `.env` holds your password and `session.json` your login. Only copy them to a server you trust.

## 2. Install (on the server)

```bash
ssh USER@SERVER
cd ~/naukri-updater
bash deploy/install.sh
```

This installs Python packages, Chromium, a virtual display (Xvfb) and cron. At the end it
prints the cron lines for step 5; keep them.

## 3. Check the settings

```bash
nano .env
```

`NAUKRI_RESUME` must be a path on the server, for example `data/YOUR_RESUME.pdf`. A Windows
path such as `C:\...` will not work.

## 4. Test it

```bash
bash deploy/run.sh check           # is the login accepted from this server?
bash deploy/run.sh update --now    # one real upload, without the random wait
```

Continue only when the second command ends with `Resume uploaded`. If it does not, see
[Problems](#problems).

## 5. Schedule it for 08:50 and 14:00 every day

```bash
crontab -e
```

Add the two lines the installer printed, then save. On a server set to UTC, which most are,
they are:

```cron
20 3 * * * bash /home/USER/naukri-updater/deploy/run.sh > /home/USER/naukri-updater/data/cron.log 2>&1
30 8 * * * bash /home/USER/naukri-updater/deploy/run.sh > /home/USER/naukri-updater/data/cron.log 2>&1
```

Cron uses the server's timezone, and 08:50 and 14:00 in India are 03:20 and 08:30 UTC.
Check yours with `timedatectl`. If the server is already set to `Asia/Kolkata`, the lines
start with `50 8` and `0 14`. If its timezone has daylight saving, the runs move by an hour when the clocks change.

Confirm that they were saved:

```bash
crontab -l
```

**The uploads do not start at exactly those times.** The script first waits
`NAUKRI_START_DELAY_MINUTES` from `.env`. With `1-10`, they start between 08:51 and 09:00,
and between 14:01 and 14:10. Set it to `0` to start on time.

To run on weekdays only, change the last `*` of the five to `1-5` on both lines.

## 6. Check it the next day

```bash
tail -n 20 ~/naukri-updater/data/updater.log
```

You should see `Resume uploaded` with that day's date. For an alert on your phone when an
update fails, set `NAUKRI_NTFY_URL` in `.env`.

## Everyday tasks

| Task | How |
|---|---|
| Change your resume | Copy the new file into `data/`, and update `NAUKRI_RESUME` if its name changed |
| Change the time | `crontab -e` |
| Pause the schedule | `crontab -e`, and put `#` at the start of each line |
| Update the code | Copy `naukri_updater.py`, `requirements.txt` and `deploy` again, then run `bash deploy/install.sh`. It keeps `.env` and `data/` |
| Remove it | `bash deploy/uninstall.sh`, as the user who installed it. It asks before deleting your login, resume and logs |

## Problems

Look in `data/updater.log` first, then `data/cron.log`, which holds the output of the latest
scheduled run. Failed browser runs also leave a screenshot. To view one, run this on Windows:

```powershell
scp "USER@SERVER:naukri-updater/data/failure-*.png" .
```

| What you see | What to do |
|---|---|
| `Naukri refused the request` or `Naukri closed the connection` | Naukri is blocking the server's IP address. Remove the cron lines and run the updater from a computer at home |
| `asked for an OTP` or `asked for a CAPTCHA` | Run `naukri_updater.py login` on Windows, then copy `data/session.json` to the server again |
| `Naukri rejected the login` | Correct the email and password in `.env` soon; every scheduled run tries them once |
| `Resume not found` | Correct `NAUKRI_RESUME` in `.env` |
| `Upload not confirmed` | Look at the screenshot and at your Naukri profile; the page layout may have changed |
| Nothing new in either log | Run `crontab -l` and `systemctl status cron`, and check the server's time with `timedatectl` |
| `\r: command not found` | The script was saved with Windows line endings. Run `sed -i 's/\r$//' deploy/*.sh` |

## If you used the earlier systemd timer

Remove it, or the updater will run more often than you planned:

```bash
sudo systemctl disable --now naukri-updater.timer
sudo rm /etc/systemd/system/naukri-updater.{service,timer}
sudo systemctl daemon-reload
```
