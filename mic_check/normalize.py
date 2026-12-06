"""Normalize narration text without changing ordinary prose."""
import re

try:
    from indic_num2words import num2words
except ImportError:  # Numbers are left intact when the optional converter is unavailable.
    num2words = None

MARKDOWN = re.compile(r"(?m)^\s*```.*?$|[*_#`>]+", re.MULTILINE)
CURRENCY = re.compile(r"₹\s*([\d,]+(?:\.\d+)?)")
PERCENT = re.compile(r"([\d,]+(?:\.\d+)?)\s*%")
NUMBER = re.compile(r"\b\d[\d,]*(?:\.\d+)?\b")
HINGLISH = {"phone": "फ़ोन", "mobile": "मोबाइल", "internet": "इंटरनेट", "online": "ऑनलाइन", "website": "वेबसाइट"}

def _number(value: str) -> str:
    if not num2words:
        return value
    raw = value.replace(",", "")
    if "." in raw:
        whole, fraction = raw.split(".", 1)
        return f"{num2words(int(whole), lang='hi')} दशमलव {' '.join(num2words(int(d), lang='hi') for d in fraction)}"
    return num2words(int(raw), lang="hi")

def normalize(text: str, language: str = "hi", hinglish: bool = True) -> str:
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    text = re.sub(r"```[^\n]*\n.*?```", " ", text, flags=re.S)
    text = MARKDOWN.sub("", text)
    # The production script uses square-bracket director cues. Gemini 3.8 TTS
    # expects English angle-bracket inline tags in the transcript; convert only
    # the supported cues so they are performed instead of read aloud.
    cues = {
        "pause": "<short pause>",
        "whisper": "<whispers>",
        "gasp": "<gasp>",
        "chuckle": "<chuckle>",
        "sigh": "<sigh>",
    }
    text = re.sub(
        r"\[(pause|whisper|gasp|chuckle|sigh)\]",
        lambda match: cues[match.group(1).lower()],
        text,
        flags=re.I,
    )
    text = CURRENCY.sub(lambda m: f"{_number(m.group(1))} रुपये", text)
    text = PERCENT.sub(lambda m: f"{_number(m.group(1))} प्रतिशत", text)
    if language == "hi":
        text = NUMBER.sub(lambda m: _number(m.group()), text)
    text = text.replace("&", " और ").replace("/", " या ")
    if hinglish and language == "hi":
        for word, replacement in HINGLISH.items():
            text = re.sub(rf"\b{word}\b", replacement, text, flags=re.I)
    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()
