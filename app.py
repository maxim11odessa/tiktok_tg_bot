import os, json
from datetime import datetime
import pytz
from flask import Flask, request, jsonify
from dotenv import load_dotenv
import requests

# Google Sheets
import gspread
from google.oauth2.service_account import Credentials

load_dotenv()

BOT_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN")
MANAGER_URL = os.getenv("MANAGER_URL")
CHANNEL_URL = os.getenv("CHANNEL_URL")
TZ = pytz.timezone(os.getenv("TZ", "Europe/Kyiv"))

SPREADSHEET_URL = os.getenv("SPREADSHEET_URL")
WORKSHEET_TITLE = os.getenv("WORKSHEET_TITLE", "Leads")
SA_FILE = os.getenv("GOOGLE_SERVICE_ACCOUNT_FILE")  # /etc/secrets/service_account.json на Render

TELEGRAM_API = f"https://api.telegram.org/bot{BOT_TOKEN}"

app = Flask(__name__)

# --- Google Sheets helpers ---
_gs_ws = None
_seen_ids = set()

def gs_ws():
    global _gs_ws, _seen_ids
    if _gs_ws is not None:
        return _gs_ws
    scopes = ["https://www.googleapis.com/auth/spreadsheets", "https://www.googleapis.com/auth/drive"]
    creds = Credentials.from_service_account_file(SA_FILE, scopes=scopes)
    gc = gspread.authorize(creds)
    sh = gc.open_by_url(SPREADSHEET_URL)
    try:
        ws = sh.worksheet(WORKSHEET_TITLE)
    except gspread.WorksheetNotFound:
        ws = sh.add_worksheet(title=WORKSHEET_TITLE, rows=2000, cols=10)
    headers = ["Date", "Username", "UserID", "Source", "Status", "ProfileLink"]
    existing = ws.row_values(1)
    if not existing:
        ws.append_row(headers, value_input_option="USER_ENTERED")
    else:
        for i, h in enumerate(headers, start=1):
            if len(existing) < i or existing[i-1] != h:
                ws.update_cell(1, i, h)
    # load seen user_ids
    try:
        col = ws.col_values(3)  # UserID
        _seen_ids = set(col[1:]) if len(col) > 1 else set()
    except Exception:
        _seen_ids = set()
    _gs_ws = ws
    return ws

def append_lead(username, user_id, source):
    ws = gs_ws()
    user_id_str = str(user_id)
    status = "Repeat" if user_id_str in _seen_ids else "New"
    if status == "New":
        _seen_ids.add(user_id_str)
    now = datetime.now(TZ).strftime("%Y-%m-%d %H:%M:%S")
    ws.append_row([
        now,
        f"@{username}" if username else "",
        user_id_str,
        source or "unknown",
        status,
        f"https://t.me/{username}" if username else ""
    ], value_input_option="USER_ENTERED")
    return status

# --- Telegram helpers ---
def send_message(chat_id, text, reply_markup=None):
    data = {"chat_id": chat_id, "text": text, "disable_web_page_preview": True}
    if reply_markup:
        data["reply_markup"] = json.dumps(reply_markup, ensure_ascii=False)
    requests.post(f"{TELEGRAM_API}/sendMessage", data=data, timeout=10)

def parse_start_payload(text: str) -> str:
    if not text:
        return "unknown"
    parts = text.strip().split(" ", 1)
    if len(parts) == 2 and parts[0].lower() == "/start":
        return parts[1].strip()
    return "unknown"

# --- Routes ---
@app.route("/", methods=["GET"])
def health():
    return "OK", 200

@app.route("/webhook", methods=["POST"])
def webhook():
    try:
        update = request.get_json(force=True, silent=True) or {}
        message = update.get("message") or update.get("edited_message")
        if not message:
            return jsonify({"ok": True})

        chat_id = message["chat"]["id"]
        user = message.get("from", {})
        username = user.get("username", "")
        text = message.get("text", "")

        if text and text.startswith("/start"):
            source = parse_start_payload(text)
            append_lead(username, user.get("id"), source)

            keyboard = {
                "inline_keyboard": [
                    [{"text": "Написати менеджеру", "url": os.getenv("MANAGER_URL")}],
                    [{"text": "Наш Telegram-канал", "url": os.getenv("CHANNEL_URL")}]
                ]
            }
            reply = (
                "Привіт! 👋\n\n"
                "Дякуємо за перехід. Натисніть кнопку нижче, щоб одразу написати менеджеру — "
                "ми допоможемо з реєстрацією на платформі та підкажемо подальші кроки."
            )
            send_message(chat_id, reply, reply_markup=keyboard)

        return jsonify({"ok": True})
    except Exception as e:
        # вернем ошибку в ответ (видно в логах Render)
        return jsonify({"ok": False, "error": str(e)}), 200

# Render запускает через: gunicorn app:app
