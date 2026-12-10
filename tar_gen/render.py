"""Two-page TAR PDF and cover PNG from a validated report object.

Same engine and method as the original "TAR Renderer (Phase 3A)" tar_lib.py in Drive: WeasyPrint, the TAR base
stylesheet (810 x 1012.5 pt, Lora + Inter), inline-SVG bars that always start at zero, and a layout walk that measures
whether the body text runs into the source/footer block. The page structure follows the published reports
(masthead, meta line, headline, lede, KPI strip, chart or visual timeline, why the market reacted, what has changed;
page 2: what it means for the company, what the company does, monitor next, key risks, analyst view, sources and
method). Sections the source does not support are left out and the remaining ones share the page (spacing pass).
Sources, attribution, disclaimer and page furniture are fixed text, never AI-written.
"""
import html, os, re, tempfile

from .common import ASSETS, CREDIT_SOURCE, GenError, attribution_mode, long_date, research_attribution, run

TEAL, ORANGE, GREY, NAVY = "#2f6f6b", "#b5653a", "#b9c4c2", "#1b2733"
TONES = {"teal": "", "orange": " o", "navy": " n"}
MASTHEAD_TAG = "What happened. Why it matters. What comes next."
BASE_GAP, MAX_EXTRA_GAP = 4.0, 22.0   # pt above each section; the spacing pass adds at most MAX_EXTRA_GAP per section
MAX_BLANK_PT = 300                    # blank height (pt) above the source block allowed per page (about 30% of the body); worst real snapshot-only day after placement: 294


def e(s):
    return html.escape(s or "", quote=True)


def bars(rows, width=700, label_w=170, bar_h=22, gap=8):
    """tar_lib.bars, unchanged in behaviour: rows = [{label, values:[(value, colour, caption)]}]; bars start at zero."""
    mx = max(v for r in rows for v, _, _ in r["values"]) or 1
    plot = width - label_w - 150
    y, out = 4, []
    for r in rows:
        out.append(f'<text x="0" y="{y + bar_h * len(r["values"]) / 2 + 4}" font-size="14" font-weight="700" font-family="Lora,serif">{e(r["label"])}</text>')
        out.append(f'<line x1="{label_w}" x2="{label_w}" y1="{y}" y2="{y + (bar_h + 3) * len(r["values"])}" stroke="{NAVY}" stroke-width="1.5"/>')
        for v, col, cap in r["values"]:
            w = max(2, plot * v / mx)
            out.append(f'<rect x="{label_w}" y="{y}" width="{w:.1f}" height="{bar_h}" fill="{col}"/>')
            out.append(f'<text x="{label_w + w + 6:.1f}" y="{y + bar_h - 6}" font-size="11.5" font-weight="600">{e(cap)}</text>')
            y += bar_h + 3
        y += gap
    return f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{y}" viewBox="0 0 {width} {y}">' + "".join(out) + "</svg>"


def nobreak(s):
    """Headline: never break a line inside a hyphenated word ("$6.40-a-share"). Display only; checks use the text."""
    return re.sub(r"(?<=\w)-(?=\w)", "\u2011", e(s))


def kpi_class(v):
    n = len(v)
    return "" if n <= 7 else (" m" if n <= 10 else " s")


def source_lines(ident, rep):
    d = long_date(ident.date)
    p1 = (f"Sources: {ident.company} (ASX: {ident.ticker}) announcements and exchange price data, listed on page 2. "
          f"Share price moves are intraday figures, not closing prices. Company guidance and targets are expectations, not "
          f"results. {research_attribution()} The Announcement Room has not independently verified the figures.")
    p2 = (f"Sources: {ident.company} ASX announcements to {d} and exchange price data. {research_attribution()} "
          f"Views are general commentary on announced information. The Announcement Room has not independently verified the figures.")
    return p1, p2


def _sec(label, inner, cls=""):
    return f'<div class="sec{(" " + cls) if cls else ""}"><div class="label">{e(label)}</div>{inner}</div>'


def _numbered(items):
    return "".join(f'<p><span class="no">{i}</span>{e(x["body"])}</p>' for i, x in enumerate(items, 1))


def _timeline(items):
    cols = "".join(f'<div class="e"><div class="dot"></div><div class="dt">{e(x["head"])}</div><div class="tx">{e(x["body"])}</div></div>'
                   for x in items)
    return f'<div class="tl">{cols}</div>'


def build_html(rep, ident, gaps=(0, 0), split=1, count_only=False, unpair=False):
    tk, d = ident.ticker, long_date(ident.date)
    src1, src2 = source_lines(ident, rep)
    kpis = "".join(
        f'<div class="kpi"><div class="v{TONES.get(k["tone"], "")}{kpi_class(k["value"])}">{e(k["value"])}</div>'
        f'<div class="t">{e(k["label"])}</div><div class="s">{e(k["note"])}</div></div>' for k in rep["kpis"])
    c = rep.get("chart") or {}
    timeline_on_p1 = not (c.get("include") and c.get("bars")) and len(rep.get("context") or []) >= 2
    if c.get("include") and c.get("bars"):
        rows = [{"label": b["label"], "values": [(float(b["value"]), TEAL if i == len(c["bars"]) - 1 else GREY, b["display"])]}
                for i, b in enumerate(c["bars"])]
        visual = _sec(c["label"], bars(rows) + (f'<div class="chartnote">{e(c["note"])}</div>' if c.get("note") else ""))
    elif timeline_on_p1:
        visual = _sec(rep.get("context_label") or "How we got here", _timeline(rep["context"]))
    else:
        visual = ""
    why = _sec(rep.get("why_label") or "Why the market reacted", f'<div class="nl">{_numbered(rep["why"])}</div>') if rep.get("why") else ""
    facts = _sec(rep["facts_label"], f'<div class="panel facts nl">{_numbered(rep["facts"])}</div>') if rep.get("facts") else ""
    pair = (f'<div class="cols pair"><div>{why}</div><div>{facts}</div></div>' if why and facts and
            len(rep["why"]) + len(rep["facts"]) <= 6 else why + facts)

    said = ""
    if rep.get("said"):
        said = _sec(rep.get("said_label") or "What the company said", '<div class="said">' + "".join(
            f'<p><b>{e(x["head"])}.</b> {e(x["body"])}</p>' for x in rep["said"]) + "</div>")
    q = rep.get("quote")
    quote = (f'<div class="sec"><div class="quote"><p>“{e(q["text"].rstrip("."))}.”</p><div class="who">{e(q["who"])}</div></div></div>'
             if q else "")
    about = _sec("What the company does", f'<p class="para">{e(rep["about"])}</p>') if rep.get("about") else ""
    ctx = ""
    if rep.get("context") and not timeline_on_p1:
        items = [f"<p><b>{e(x['head'])}</b>{e(x['body'])}</p>" for x in rep["context"]]
        half = (len(items) + 1) // 2
        ctx = _sec(rep["context_label"], f'<div class="cols two"><div>{"".join(items[:half])}</div><div>{"".join(items[half:])}</div></div>')
    nxt = _sec(rep.get("next_label") or "What to monitor next", f'<div class="nl">{_numbered(rep["next"])}</div>') if rep.get("next") else ""
    watch = _sec(rep.get("watch_label") or "Key risks and uncertainties", "".join(
        f'<div class="item"><div class="n">{i}</div><div><h3>{e(x["head"])}</h3><p>{e(x["body"])}</p></div></div>'
        for i, x in enumerate(rep["watch"], 1)))
    take = (f'<div class="sec take"><div class="label">{e(rep.get("take_label") or "Analyst view")}</div><p>{e(rep["take"])}</p></div>'
            if rep.get("take") else "")
    method = ("Facts are drawn from the company's ASX announcements and exchange price data; the share price move is an "
              "intraday figure. The analysis distinguishes what the company has confirmed from what remains uncertain. "
              + research_attribution())
    srcs = _sec("Sources and method", (f'<p class="para"><b>Primary sources:</b> {e(rep["sources_note"])}</p>' if rep.get("sources_note") else "")
                + f'<p class="para small">{e(method)}</p>', "method")
    head = [why, facts] if unpair else [pair]  # unpaired, the reasons and the changes can sit on different pages
    flow = [b for b in head + [quote, said, ctx, nxt, watch, take] if b]
    if count_only:
        return len(flow)
    foot = (f'<div class="foot"><div class="l"><b>{e("General information only. Not financial advice.")}</b> The Announcement Room</div>'
            f'<div class="r">{e(tk)} · PAGE {{n}} OF 2</div></div>')
    style = f"<style>.p1 .sec{{margin-top:{gaps[0]:.1f}pt !important}} .p2 .sec{{margin-top:{gaps[1]:.1f}pt !important}}</style>"
    return f"""<!doctype html><html lang="en-AU"><head><meta charset="utf-8"><title>{e(rep['_clean_title'])}</title>{style}</head><body>
<div class="page p1"><div class="body">
<div class="topbar"><span>The Announcement Room</span><span>ASX: {e(tk)} &nbsp;|&nbsp; {e(d)}</span></div>
<div class="masthead"><div class="the">THE</div><div class="name">Announcement Room</div><div class="tag">{e(MASTHEAD_TAG)}</div></div>
<div class="meta">{e(ident.company)} (ASX: {e(tk)})<span class="d">{e(rep['topic'])}</span></div>
<h1>{nobreak(rep['headline'])}</h1>
<p class="lede">{e(rep['lede'])}</p>
{('<div class="kpis">' + kpis + '</div>') if kpis else ""}
{visual}
{"".join(flow[:split])}
</div>
<div class="src">{e(src1)}</div>{foot.replace('{n}', '1')}</div>
<div class="page p2"><div class="body">
<div class="runhead"><div class="l">{e(ident.company)}</div><div class="r">ASX: {e(tk)}<br>{e(d)}</div></div>
<h2 class="big">{e(rep.get('page2_title') or 'What it means')}</h2>
{about}{"".join(flow[split:])}{srcs}
</div>
<div class="src">{e(src2)}</div>{foot.replace('{n}', '2')}</div>
</body></html>"""


def _measure(doc):
    """tar_lib.build's layout walk: bottom of the body content vs top of the source block, per page (points)."""
    report = {"pages": len(doc.pages), "overflow": [], "clearance_pt": []}
    for i, page in enumerate(doc.pages, 1):
        foot_top, maxb = [None], [0]

        def walk(b, inside=False):
            el = getattr(b, "element", None)
            names = (el.get("class") or "").split() if el is not None else []
            if "src" in names and foot_top[0] is None:
                foot_top[0] = b.border_box_y()
            ins = inside or "body" in names
            if ins and "body" not in names and hasattr(b, "content_box_y") and isinstance(getattr(b, "height", None), (int, float)):
                maxb[0] = max(maxb[0], b.content_box_y() + b.height)
            for ch in getattr(b, "children", []) or []:
                walk(ch, ins)
        walk(page._page_box)
        ft = foot_top[0] or 0
        px_to_pt = 0.75  # WeasyPrint lays out in CSS px; 1px = 0.75pt
        if ft and maxb[0] > ft - 6:
            report["overflow"].append((i, round(maxb[0] * px_to_pt, 1), round(ft * px_to_pt, 1)))
        report["clearance_pt"].append(round((ft - maxb[0]) * px_to_pt, 1))
    return report


def _lay(rep, ident, css, fc, split, unpair=False):
    from weasyprint import HTML
    html_src = build_html(rep, ident, gaps=(BASE_GAP, BASE_GAP), split=split, unpair=unpair)
    doc = HTML(string=html_src, base_url=ASSETS).render(stylesheets=css, font_config=fc)
    layout = _measure(doc)
    if not layout["overflow"] and layout["pages"] == 2:
        # Spacing pass: share a short page's spare height between its sections (capped, so a thin page still shows
        # as thin and fails the fill check; text and figures never grow to fill space).
        p1, p2 = html_src.split('<div class="page p2">')
        n = [max(1, p1.count('class="sec')), max(1, p2.count('class="sec'))]
        gaps = tuple(BASE_GAP + max(0.0, min(MAX_EXTRA_GAP, (c - 24) / k)) for c, k in zip(layout["clearance_pt"], n))
        doc2 = HTML(string=build_html(rep, ident, gaps=gaps, split=split, unpair=unpair), base_url=ASSETS).render(stylesheets=css, font_config=fc)
        lay2 = _measure(doc2)
        if not lay2["overflow"] and lay2["pages"] == 2:
            return doc2, lay2
    return doc, layout


def render(rep, ident, out_pdf, out_png, clean_title):
    try:
        from weasyprint import HTML, CSS
        from weasyprint.text.fonts import FontConfiguration
    except ImportError as ex:  # pragma: no cover
        raise GenError("DEPENDENCY", f"WeasyPrint is not installed ({ex})")
    rep = dict(rep, _clean_title=clean_title)
    fc = FontConfiguration()  # required for the bundled @font-face fonts (Lora, Inter) to be used and embedded
    css = [CSS(filename=os.path.join(ASSETS, "tar_base.css"), font_config=fc)]
    best = None
    # Flexible layout: the sections after the figures flow in reading order (reasons and changes, management quote,
    # company points, how we got here, what to monitor, risks, analyst view); page 1 takes the first k of them and
    # page 2 the rest. Every split that keeps the risks and view on page 2 is tried and the one leaving the least blank
    # space on the fuller-blank page wins. Reading order never changes; nothing is added to fill space.
    options = [(u, k) for u in ((False, True) if rep.get("why") and rep.get("facts") else (False,))
               for k in range(0, max(1, build_html(rep, ident, count_only=True, unpair=u) - 1))]
    for unpair, k in options:  # the last two sections (normally risks and the analyst view) always stay on page 2
        doc, layout = _lay(rep, ident, css, fc, k, unpair)
        score = (bool(layout["overflow"]) or layout["pages"] != 2, max(layout["clearance_pt"] or [0]))
        if best is None or score < best[0]:
            best = (score, doc, layout)
    _, doc, layout = best
    doc.metadata.title = clean_title
    doc.metadata.authors = ["The Announcement Room"]
    doc.metadata.description = None
    doc.metadata.keywords = []
    doc.metadata.generator = "The Announcement Room"
    doc.write_pdf(out_pdf)
    with tempfile.TemporaryDirectory() as t:
        run("pdftoppm", "-r", "70", "-f", "1", "-l", "1", "-png", "-singlefile", out_pdf, os.path.join(t, "c"))
        os.replace(os.path.join(t, "c.png"), out_png)
    return layout


def visual_check(pdf, layout, max_blank_pt=MAX_BLANK_PT):
    """Automated visual check (replaces the manual look the routines used to do). Fails closed on: any page not
    exactly 2, body text running into the source/footer block, a page with a large blank area, missing TAR furniture,
    or any trace of the snapshot publisher's branding."""
    problems = []
    if layout["pages"] != 2:
        problems.append(f"{layout['pages']} pages, expected 2")
    for p, bottom, top in layout["overflow"]:
        problems.append(f"page {p} body text reaches {bottom}pt, source block starts at {top}pt (overflow)")
    for i, c in enumerate(layout["clearance_pt"], 1):
        if c > max_blank_pt:
            problems.append(f"page {i} has {c}pt of blank space above the sources (limit {max_blank_pt}pt)")
    txt = re.sub(r"\s+", "", run("pdftotext", "-layout", pdf, "-").stdout).lower()  # letter-spaced labels: compare without spaces
    for must in ("ANNOUNCEMENT ROOM", "Key risks and uncertainties", "Sources and method",
                 "General information only. Not financial advice."):
        if re.sub(r"\s+", "", must).lower() not in txt:
            problems.append(f"rendered PDF text lacks {must!r}")
    credit = re.sub(r"\s+", "", CREDIT_SOURCE).lower()
    if attribution_mode() == "named" and credit not in txt:
        problems.append(f"rendered PDF text lacks the source credit {CREDIT_SOURCE!r} (attribution: named)")
    if "vitti" in txt.replace(credit, ""):
        problems.append("rendered PDF text carries third-party branding; public reports carry TAR branding only")
    return problems
