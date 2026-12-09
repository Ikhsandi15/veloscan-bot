# Pump Callout Screener (GitHub Actions)

Free Solana/Pump.fun token momentum screener that runs automatically via GitHub Actions every evening (**20:00–23:55 WIB**) and sends alerts to Telegram.

## Setup

1. Push this folder to a GitHub repository (Public or Private).
2. Go to **Settings → Secrets and variables → Actions → New repository secret**.
3. Add two secrets:
   - `TELEGRAM_BOT_TOKEN`: Token from `@BotFather`
   - `TELEGRAM_CHAT_ID`: Your Telegram user/channel ID
4. Go to the **Actions** tab and click **Run workflow** on `Pump Callout Screener` to test immediately.
