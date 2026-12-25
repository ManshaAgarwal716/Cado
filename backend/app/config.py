import os
from dotenv import load_dotenv

load_dotenv()

MODEL = os.getenv("OPENAI_MODEL", "gpt-4.1-mini")


def api_key() -> str | None:
    return os.getenv("OPENAI_API_KEY")
