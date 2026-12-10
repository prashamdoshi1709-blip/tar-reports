"""Notifications through GitHub issues (GitHub emails the repository owner about new issues and comments).

The repository is public, so notifications carry only status, reason codes, ticker, date and hashes: never report
text, captions or source content. Uses the workflow's own GITHUB_TOKEN (permission issues: write); no extra secret.

  failure   opens "TAR generator: no report for <date>" (label tar-generator): ONE issue per day. Each alert records a
            fingerprint (package + generator version) in a hidden marker. While the issue is open, a run with an
            already-recorded fingerprint does nothing (no rebuild, no alert); a NEW package or a generator FIX gets one
            retry (at most MAX_RECOVERY a day). A failed retry adds one comment to the same issue, never a new issue.
  recovery  a retry that succeeds comments on the open issue; the owner closes it.
  success   one comment per day on the rolling issue "TAR generator: daily log", so every run leaves a trace.
"""
import json, os, re, urllib.request, urllib.error

API = "https://api.github.com"
LABEL = "tar-generator"
MAX_RECOVERY = 3
MARK = re.compile(r"<!-- tar-attempt: ([0-9a-f]{6,64}) -->")


def _req(method, path, body=None):
    tok, repo = os.environ.get("GITHUB_TOKEN"), os.environ.get("GITHUB_REPOSITORY")
    if not tok or not repo:
        return None
    req = urllib.request.Request(f"{API}/repos/{repo}{path}", method=method,
                                 data=json.dumps(body).encode() if body is not None else None,
                                 headers={"Authorization": f"Bearer {tok}", "Accept": "application/vnd.github+json",
                                          "User-Agent": "tar-generator", "X-GitHub-Api-Version": "2022-11-28"})
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            return json.loads(r.read() or b"null")
    except (urllib.error.URLError, ValueError) as e:
        print(f"::warning title=NOTIFY::GitHub API {method} {path} failed ({type(e).__name__})")
        return None


def _find(title):
    for st in ("open", "closed"):
        for i in _req("GET", f"/issues?labels={LABEL}&state={st}&per_page=100") or []:
            if i.get("title") == title and "pull_request" not in i:
                return i
    return None


def failure_title(d):
    return f"TAR generator: no report for {d.isoformat()}"


def failure_open(d):
    return failure_issue(d) is not None


def failure_issue(d):
    i = _find(failure_title(d))
    return i if i and i.get("state") == "open" else None


def attempts(issue):
    """Fingerprints already tried for this date: from the issue body and its comments."""
    seen = MARK.findall(issue.get("body") or "")
    for c in _req("GET", f"/issues/{issue['number']}/comments?per_page=100") or []:
        seen += MARK.findall(c.get("body") or "")
    return seen


def notify_recovered(d, line):
    i = failure_issue(d)
    if i:
        _req("POST", f"/issues/{i['number']}/comments", {"body": f"**Recovered:** {line}\n\nThe owner may close this issue."})


def notify_failure(d, code, msg, run_url, fp=None):
    mark = f"\n<!-- tar-attempt: {fp} -->" if fp else ""
    body = (f"**Date:** {d.isoformat()}\n**Reason:** `{code}`: {msg}\n**Run:** {run_url}\n\n"
            "Nothing was published for this date by the generator. While this issue is open, the same package with the same "
            f"generator version is not retried. A new or corrected source package, or a generator fix, is retried "
            f"automatically (at most {MAX_RECOVERY} times a day) before the start deadline. Closing this issue also allows a "
            f"retry.\n\n---\n_Automated message from tar_gen._{mark}")
    t = failure_title(d)
    i = _find(t)
    if i and i["state"] == "open":
        if fp and fp not in attempts(i):  # a recovery attempt (new package or fix) failed too: one comment, no new issue
            _req("POST", f"/issues/{i['number']}/comments", {"body": f"**Retry failed:** `{code}`: {msg}\n**Run:** {run_url}{mark}"})
        else:
            print("ALERT already open for this date: no second notification (one alert per day)")
        return
    elif i:  # the owner closed it to allow a retry, and the retry failed too: that is a new, deliberate alert
        _req("PATCH", f"/issues/{i['number']}", {"state": "open"})
        _req("POST", f"/issues/{i['number']}/comments", {"body": body})
    else:
        _req("POST", "/issues", {"title": t, "body": body, "labels": [LABEL]})


def notify_log(line):
    t = "TAR generator: daily log"
    i = _find(t)
    if not i:
        i = _req("POST", "/issues", {"title": t, "body": "One comment per generator outcome. No report content is posted here.",
                                      "labels": [LABEL]})
    elif i["state"] != "open":
        _req("PATCH", f"/issues/{i['number']}", {"state": "open"})
    if i:
        _req("POST", f"/issues/{i['number']}/comments", {"body": line})
