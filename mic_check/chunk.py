"""Pack complete sentences into stable TTS request sizes."""
import re

SENTENCE = re.compile(r"[^।?!\n]+(?:[।?!]+|(?=\n)|$)")

def chunk(text: str, target: int = 1800, hard: int = 3000) -> list[str]:
    sentences = [s.strip() for s in SENTENCE.findall(text) if s.strip()]
    result, buf = [], ""
    for sentence in sentences:
        # Overlong sentences are split only as a last resort, at clause punctuation/whitespace.
        pieces = [sentence]
        if len(sentence) > hard:
            pieces = re.split(r"(?<=[,;:])\s+|\s+", sentence)
        for part in pieces:
            if buf and len(buf) + len(part) + 1 > target:
                result.append(buf.strip())
                buf = ""
            buf = f"{buf} {part}".strip()
            if len(buf) >= hard:
                result.append(buf.strip())
                buf = ""
    if buf:
        result.append(buf.strip())
    return result
