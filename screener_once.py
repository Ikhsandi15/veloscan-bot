import json
import os
from pathlib import Path
import requests

BOT_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN")
CHAT_ID = os.getenv("TELEGRAM_CHAT_ID")
MIN_MC = float(os.getenv("MIN_MC", 15000))
MAX_MC = float(os.getenv("MAX_MC", 150000))
MIN_VOL_5M = float(os.getenv("MIN_VOL_5M", 3000))
MIN_BUYS_5M = int(os.getenv("MIN_BUYS_5M", 15))

SEEN_FILE = Path("seen.json")
MAX_SEEN_HISTORY = 500


def load_seen() -> list[str]:
    if not SEEN_FILE.exists():
        return []
    try:
        data = json.loads(SEEN_FILE.read_text(encoding="utf-8"))
        return data if isinstance(data, list) else []
    except Exception:
        return []


def save_seen(seen_list: list[str]) -> None:
    trimmed = seen_list[-MAX_SEEN_HISTORY:]
    SEEN_FILE.write_text(json.dumps(trimmed, indent=2), encoding="utf-8")


def send_telegram(text: str) -> None:
    url = f"https://api.telegram.org/bot{BOT_TOKEN}/sendMessage"
    resp = requests.post(
        url,
        json={
            "chat_id": CHAT_ID,
            "text": text,
            "parse_mode": "HTML",
            "disable_web_page_preview": True,
        },
        timeout=10,
    )
    if resp.status_code != 200:
        print(f"[Telegram Error] {resp.status_code}: {resp.text}")


def scan_once() -> None:
    seen_list = load_seen()
    seen_set = set(seen_list)

    resp = requests.get("https://api.dexscreener.com/token-profiles/latest/v1", timeout=10)
    if resp.status_code != 200:
        print(f"[DexScreener Profiles Error] {resp.status_code}")
        return

    solana_mints = [
        item["tokenAddress"]
        for item in resp.json()
        if item.get("chainId") == "solana" and item.get("tokenAddress") not in seen_set
    ]
    if not solana_mints:
        print("No new Solana token profiles found.")
        return

    batch = ",".join(solana_mints[:30])
    pair_resp = requests.get(f"https://api.dexscreener.com/tokens/v1/solana/{batch}", timeout=10)
    if pair_resp.status_code != 200:
        print(f"[DexScreener Tokens Error] {pair_resp.status_code}")
        return

    matches = 0
    for pair in pair_resp.json():
        mint = pair.get("baseToken", {}).get("address")
        if not mint or mint in seen_set:
            continue

        mc = float(pair.get("marketCap") or 0)
        tx5m = pair.get("txns", {}).get("m5", {})
        buys = int(tx5m.get("buys", 0))
        sells = int(tx5m.get("sells", 0))
        vol5m = float(pair.get("volume", {}).get("m5", 0))

        if MIN_MC <= mc <= MAX_MC and buys >= MIN_BUYS_5M and buys > sells * 1.5 and vol5m >= MIN_VOL_5M:
            seen_set.add(mint)
            seen_list.append(mint)
            matches += 1

            symbol = pair.get("baseToken", {}).get("symbol", "UNKNOWN")
            name = pair.get("baseToken", {}).get("name", "")
            msg = (
                f"🟢 <b>SIGNAL: ${symbol}</b> ({name})\n"
                f"MC: <code>${mc:,.0f}</code> | Vol 5m: <code>${vol5m:,.0f}</code>\n"
                f"5m Txns: <b>{buys} Buys</b> / {sells} Sells\n"
                f"CA: <code>{mint}</code>\n"
                f"🔗 <a href='https://pump.fun/coin/{mint}'>Buka di Pump.fun</a> | "
                f"<a href='https://dexscreener.com/solana/{mint}'>Chart</a>"
            )
            print(f"[MATCH] ${symbol} | MC=${mc:,.0f} | {buys}B/{sells}S")
            send_telegram(msg)

    save_seen(seen_list)
    print(f"Scan complete. Matches sent: {matches}")


if __name__ == "__main__":
    if not BOT_TOKEN or not CHAT_ID:
        raise SystemExit("Missing TELEGRAM_BOT_TOKEN or TELEGRAM_CHAT_ID environment variable.")
    scan_once()
