"""Settings, read from the environment or .env (see .env.example)."""
import os
from dotenv import load_dotenv

load_dotenv()
DEFAULTS = {
    "OLLAMA_BASE_URL": "http://localhost:11434",
    "OPENAI_BASE_URL": "https://api.openai.com/v1",
    "OPENAI_API_KEY": "", "OPENAI_MODEL": "", "SEARCH_API_KEY": "",
    "GENAI_MODE": "hosted", "GENAI_DB": "data/chat.db", "SANDBOX_MEMORY": "256m",
}


def get(name: str) -> str:
    return os.getenv(name) or DEFAULTS[name]
