# SAIM SCRIPT HOST

Telegram bot for accepting and managing Python (.py), JavaScript (.js), and ZIP project uploads.

## Included in this first version
- Telegram user onboarding
- `.py`, `.js`, `.zip` uploads
- 20 MB upload cap
- Basic ZIP path/symlink/file-count/expanded-size checks
- SQLite project and user records
- Admin approval/rejection
- Project list and basic statistics

## Important limitation
This version stores and reviews project files. It DOES NOT execute uploaded scripts.
Do not add direct `exec`, `eval`, `subprocess`, or shell execution of user uploads to the bot process.
A public hosting service needs a separately isolated sandbox runner with CPU, RAM, disk,
network, time, and process limits, plus abuse monitoring. Free providers may sleep or
delete ephemeral storage; 24/7 uptime and persistent storage are not guaranteed.

## Setup
1. Create a Telegram bot with BotFather and copy its token.
2. Find your numeric Telegram user ID and use it as the admin ID.
3. Install Python 3.10+.
4. Install dependencies: `pip install -r requirements.txt`
5. Set environment variables:
   - `BOT_TOKEN` = your bot token
   - `ADMIN_IDS` = your numeric Telegram ID (multiple IDs comma-separated)
   - Optional `DATA_DIR` = persistent data directory
6. Run: `python main.py`

Never share your bot token or commit it to a public GitHub repository.
For hosting, choose a provider that supports persistent storage and long-running polling,
or use webhooks with a public HTTPS endpoint.
