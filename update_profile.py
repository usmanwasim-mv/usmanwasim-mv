"""Draws the GitHub profile card: dark_mode.svg and light_mode.svg.

    python update_profile.py           redraw, using the numbers saved in stats.json
    python update_profile.py --fetch   get fresh numbers from GitHub first
                                       (needs a GitHub token in the ACCESS_TOKEN setting)

Your words live in profile.json and your picture in ascii_art.txt.
A GitHub Action runs this every day, so the numbers and the uptime stay current.
No extra packages needed.
"""
import argparse
import datetime as dt
import json
import os
import re
import sys
import time
import urllib.error
import urllib.request
from html import escape

HERE = os.path.dirname(os.path.abspath(__file__))
API = "https://api.github.com"

# Layout, in Consolas 16px: one character is 8.8 px wide, one line is 20 px tall.
CHAR_W, LINE_H = 8.8, 20
ART_X, TOP, GAP = 15, 30, 35     # the text column starts GAP px after the picture
WIDTH = 58                      # characters in each line of the right-hand column
HALF = 30                       # the stats lines split into two halves: 30 | 25

# GitHub's own colours, so the card blends into the profile page.
THEMES = {
    "dark_mode.svg": dict(bg="#161b22", text="#c9d1d9", key="#ffa657", value="#a5d6ff",
                          cc="#616e7f", add="#3fb950", rem="#f85149"),
    "light_mode.svg": dict(bg="#f6f8fa", text="#24292f", key="#953800", value="#0a3069",
                           cc="#c2cfde", add="#1a7f37", rem="#cf222e"),
}


# ---------------------------------------------------------------- the numbers

def call(path, token, body=None):
    req = urllib.request.Request(
        path if path.startswith("http") else API + path,
        data=json.dumps(body).encode() if body else None,
        headers={"Authorization": f"bearer {token}", "Accept": "application/vnd.github+json",
                 "User-Agent": "profile-card"})
    with urllib.request.urlopen(req, timeout=60) as r:
        return r.status, r.headers, r.read()


def graphql(query, token, **variables):
    _, _, raw = call("/graphql", token, {"query": query, "variables": variables})
    data = json.loads(raw)
    if data.get("errors"):
        raise RuntimeError(data["errors"][0]["message"])
    return data["data"]["viewer"]


REPOS_Q = """query($after: String) { viewer { login followers { totalCount }
  repositories(first: 100, after: $after, ownerAffiliations: [OWNER, COLLABORATOR, ORGANIZATION_MEMBER]) {
    totalCount pageInfo { hasNextPage endCursor } nodes { nameWithOwner stargazerCount owner { login } } } } }"""

CONTRIB_Q = """query($after: String) { viewer {
  repositoriesContributedTo(first: 100, after: $after, includeUserRepositories: true,
                            contributionTypes: [COMMIT, PULL_REQUEST, REPOSITORY, PULL_REQUEST_REVIEW]) {
    totalCount pageInfo { hasNextPage endCursor } nodes { nameWithOwner } } } }"""


def all_pages(query, field, token):
    after, nodes, first = None, [], None
    while True:
        viewer = graphql(query, token, after=after)
        part = viewer[field]
        first = first or viewer
        nodes += part["nodes"]
        if not part["pageInfo"]["hasNextPage"]:
            return first, part["totalCount"], nodes
        after = part["pageInfo"]["endCursor"]


def commit_count(repo, login, token):
    """Commits on the repo's main branch written by you (counted, not downloaded)."""
    try:
        _, headers, raw = call(f"/repos/{repo}/commits?author={login}&per_page=1", token)
    except urllib.error.HTTPError as e:
        if e.code == 409:          # empty repository
            return 0
        raise
    last = re.search(r'[?&]page=(\d+)>; rel="last"', headers.get("Link") or "")
    return int(last.group(1)) if last else len(json.loads(raw))


def lines_changed(repo, login, token):
    """Lines you added and removed in the repo. GitHub builds these on request, so wait a little."""
    for _ in range(10):
        status, _, raw = call(f"/repos/{repo}/stats/contributors", token)
        if status == 200:
            for person in json.loads(raw) or []:
                if (person.get("author") or {}).get("login", "").lower() == login.lower():
                    return sum(w["a"] for w in person["weeks"]), sum(w["d"] for w in person["weeks"])
            return 0, 0
        if status == 204:
            return 0, 0
        time.sleep(3)              # 202: still being counted
    print(f"  {repo}: line counts not ready yet, skipped this time")
    return 0, 0


def fetch(token):
    viewer, total, repos = all_pages(REPOS_Q, "repositories", token)
    login = viewer["login"]
    _, contributed, contrib_nodes = all_pages(CONTRIB_Q, "repositoriesContributedTo", token)
    names = sorted({r["nameWithOwner"] for r in repos} | {r["nameWithOwner"] for r in contrib_nodes})

    stats = dict(repos=total, contributed=contributed, followers=viewer["followers"]["totalCount"],
                 stars=sum(r["stargazerCount"] for r in repos if r["owner"]["login"] == login),
                 commits=0, additions=0, deletions=0)
    for repo in names:
        try:
            stats["commits"] += commit_count(repo, login, token)
            a, d = lines_changed(repo, login, token)
            stats["additions"] += a
            stats["deletions"] += d
        except urllib.error.HTTPError as e:
            print(f"  {repo}: skipped (GitHub said {e.code})")
    stats["updated"] = dt.date.today().isoformat()
    return stats


# ---------------------------------------------------------------- the words

def uptime(since, today):
    y, m, d = today.year - since.year, today.month - since.month, today.day - since.day
    if d < 0:
        m -= 1
        d += (today.replace(day=1) - dt.timedelta(days=1)).day
    if m < 0:
        y, m = y - 1, m + 12
    plural = lambda n, w: f"{n} {w}{'' if n == 1 else 's'}"
    parts = ([plural(y, "year")] if y else []) + [plural(m, "month"), plural(d, "day")]
    return ", ".join(parts)


def kv(key, value, width, lead=". "):
    """'. Key: ........ value' filled with dots to exactly `width` characters."""
    if isinstance(value, str):
        value = [("value", value)]
    room = width - len(lead) - len(key) - 1 - sum(len(t) for _, t in value) - 2
    head = [("cc", lead)] if lead else []
    return head + [("key", key), ("text", ":"), ("cc", " " + "." * max(1, room) + " ")] + value


def header(title, lead=""):
    start = lead + title + " "
    return [("text", start), ("text", "—" * max(1, WIDTH - len(start)))]


def info_lines(profile, stats, today):
    up = uptime(dt.date.fromisoformat(profile["uptime_since"]), today)
    lines = [header(profile["title"])]
    for i, section in enumerate(profile["sections"]):
        if section.get("title"):
            lines += [[], header(section["title"], "- ")]
        for row in section["lines"]:
            lines.append(kv(row[0], row[1].replace("{uptime}", up), WIDTH) if row else [("cc", ".")])
    n = lambda k: f"{stats.get(k, 0):,}"
    loc = [("value", f"{stats.get('additions', 0) - stats.get('deletions', 0):,}"), ("text", " ( "),
           ("add", n("additions") + "++"), ("text", ", "), ("rem", n("deletions") + "--"), ("text", " )")]
    loc_key = "Lines of Code on GitHub"
    if len(". " + loc_key + ": . ") + sum(len(t) for _, t in loc) > WIDTH:
        loc_key = "Lines of Code"          # big numbers: shorter label so the line still fits
    lines += [[], header("GitHub Stats", "- "),
              kv("Repos", [("value", n("repos")), ("text", " {"), ("key", "Contributed"),
                           ("text", ": "), ("value", n("contributed")), ("text", "}")], HALF)
              + [("text", " | ")] + kv("Stars", n("stars"), WIDTH - HALF - 3, lead=""),
              kv("Commits", n("commits"), HALF)
              + [("text", " | ")] + kv("Followers", n("followers"), WIDTH - HALF - 3, lead=""),
              kv(loc_key, loc, WIDTH)]
    return lines


# ---------------------------------------------------------------- the picture

def text_el(x, y, segments):
    """One line of text. textLength pins it to Consolas width, so it fits on every computer."""
    length = sum(len(t) for _, t in segments)
    if not length:
        return ""
    body = "".join(t and (escape(t, quote=False) if cls == "text" else
                          f'<tspan class="{cls}">{escape(t, quote=False)}</tspan>') for cls, t in segments)
    return (f'<text x="{x}" y="{y}" textLength="{length * CHAR_W:.1f}" '
            f'lengthAdjust="spacingAndGlyphs">{body}</text>')


def draw(theme, art, info, name):
    rows = max(len(art), len(info))
    height = TOP + (rows - 1) * LINE_H + 25
    art_top = TOP + max(0, (len(info) - len(art)) // 2) * LINE_H
    cols = max(len(a) for a in art)
    info_x = round(ART_X + cols * CHAR_W + GAP)
    card_w = round(info_x + WIDTH * CHAR_W + 20)
    out = [f'<svg xmlns="http://www.w3.org/2000/svg" xml:space="preserve" width="{card_w}px" '
           f'height="{height}px" viewBox="0 0 {card_w} {height}" role="img" aria-label="{escape(name)}">',
           f"<title>{escape(name)}</title>",
           "<style>",
           f"text {{ font-family: Consolas, 'DejaVu Sans Mono', Menlo, monospace; font-size: 16px; "
           f"white-space: pre; fill: {theme['text']}; }}",
           *(f".{k} {{ fill: {theme[k]}; }}" for k in ("key", "value", "cc", "add", "rem")),
           "</style>",
           f'<rect width="{card_w}px" height="{height}px" fill="{theme["bg"]}" rx="15"/>']
    out += [text_el(ART_X, art_top + i * LINE_H, [("text", line.ljust(cols))]) for i, line in enumerate(art)]
    info_top = TOP + max(0, (len(art) - len(info)) // 2) * LINE_H
    out += [text_el(info_x, info_top + i * LINE_H, segs) for i, segs in enumerate(info)]
    out.append("</svg>")
    return "\n".join(line for line in out if line) + "\n"


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--fetch", action="store_true", help="get fresh numbers from GitHub")
    args = ap.parse_args()

    with open(os.path.join(HERE, "profile.json"), encoding="utf-8") as f:
        profile = json.load(f)
    stats_path = os.path.join(HERE, "stats.json")
    stats = {}
    if os.path.exists(stats_path):
        with open(stats_path, encoding="utf-8") as f:
            stats = json.load(f)

    if args.fetch:
        token = os.environ.get("ACCESS_TOKEN")
        if not token:
            print("No ACCESS_TOKEN found: keeping the saved numbers, updating the uptime only.")
        else:
            stats = fetch(token)
            with open(stats_path, "w", encoding="utf-8") as f:
                json.dump(stats, f, indent=2)
                f.write("\n")
            print("Fresh numbers:", stats)

    with open(os.path.join(HERE, "ascii_art.txt"), encoding="utf-8") as f:
        art = [line.rstrip() for line in f.read().split("\n")]
    while art and not art[0]:
        art.pop(0)
    while art and not art[-1]:
        art.pop()
    info = info_lines(profile, stats, dt.datetime.now(dt.timezone.utc).date())
    for file, theme in THEMES.items():
        with open(os.path.join(HERE, file), "w", encoding="utf-8", newline="\n") as f:
            f.write(draw(theme, art, info, profile.get("name", profile["title"])))
    print("Drew dark_mode.svg and light_mode.svg")


if __name__ == "__main__":
    sys.exit(main())
