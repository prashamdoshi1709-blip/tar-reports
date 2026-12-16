"""MODE B: deterministic report writer. No AI, no API, no network, no cost; nothing leaves the GitHub runner.

It turns the verified source package (the Daily Mover snapshot plus the company's own ASX announcement of the day) into a
two-page report in The Announcement Room's own voice and branding. Public text never names the snapshot's publisher;
facts are attributed to the company's ASX announcements, and the source block states that parts of the analysis are
adapted from third-party research (common.research_attribution(), named or generic per config), so third-party work is never presented as TAR's own.

Flexible structure: every section is optional except the minimum a report needs (headline, a reason for the move or a
change, one risk, and enough points in total). Figure tiles, the share move, a chart and a timeline are all optional. What the source does not
contain is left out; nothing is invented to fill a template. The renderer then lays out whatever sections exist.

  page 1  headline, lede, KPI tiles, chart (when the source has a clean series) or a visual timeline,
          "Why the market reacted" (drivers), "What has changed" (confirmed changes)
  page 2  "What it means for <company>": what the company does (when a profile exists), how we got here (when the
          timeline was not drawn on page 1), what to monitor next (forward-looking items), key risks, analyst view,
          sources and method

Writing rules applied deterministically to every sentence (tar_gen.checks enforces them again): no contractions,
"$801 million" rather than "$801m", no clock times, no "Possible driver 1" headings, Australian spelling (hunspell en-AU).
"""
import json, os, re

from .announce import key_points as ann_points, quote as ann_quote
from .common import ASSETS, GenError, long_date, norm_space
from .dailymover import parse, sentence_case

SUFFIXES = (" Group Limited", " Holdings Limited", " Limited", " Ltd", " Group", " Holdings", " Corporation", " Inc", " plc", " NL")
CLOCK = re.compile(r"\s*·?\s*\bAS AT\b\s*\d{1,2}:\d{2}|,?\s*\b\d{1,2}[:.]\d{2}\s?(?:am|pm|a\.m\.|p\.m\.)|\s*\b\d{1,2}:\d{2}(?!\d)(?:\s?(?:am|pm))?", re.I)
PROFILES = os.path.join(ASSETS, "company_profiles.json")

CONTRACTIONS = [(r"\bcan['’]t\b", "cannot"), (r"\bwon['’]t\b", "will not"), (r"\bshan['’]t\b", "shall not"),
                (r"\b(\w+)n['’]t\b", r"\1 not"), (r"\bit['’]s\b", "it is"), (r"\bthat['’]s\b", "that is"),
                (r"\bthere['’]s\b", "there is"), (r"\bwhat['’]s\b", "what is"), (r"\b(we|they|you)['’]re\b", r"\1 are"),
                (r"\b(I|we|they|you)['’]ve\b", r"\1 have"), (r"\b(I|we|they|you|it)['’]ll\b", r"\1 will")]
MONEY = [(re.compile(r"(\$\s?\d[\d,]*(?:\.\d+)?)\s?(?:m|mn|M|MN)\b"), r"\1 million"),
         (re.compile(r"(\$\s?\d[\d,]*(?:\.\d+)?)\s?(?:bn|Bn|BN|b|B)\b"), r"\1 billion")]
ABBREV = [(r"\bavg\.?\s", "an average of "), (r"\bapprox\.?\s", "approximately "), (r"~\s?", "about "),
          (r"(\d)\s?/\s?share\b", r"\1 a share"), (r"\bvs\.?\s", "versus "), (r"\bqtr\b", "quarter"), (r"\bQtr\b", "Quarter"),
          (r"\bexchange feed\b", "exchange price data")]
FORWARD = re.compile(r"\b(still to|yet to|to be|pending|targeted|targets?\b(?! of)|expected|due\b|will\b|next\b|upcoming|awaiting|"
                     r"planned|scheduled|until|to (?:exit|enter|begin|start|complete|lodge|release|report|hold|commence|close|"
                     r"settle|vote|decide|announce|finali[sz]e)\b)", re.I)
TOPICS = [("Corporate control", r"\b(takeover|share raid|raid|scheme|bid|stake|substantial hold|control|merger proposal)\b"),
          ("Capital raising", r"\b(placement|capital raising|raise[sd]?|entitlement|SPP|share purchase plan|convertible)\b"),
          ("Financial results", r"\b(results?|profit|revenue|EBITDA|EBIT|NPAT|earnings|half[- ]year|full[- ]year|dividend)\b"),
          ("Guidance update", r"\bguidance\b"),
          ("Acquisition", r"\b(acquisition|acquire[sd]?|merger)\b"),
          ("Project update", r"\b(PFS|DFS|feasibility|resource|reserve|drilling|production|ore|mine|project)\b"),
          ("Leadership change", r"\b(appoint\w*|CEO|chief executive|resign\w*|managing director|chair)\b"),
          ("Contract update", r"\b(contract|agreement|offtake|partnership)\b")]
PROMO = re.compile(r"\b(most|leading|world[- ]class|best|premier|innovative|unique|unrivalled|pre-eminent|largest|fastest)\b", re.I)


def short_name(company):
    s = company
    for _ in range(3):
        for suf in SUFFIXES:
            if s.endswith(suf) and len(s) > len(suf) + 2:
                s = s[: -len(suf)]
    return s.strip()


def lower_first(s):
    """Lower-case the first letter only when the first word is an ordinary dictionary word (never a name or acronym)."""
    from .spell import known
    s = s.strip()
    first = re.match(r"[A-Za-z]+", s)
    if not first or len(s) < 2 or not s[1:2].islower():
        return s
    nxt = re.match(r"[A-Za-z]+\s+([A-Za-z])", s)
    if nxt and nxt.group(1).isupper():  # "Superior Proposal", "Women's Health": a multi-word name stays as written
        return s
    return s[:1].lower() + s[1:] if known(first.group(0).lower()) else s


def and_list(items):
    items = [i for i in items if i]
    if not items:
        return ""
    return items[0] if len(items) == 1 else ", ".join(items[:-1]) + " and " + items[-1]


def full_stop(s):
    s = s.strip().rstrip(";,")
    return s if s.endswith((".", "?", "!", "…")) else s + "."


def _num(s):
    m = re.search(r"\d[\d,]*(?:\.\d+)?", s)
    return float(m.group(0).replace(",", "")) if m else None


# A plural owner directly before the noun it owns needs an apostrophe (shorthand headings in the source drop it).
POSSESSIVE = re.compile(r"\b(parties|shareholders|holders|investors|lenders|directors|bidders|creditors|customers)"
                        r" (engagement|interest|intentions|approval|support|views|vote|rights|terms|demands)\b", re.I)


def prose(s):
    """House style for one sentence of source text: no clock times or contractions, money in words, no shorthand."""
    s = CLOCK.sub("", norm_space(s))
    for pat, rep in CONTRACTIONS:
        s = re.sub(pat, rep, s, flags=re.I)
    for rx, rep in MONEY:
        s = rx.sub(rep, s)
    for pat, rep in ABBREV:
        s = re.sub(pat, rep, s)
    # Expand duration shorthand without changing the numeric value or financial period.
    s = re.sub(r"(?<=\d)-mths?\b", "-month", s, flags=re.I)
    s = re.sub(r"\bmths\b", "months", s, flags=re.I)
    s = re.sub(r"\bmth\b", "month", s, flags=re.I)
    s = POSSESSIVE.sub(r"\1' \2", s)  # "Other parties engagement" -> "Other parties' engagement"
    s = re.sub(r"\s+", " ", s).strip()
    return s[:1].upper() + s[1:] if s else s


def topic_of(dm):
    text = " ".join([dm.get("headline") or ""] + dm["drivers"][:2])
    for name, rx in TOPICS:
        if re.search(rx, text, re.I):
            return name
    return "Market update"


def profile_for(ticker, support, short):
    """What the company does: an owner-reviewed one-liner (assets/company_profiles.json) or, failing that, the first
    plain sentence of the 'About <company>' paragraph of the day's ASX announcement. Promotional sentences are skipped."""
    try:
        p = (json.load(open(PROFILES, encoding="utf-8")).get("profiles") or {}).get(ticker)
        if p:
            return full_stop(p)
    except (OSError, ValueError):
        pass
    for _, text in support or []:
        m = re.search(r"About\s+" + re.escape(short) + r"\s*\n(.{40,900}?)(?:\n\s*\n|$)", text, re.S)
        if not m:
            continue
        for sent in re.split(r"(?<=[.])\s+", norm_space(m.group(1))):
            if 50 <= len(sent) <= 230 and not PROMO.search(sent) and not re.match(r"(We|Our)\b", sent):
                return full_stop(sent)
    return ""


def required(dm):
    """The minimum substantive content a report needs. Everything else is optional and left out when absent."""
    pts = len(dm["drivers"]) + len(dm["changes"]) + len(dm["risks"])
    missing = [k for k, ok in (("headline", dm["headline"]),
                               ("a reason for the move or a change it brings", dm["drivers"] or dm["changes"]),
                               ("at least one key risk", len(dm["risks"]) >= 1),
                               ("at least four analytical points in total", pts >= 4)) if not ok]
    return missing


def compose(ident, dm, level=1, drop=frozenset()):
    tk, d = ident.ticker, long_date(ident.date)
    short = short_name(ident.company)
    # The share move is optional: announcement-led days may carry no price move, and then no move is stated.
    has_move = bool(dm["kpis"]) and dm["kpis"][0]["label"].upper().startswith("SHARE MOVE")
    move_k = dm["kpis"][0] if has_move else {"value": "", "label": ""}
    move = move_k["value"].replace("−", "-")
    up = not move.startswith("-")
    pct = move.lstrip("+-")
    pm = re.search(r"\$\s?\d[\d.,]*", move_k["label"])
    price = pm.group(0).replace(" ", "") if pm else None
    verb = "rose" if up else "fell"
    at_price = f" to {price}" if price else ""
    topic = topic_of(dm)

    head = norm_space(dm["headline"])
    title = None
    for sep in (" as ", " after ", " on ", " despite "):
        if sep in head:
            cand = f"{short}: {head.split(sep, 1)[1].strip()}"
            if len(cand) <= 54:
                title = cand
                break
    if not title:
        title = f"{short}: Shares {'Up' if up else 'Down'} {pct} in Morning Trade" if has_move else f"{short}: {topic_of(dm)}"
    if len(title) > 54:
        title = f"{tk}: Shares {'Up' if up else 'Down'} {pct} in Morning Trade" if has_move else f"{tk}: {topic_of(dm)}"[:54]

    def keep(sec, items):
        return [x for i, x in enumerate(items) if f"{sec}[{i}]" not in drop]

    kpis = ([{"value": move, "label": "Share move", "note": f"Intraday{', ' + price if price else ''}; not a closing price",
              "tone": "orange"}] if has_move else [])
    for i, k in list(enumerate(dm["kpis"]))[1 if has_move else 0:4]:
        lab = prose(sentence_case(k["label"]))
        lab = re.sub(r"^(.*?)\s+(?:at|as at)\s+(\d{1,2} [A-Z][a-z]{2} \d{4})$", r"\1", lab)  # the date goes to the note
        dated = re.search(r"(\d{1,2} [A-Z][a-z]{2} \d{4})$", prose(sentence_case(k["label"])))
        if len(k["value"]) <= 12 and len(lab) <= 30 and f"kpis[{i}]" not in drop:
            kpis.append({"value": k["value"], "label": lab, "note": f"At {dated.group(1)}" if dated else "As disclosed",
                         "tone": "teal" if len(kpis) == int(has_move) else "navy"})

    chart = {"include": False, "label": "", "note": "", "bars": []}
    c = dm.get("chart")
    if c and level == 1 and "chart" not in drop:
        bars = [{"label": cat, "value": _num(v), "display": f"{prose(v)} {cat}"} for cat, v in c["points"] if _num(v) is not None]
        if 2 <= len(bars) <= 6:
            chart = {"include": True, "label": c["title"], "note": prose(c["footnote"].rstrip("…").strip()), "bars": bars}

    n_list = {1: 5, 2: 4, 3: 3}[level]
    changes_all = [prose(t) for t in dm["changes"]]
    nxt_items = [t for t in changes_all if FORWARD.search(t)]
    now_items = [t for t in changes_all if t not in nxt_items]
    if not now_items:  # every change is forward-looking: the first one still describes what has changed
        now_items, nxt_items = nxt_items[:1], nxt_items[1:]
    facts = [{"head": f"{i}.", "body": full_stop(t)} for i, t in enumerate(now_items[:n_list], 1)]
    nexts = [{"head": "", "body": full_stop(t)} for t in nxt_items[:3]]
    timeline = [{"head": e["date"], "body": full_stop(prose(e["text"]))} for e in dm["timeline"]
                if len(e["text"]) >= 24][-{1: 5, 2: 4, 3: 3}[level]:]
    drivers = [{"head": f"{i}.", "body": full_stop(prose(t))} for i, t in enumerate(dm["drivers"][:3], 1)]
    risks = [{"head": prose(r["head"]), "body": full_stop(prose(r["text"]))} for r in dm["risks"][:4 if level == 1 else 3]]
    view = full_stop(prose(dm["view"])) if dm.get("view") else ""
    # Do not repeat an ambiguous claim of a negative refining margin when the disclosed
    # GRM tile remains positive. Report the distinct earnings loss and margin facts instead.
    if re.search(r"\bmargins? turned (?:sharply )?negative\b", view, re.I) and any(
            re.search(r"\bGRM\b", k["label"], re.I) and (_num(k["value"]) or 0) > 0
            and not re.search(r"[-−]\s*(?:[A-Z]{0,3}\$)?\s*\d", k["value"])
            for k in dm["kpis"]):
        view = ""
    support = getattr(ident, "support", None) or []
    about = profile_for(tk, support, short) if level < 3 else ""
    said, q = [], None
    for _, text in support[:1]:  # the day's main announcement only
        said = [{"head": lab, "body": body} for lab, body in ann_points(text, limit={1: 4, 2: 3, 3: 2}[level]) if body]
        q = ann_quote(text) if level < 3 else None
    lead = drivers[0]["body"] if drivers else facts[0]["body"] if facts else said[0]["body"]
    opening = (f"shares {verb} {pct} in morning trade{at_price}. {lead}" if has_move else
               f"{lead}")

    sections = ["Why the market reacted" if drivers else None, "What has changed" if facts else None,
                f"What {short} said" if said or q else None,
                "How we got here" if timeline else None, "What to monitor next" if nexts else None,
                "Key risks and uncertainties", "Analyst view" if view else None]
    rep = {
        "title": title, "headline": head, "topic": topic,
        "lede": f"{ident.company} {opening}" if has_move else f"{ident.company}: {lead}",
        "kpis": kpis, "chart": chart,
        "why_label": "Why the market reacted", "why": keep("why", drivers),
        "facts_label": "What has changed", "facts": keep("facts", facts),
        "context_label": "How we got here", "context": keep("context", timeline),
        "next_label": "What to monitor next", "next": keep("next", nexts),
        "watch_label": "Key risks and uncertainties", "watch": keep("watch", risks),
        "said_label": f"What {short} said", "said": keep("said", said),
        "quote": q if q and "quote" not in drop else None,
        "page2_title": f"What it means for {short}",
        "about": about,
        "take_label": "Analyst view", "take": view,
        "sources_note": full_stop(prose(dm["source"])) if dm.get("source") else "",
        "caption": {
            "intro": f"{short} {opening}" if has_move else f"{short}: {lead}",
            "context": (f"Why it matters: {lower_first(view)}" if view else
                        ("Also driving the move: " + lower_first(drivers[1]["body"]) if len(drivers) > 1 else
                         f"The report sets out what has changed for {short} and what comes next.")),
            "key_points": [prose(f"{k['label']}: {k['value']}") for k in kpis[int(has_move):]] + [x["body"].rstrip(".") for x in facts[:2]],
            "looking_ahead": "What to watch: " + and_list([lower_first(r["head"]) for r in risks[:3]]) + ".",
            "we_look_at": [s for s in sections if s][:5],
            "hashtags": [re.sub(r"[^A-Za-z0-9]", "", short)],
        },
    }
    kp = [p for p in rep["caption"]["key_points"] if len(p) <= 170]
    # Without figure tiles the key points come from the source's own statements (more changes, then other reasons).
    for extra in [x["body"].rstrip(".") for x in facts[2:] + drivers[1:] + nexts + said]:
        if len(kp) >= 3:
            break
        if len(extra) <= 170 and extra not in kp:
            kp.append(extra)
    rep["caption"]["key_points"] = kp[:5]
    return rep


class TemplateWriter:
    """Same interface as the AI writers (start/complete). `mode` is recorded in the handoff."""
    mode = "B-template"

    def __init__(self, ident, pdf_path):
        self.ident = ident
        self.dm = parse(pdf_path, ident.company)
        self.usage = []
        self.calls = 0
        missing = required(self.dm)
        if missing:
            found = {k: len(self.dm[k]) for k in ("kpis", "drivers", "changes", "timeline", "risks")}
            raise GenError("INSUFFICIENT_SOURCE", "the source lacks the minimum a report needs: " + ", ".join(missing)
                           + " (sections read: " + ", ".join(f"{k} {v}" for k, v in found.items()) + ")")

    def start(self, ident):
        return []

    def complete(self, messages):
        self.calls += 1
        drop = set()
        for m in messages:
            if m.get("role") == "user" and isinstance(m.get("content"), str):
                for sec, idx in re.findall(r"\b(facts|context|why|watch|next|said|kpis)\[(\d+)\]", m["content"]):
                    drop.add(f"{sec}[{idx}]")
                if "chart" in m["content"]:
                    drop.add("chart")
                if "quote" in m["content"]:
                    drop.add("quote")
        rep = compose(self.ident, self.dm, level=min(self.calls, 3), drop=frozenset(drop))
        return rep, "template"
