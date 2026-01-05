import re

CTRL_RE = re.compile(r"[\x00-\x08\x0B\x0C\x0E-\x1F\x7F-\x9F]")

def sanitize_text(text: str) -> str:
    if text is None:
        return ""
    return CTRL_RE.sub(" ", str(text))


def sanitize_tsv_field(text: str) -> str:
    return sanitize_text(text).replace("\t", " ").replace("\n", " ").strip()
