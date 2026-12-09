import json
import os
import random
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

BOT_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN")
CHAT_ID = os.getenv("TELEGRAM_CHAT_ID")
EVENT_NAME = os.getenv("GITHUB_EVENT_NAME", "local")
MIN_MC = float(os.getenv("MIN_MC", 15000))
MAX_MC = float(os.getenv("MAX_MC", 150000))
MIN_VOL_5M = float(os.getenv("MIN_VOL_5M", 3000))
MIN_BUYS_5M = int(os.getenv("MIN_BUYS_5M", 15))

STATE_FILE = Path("seen.json")
MAX_SEEN_HISTORY = 500
WIB = timezone(timedelta(hours=7))


def create_http_session() -> requests.Session:
    session = requests.Session()
    retry = Retry(
        total=3,
        connect=3,
        read=3,
        backoff_factor=1.5,
        status_forcelist=[429, 500, 502, 503, 504],
        allowed_methods=["GET", "POST"],
    )
    adapter = HTTPAdapter(max_retries=retry)
    session.mount("https://", adapter)
    session.mount("http://", adapter)
    return session


HTTP = create_http_session()


def load_state() -> dict:
    default_state = {
        "mints": [],
        "last_start_date": "",
        "enabled": True,
        "last_update_id": 0,
    }
    if not STATE_FILE.exists():
        return default_state
    try:
        data = json.loads(STATE_FILE.read_text(encoding="utf-8"))
        if isinstance(data, list):
            default_state["mints"] = data
            return default_state
        if isinstance(data, dict):
            return {
                "mints": data.get("mints", []),
                "last_start_date": data.get("last_start_date", ""),
                "enabled": data.get("enabled", True),
                "last_update_id": int(data.get("last_update_id", 0)),
            }
    except Exception:
        pass
    return default_state


def save_state(state: dict) -> None:
    state["mints"] = state["mints"][-MAX_SEEN_HISTORY:]
    STATE_FILE.write_text(json.dumps(state, indent=2), encoding="utf-8")


def send_telegram(text: str) -> None:
    url = f"https://api.telegram.org/bot{BOT_TOKEN}/sendMessage"
    payload = {
        "chat_id": CHAT_ID,
        "text": text,
        "parse_mode": "HTML",
        "disable_web_page_preview": True,
    }
    for attempt in range(1, 4):
        try:
            resp = HTTP.post(url, json=payload, timeout=15)
            if resp.status_code == 200:
                return
            print(f"[Telegram Error] Attempt {attempt} HTTP {resp.status_code}: {resp.text}")
        except requests.RequestException as exc:
            print(f"[Telegram Network Error] Attempt {attempt}: {exc}")
        if attempt < 3:
            time.sleep(2 * attempt)


def process_telegram_commands(state: dict) -> None:
    """Check incoming Telegram commands (/start, /stop, /status) from the owner chat."""
    url = f"https://api.telegram.org/bot{BOT_TOKEN}/getUpdates"
    params = {"timeout": 0}
    last_id = state.get("last_update_id", 0)
    if last_id > 0:
        params["offset"] = last_id + 1

    try:
        resp = HTTP.get(url, params=params, timeout=15)
        if resp.status_code != 200:
            print(f"[Telegram getUpdates Error] HTTP {resp.status_code}")
            return
        updates = resp.json().get("result", [])
    except requests.RequestException as exc:
        print(f"[Telegram getUpdates Network Error] {exc}")
        return

    for upd in updates:
        upd_id = upd.get("update_id", 0)
        if upd_id > state.get("last_update_id", 0):
            state["last_update_id"] = upd_id

        msg = upd.get("message") or upd.get("channel_post") or {}
        chat_id = str(msg.get("chat", {}).get("id", ""))
        text = (msg.get("text") or "").strip().lower()

        # Only accept commands from the configured owner CHAT_ID
        if chat_id != str(CHAT_ID) or not text.startswith("/"):
            continue

        cmd = text.split()[0].split("@")[0]
        if cmd in ("/start", "/on", "/resume", "/active"):
            state["enabled"] = True
            send_telegram(
                "✅ <b>VeloScan AKTIF</b>\n"
                "Bot kembali berjalan sesuai jadwal normal (<b>20:00–23:55 WIB</b>)."
            )
        elif cmd in ("/stop", "/off", "/pause"):
            state["enabled"] = False
            send_telegram(
                "⏸️ <b>VeloScan NONAKTIF (Paused)</b>\n"
                "Screener dijeda. Kirim <code>/start</code> atau <code>/on</code> kapan saja untuk mengaktifkan lagi."
            )
        elif cmd == "/status":
            status_label = "🟢 AKTIF" if state.get("enabled", True) else "⏸️ NONAKTIF (Paused)"
            send_telegram(
                f"📊 <b>Status VeloScan:</b> {status_label}\n"
                f"Jadwal: <code>20:00–23:55 WIB</code> (tiap 5 menit)\n"
                f"Filter MC: <code>${MIN_MC:,.0f}–${MAX_MC:,.0f}</code>\n"
                f"Perintah: <code>/start</code> | <code>/stop</code> | <code>/status</code>"
            )


def format_compact_usd(value: float) -> str:
    if value >= 1_000_000:
        return f"${value / 1_000_000:.2f}M"
    if value >= 1_000:
        return f"${value / 1_000:.1f}K"
    return f"${value:,.0f}"


def build_callout_copy(symbol: str, mc: float, vol5m: float, buys: int, sells: int) -> str:
    mc_str = format_compact_usd(mc)
    vol_str = format_compact_usd(vol5m)
    templates = [
        (
            f"Spotted clean flow on ${symbol} around {mc_str} MC. "
            f"5m buys outpacing sells ({buys} vs {sells}) with {vol_str} vol—chart looks steady here, worth keeping on radar. NFA"
        ),
        (
            f"Early momentum picking up on ${symbol} at {mc_str} MC. "
            f"Solid 5m buy pressure ({vol_str} vol, {buys} buys) and healthy tx flow. Watching how this plays out from here. DYOR"
        ),
        (
            f"Nice orderflow building on ${symbol} (~{mc_str} MC). "
            f"{buys} buys in the last 5m with {vol_str} vol—looks like decent early positioning if momentum holds. NFA"
        ),
    ]
    return random.choice(templates)


def build_x_post_copy(symbol: str, mint: str, mc: float, vol5m: float, buys: int, sells: int) -> str:
    mc_str = format_compact_usd(mc)
    vol_str = format_compact_usd(vol5m)
    templates = [
        (
            f"Spotted clean flow on #{symbol} (Solana) around {mc_str} MC.\n\n"
            f"5m buys outpacing sells ({buys} vs {sells}) with {vol_str} vol — chart looks steady here. NFA\n\n"
            f"CA: {mint}\n"
            f"https://pump.fun/coin/{mint}"
        ),
        (
            f"Early momentum picking up on #{symbol} (Solana) at {mc_str} MC.\n\n"
            f"Solid 5m buy pressure ({vol_str} vol, {buys} buys) and healthy tx flow. Watching how this plays out. DYOR\n\n"
            f"CA: {mint}\n"
            f"https://pump.fun/coin/{mint}"
        ),
        (
            f"Nice orderflow building on #{symbol} (Solana) around {mc_str} MC.\n\n"
            f"{buys} buys in the last 5m with {vol_str} vol — worth keeping on radar if momentum holds. NFA\n\n"
            f"CA: {mint}\n"
            f"https://pump.fun/coin/{mint}"
        ),
    ]
    return random.choice(templates)


def notify_startup_if_needed(state: dict) -> None:
    now_wib = datetime.now(WIB)
    today_str = now_wib.strftime("%Y-%m-%d")
    time_str = now_wib.strftime("%H:%M WIB")

    if EVENT_NAME == "workflow_dispatch":
        send_telegram(
            f"🧪 <b>VeloScan Manual Run Started</b> ({time_str})\n"
            f"Sistem aktif & siap menerima data. Filter MC: <code>${MIN_MC:,.0f}–${MAX_MC:,.0f}</code>"
        )
        state["last_start_date"] = today_str
    elif state.get("last_start_date") != today_str:
        send_telegram(
            f"🚀 <b>VeloScan Scanning Begin</b> ({time_str})\n"
            f"Sesi malam aktif! Sistem siap memantau token Solana/Pump.fun."
        )
        state["last_start_date"] = today_str


def scan_once() -> None:
    state = load_state()
    process_telegram_commands(state)

    if not state.get("enabled", True):
        print("Screener is currently PAUSED via Telegram command (/stop). Skipping scan.")
        save_state(state)
        return

    notify_startup_if_needed(state)

    seen_list: list[str] = state["mints"]
    seen_set = set(seen_list)

    resp = HTTP.get("https://api.dexscreener.com/token-profiles/latest/v1", timeout=15)
    if resp.status_code != 200:
        err_msg = f"[DexScreener Profiles Error] HTTP {resp.status_code}"
        print(err_msg)
        send_telegram(f"⚠️ <b>VeloScan System Warning:</b>\n<code>{err_msg}</code>")
        save_state(state)
        return

    solana_mints = [
        item["tokenAddress"]
        for item in resp.json()
        if item.get("chainId") == "solana" and item.get("tokenAddress") not in seen_set
    ]
    if not solana_mints:
        print("No new Solana token profiles found.")
        if EVENT_NAME == "workflow_dispatch":
            send_telegram("ℹ️ <b>Manual Scan Selesai:</b> Belum ada token baru yang lolos filter.")
        save_state(state)
        return

    batch = ",".join(solana_mints[:30])
    pair_resp = HTTP.get(f"https://api.dexscreener.com/tokens/v1/solana/{batch}", timeout=15)
    if pair_resp.status_code != 200:
        err_msg = f"[DexScreener Tokens Error] HTTP {pair_resp.status_code}"
        print(err_msg)
        send_telegram(f"⚠️ <b>VeloScan System Warning:</b>\n<code>{err_msg}</code>")
        save_state(state)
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
            callout_copy = build_callout_copy(symbol, mc, vol5m, buys, sells)
            x_post_copy = build_x_post_copy(symbol, mint, mc, vol5m, buys, sells)

            msg = (
                f"🟢 <b>SIGNAL: ${symbol}</b> ({name})\n"
                f"MC: <code>${mc:,.0f}</code> | Vol 5m: <code>${vol5m:,.0f}</code>\n"
                f"5m Txns: <b>{buys} Buys</b> / {sells} Sells\n"
                f"CA: <code>{mint}</code>\n"
                f"🔗 <a href='https://pump.fun/coin/{mint}'>Buka di Pump.fun</a> | "
                f"<a href='https://dexscreener.com/solana/{mint}'>Chart</a>\n\n"
                f"📋 <b>Copas Pump.fun:</b>\n"
                f"<pre>{callout_copy}</pre>\n\n"
                f"🐦 <b>Copas X (Twitter):</b>\n"
                f"<pre>{x_post_copy}</pre>"
            )
            print(f"[MATCH] ${symbol} | MC=${mc:,.0f} | {buys}B/{sells}S")
            send_telegram(msg)

    save_state(state)
    print(f"Scan complete. Checked: {len(solana_mints[:30])}, Matches sent: {matches}")
    if EVENT_NAME == "workflow_dispatch" and matches == 0:
        send_telegram(
            f"ℹ️ <b>Manual Scan Selesai:</b> {len(solana_mints[:30])} token dicek, belum ada yang lolos filter."
        )


if __name__ == "__main__":
    if not BOT_TOKEN or not CHAT_ID:
        raise SystemExit("Missing TELEGRAM_BOT_TOKEN or TELEGRAM_CHAT_ID environment variable.")
    try:
        scan_once()
    except Exception as exc:
        err = f"🔴 <b>VeloScan System Error:</b>\n<code>{type(exc).__name__}: {exc}</code>"
        print(err)
        try:
            send_telegram(err)
        except Exception as tg_exc:
            print(f"Failed to send error alert to Telegram: {tg_exc}")
        raise
