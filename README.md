# SAIM SCRIPT HOST

Telegram bot for accepting and managing Python (.py), JavaScript (.js), and ZIP project uploads.

## Deploy on EthioDeploy

Set these Environment Variables:
- `BOT_TOKEN`: Telegram bot token from BotFather
- `ADMIN_IDS`: numeric Telegram user ID (comma-separated for multiple admins)
- Optional `DATA_DIR`: persistent storage directory

Start command: `python main.py`

The app starts a small HTTP health server on `0.0.0.0:$PORT` and runs Telegram polling alongside it. Health endpoints: `/` and `/health`.

## Features
- User onboarding and help
- .py, .js, .zip uploads (20 MB maximum)
- ZIP path traversal, symlink, file-count and expanded-size checks
- SQLite user/project records
- Admin approve/reject callbacks
- User project list and admin statistics

## Important safety limitation
This version stores and reviews uploaded files. It **does not execute uploaded scripts**. Do not add direct `exec`, `eval`, `subprocess`, or shell execution of user uploads to the Telegram bot process. A public hosting service needs a separately isolated sandbox runner with strict CPU, RAM, disk, network, time, and process limits, plus abuse monitoring.

Never share your bot token or commit it to a public GitHub repository. Use persistent storage if the provider offers it; otherwise local SQLite and uploaded files may be lost on redeploy/restart.
