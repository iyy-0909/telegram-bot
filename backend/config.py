# Provide TELEGRAM_API_ID and TELEGRAM_API_HASH in the backend environment.
import os

API_ID = int(os.environ.get("TELEGRAM_API_ID", "0") or 0)
API_HASH = os.environ.get("TELEGRAM_API_HASH", "")
SESSION_PATH = "data/sessions/local"
PROXY = None
CHANNEL_RULES = []
