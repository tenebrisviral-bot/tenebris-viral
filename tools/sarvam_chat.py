"""Smoke test: one Sarvam chat completion. Key comes from the environment only."""
import os, sys
from dotenv import load_dotenv
from sarvamai import SarvamAI

load_dotenv()  # reads .env if present; real environment variables win
key = os.environ.get("SARVAM_API_KEY")
if not key:
    sys.exit("SARVAM_API_KEY is not set (put it in .env or the environment).")

client = SarvamAI(api_subscription_key=key)
response = client.chat.completions_v2(
    model="sarvam-105b",
    messages=[{"role": "user", "content": "বাংলায় এক বাক্যে বলো: আজ আকাশ কেমন?"}],
    max_tokens=1024,
)
print(response.choices[0].message.content)
