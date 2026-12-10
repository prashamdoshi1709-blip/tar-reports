"""Deterministic extraction from the company's own ASX announcement of the day (primary source). No AI, no network.

  quote(text)        the first direct quote from a named spokesperson ("<Name> said: “...”"), returned verbatim with
                     the speaker so the report can attribute it; quotes with contractions or clock times are skipped
                     (they would have to be altered to meet the house style, and a quote is never altered).
  key_points(text)   the announcement's own "Key points" / "Highlights" bullets as (label, first sentence) pairs,
                     used in "What the company said" and always attributed to the company.

Anything that cannot be read with confidence is left out; the report then simply has fewer company points.
"""
import re

BULLET = "•▪●‣◦"
CONTRACTION = re.compile(r"\b\w+n['’]t\b|\b(?:it|that|there|what|we|they|you|I)['’](?:s|re|ve|ll|d)\b", re.I)
CLOCK = re.compile(r"\b\d{1,2}:\d{2}(?!\d)|\b\d{1,2}\.\d{2}\s?(?:am|pm)\b", re.I)  # "A$12.25" is not a time
SAID = re.compile(r"((?:[A-Z][\w.'’-]*[ \t]){1,7}?)(?:said|says|commented|stated)[:,]?\s*[“\"](.{40,420}?)[”\"]", re.S)
HEADS = re.compile(r"^(Key points|Highlights|Key highlights|Summary)\s*:?\s*$", re.I)


def _norm(s):
    return re.sub(r"\s+", " ", s.replace(" ", " ")).strip()


def quote(text):
    t = re.sub(r"[ \t\u00a0]+", " ", text)          # keep line breaks so a speaker's name never spans two lines
    for m in SAID.finditer(t):
        who, q = m.group(1).strip(), " ".join(m.group(2).split())
        if CONTRACTION.search(q) or CLOCK.search(q) or len(who.split()) < 2:
            continue
        return {"who": who, "text": q if q.endswith((".", "!", "?")) else q + "."}
    return None


def key_points(text, limit=4):
    lines = text.splitlines()
    start = next((i for i, l in enumerate(lines) if HEADS.match(l.strip())), None)
    if start is None:
        return []
    items, cur, col = [], None, None
    for l in lines[start + 1:]:
        if not l.strip():
            continue
        s = l.lstrip()
        ind = len(l) - len(s)
        if s[:1] in BULLET:
            if cur:
                items.append(cur)
            cur, col = s[1:].strip(), ind
        elif cur is not None and ind > col:
            cur += " " + s.strip()
        else:
            break
    if cur:
        items.append(cur)
    out = []
    for it in items:
        it = _norm(it)
        m = re.match(r"(.{6,90}?):\s+(.+)", it)
        if not m:
            continue
        label, body = m.group(1).strip(), m.group(2).strip()
        first = re.split(r"(?<=[a-z0-9%)])\.\s+(?=[A-Z])", body)[0].rstrip(".")
        if len(first) > 260 or CONTRACTION.search(label + " " + first) or CLOCK.search(first):
            first = ""
        first = first[:1].upper() + first[1:]
        out.append((label, (first + ".") if first else ""))
        if len(out) >= limit:
            break
    return out
