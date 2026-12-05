#!/usr/bin/env python3
"""Collect Mbed-TLS (and notes-repo) activity for accounts listed in accounts.json.

Uses per-repository GitHub APIs, not GitHub search. Never prints the token.
Requires SMELLWOOD_GITHUB_TOKEN in the environment.
"""
from __future__ import annotations

import json, os, sys, urllib.request, urllib.error
from collections import defaultdict
from datetime import datetime, timezone, timedelta
from pathlib import Path

TOKEN = os.environ.get("SMELLWOOD_GITHUB_TOKEN")
if not TOKEN:
    print("ERROR: SMELLWOOD_GITHUB_TOKEN missing", file=sys.stderr)
    sys.exit(1)

HERE = Path(__file__).resolve().parent
ACCOUNTS_PATH = HERE / "accounts.json"
OUT = Path(os.environ.get("COLLECT_OUT") or (HERE / "data"))
OUT.mkdir(parents=True, exist_ok=True)

CST = timezone(timedelta(hours=-6))
cfg = json.loads(ACCOUNTS_PATH.read_text())
REPOS = [tuple(r) for r in cfg["org_repos"]]
NOTES = tuple(cfg["notes_repo"])
ALL_REPOS = REPOS + [NOTES]
USERS = [a["login"] for a in cfg["accounts"]]
USER_SET = set(USERS)
# Scan comments/reviews from the earliest account start (Nov 12).
SINCE = datetime(2026, 11, 12, 0, 0, 0, tzinfo=CST)
SINCE_UTC = SINCE.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
API = "https://api.github.com"
GQL = "https://api.github.com/graphql"

def headers():
    return {
        "Authorization": f"Bearer {TOKEN}",
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
        "User-Agent": "Smellwood-contribution-page",
    }

def request(url, data=None, is_gql=False):
    body = None
    method = "GET"
    hdrs = headers()
    if data is not None:
        body = json.dumps(data).encode()
        method = "POST"
        if is_gql:
            hdrs = dict(hdrs)
    req = urllib.request.Request(url, data=body, headers=hdrs, method=method)
    try:
        with urllib.request.urlopen(req, timeout=60) as resp:
            raw = resp.read()
            return json.loads(raw.decode() or "null"), dict(resp.headers)
    except urllib.error.HTTPError as e:
        err = e.read().decode("utf-8", "replace")
        print(f"HTTP {e.code} for {url.split('?')[0]}: {err[:400]}", file=sys.stderr)
        raise

def rest_paginate(url):
    items = []
    sep = "&" if "?" in url else "?"
    page = 1
    while True:
        data, hdrs = request(f"{url}{sep}per_page=100&page={page}")
        if not isinstance(data, list):
            print(f"Unexpected payload at {url}: {type(data)}", file=sys.stderr)
            break
        items.extend(data)
        link = hdrs.get("Link") or hdrs.get("link") or ""
        if 'rel="next"' not in link:
            break
        page += 1
        if page > 100:
            print(f"pagination cap at {url}", file=sys.stderr)
            break
    return items

def gql(query, variables=None):
    data, _ = request(GQL, data={"query": query, "variables": variables or {}}, is_gql=True)
    if data.get("errors"):
        print("GraphQL errors:", json.dumps(data["errors"])[:1000], file=sys.stderr)
    return data

def parse_dt(s):
    if not s:
        return None
    if s.endswith("Z"):
        s = s[:-1] + "+00:00"
    return datetime.fromisoformat(s).astimezone(CST)

def iso_to_cst(s):
    d = parse_dt(s)
    return None if not d else d.strftime("%Y-%m-%d %H:%M:%S CST")

# Profiles
profiles = {}
for login in USERS:
    data, _ = request(f"{API}/users/{login}")
    profiles[login] = {
        "login": data.get("login"),
        "id": data.get("id"),
        "name": data.get("name"),
        "created_at": data.get("created_at"),
        "created_cst": iso_to_cst(data.get("created_at")),
        "public_repos": data.get("public_repos"),
        "type": data.get("type"),
        "html_url": data.get("html_url"),
    }
    print(f"profile {login} created={profiles[login]['created_cst']} public_repos={profiles[login]['public_repos']}")

# Authored issues/PRs
authored = {u: [] for u in USERS}
for owner, repo in ALL_REPOS:
    for user in USERS:
        items = rest_paginate(f"{API}/repos/{owner}/{repo}/issues?state=all&creator={user}")
        for it in items:
            created = parse_dt(it["created_at"])
            rec = {
                "repo": f"{owner}/{repo}",
                "number": it["number"],
                "title": it["title"],
                "state": it["state"],
                "state_reason": it.get("state_reason"),
                "html_url": it["html_url"],
                "is_pr": "pull_request" in it,
                "created_at": it["created_at"],
                "created_cst": iso_to_cst(it["created_at"]),
                "closed_at": it.get("closed_at"),
                "closed_cst": iso_to_cst(it.get("closed_at")) if it.get("closed_at") else None,
                "labels": [l["name"] for l in it.get("labels") or []],
                "author": user,
                "in_org": (owner, repo) in REPOS,
                "since_nov12": bool(created and created >= SINCE),
            }
            authored[user].append(rec)
        print(f"authored {user} {owner}/{repo}: {len(items)}")

# Issue comments
issue_comments = {u: [] for u in USERS}
for owner, repo in ALL_REPOS:
    items = rest_paginate(f"{API}/repos/{owner}/{repo}/issues/comments?since={SINCE_UTC}&sort=created&direction=asc")
    kept = 0
    for it in items:
        login = (it.get("user") or {}).get("login")
        if login not in USER_SET:
            continue
        kept += 1
        issue_comments[login].append({
            "repo": f"{owner}/{repo}",
            "id": it["id"],
            "html_url": it["html_url"],
            "created_at": it["created_at"],
            "created_cst": iso_to_cst(it["created_at"]),
            "updated_at": it["updated_at"],
            "updated_cst": iso_to_cst(it["updated_at"]),
            "issue_url": it.get("issue_url"),
            "author": login,
            "body": it.get("body") or "",
            "in_org": (owner, repo) in REPOS,
        })
    print(f"issue comments scanned {owner}/{repo}: {len(items)} kept={kept}")

# Inline review comments
review_comments = {u: [] for u in USERS}
for owner, repo in ALL_REPOS:
    items = rest_paginate(f"{API}/repos/{owner}/{repo}/pulls/comments?since={SINCE_UTC}&sort=created&direction=asc")
    kept = 0
    for it in items:
        login = (it.get("user") or {}).get("login")
        if login not in USER_SET:
            continue
        kept += 1
        review_comments[login].append({
            "repo": f"{owner}/{repo}",
            "id": it["id"],
            "html_url": it["html_url"],
            "created_at": it["created_at"],
            "created_cst": iso_to_cst(it["created_at"]),
            "in_reply_to_id": it.get("in_reply_to_id"),
            "author": login,
            "body": it.get("body") or "",
            "in_org": (owner, repo) in REPOS,
        })
    print(f"review comments scanned {owner}/{repo}: {len(items)} kept={kept}")

# GraphQL reviews on PRs updated since SINCE (or authored by tracked users)
PR_QUERY = """
query($owner:String!, $name:String!, $cursor:String) {
  repository(owner:$owner, name:$name) {
    pullRequests(first: 50, after:$cursor, orderBy:{field:UPDATED_AT, direction:DESC}, states:[OPEN,CLOSED,MERGED]) {
      pageInfo { hasNextPage endCursor }
      nodes {
        number title url state merged
        createdAt updatedAt closedAt mergedAt
        author { login }
        reviews(first: 100) {
          totalCount
          nodes {
            author { login }
            state
            submittedAt
            url
            body
          }
        }
      }
    }
  }
}
"""

reviews_by_user = {u: [] for u in USERS}
all_reviews_on_scanned = []
scanned_prs = []
truncated = []

for owner, repo in ALL_REPOS:
    cursor = None
    pages = 0
    older_streak = 0
    while True:
        pages += 1
        data = gql(PR_QUERY, {"owner": owner, "name": repo, "cursor": cursor})
        if data.get("errors"):
            raise SystemExit(2)
        conn = data["data"]["repository"]["pullRequests"]
        nodes = conn["nodes"] or []
        stop = False
        for n in nodes:
            author = (n.get("author") or {}).get("login")
            updated = parse_dt(n["updatedAt"])
            keep = (updated and updated >= SINCE) or (author in USER_SET)
            if not keep:
                older_streak += 1
                if older_streak >= 5:
                    stop = True
                    break
                continue
            older_streak = 0
            reviews = (n.get("reviews") or {}).get("nodes") or []
            total = (n.get("reviews") or {}).get("totalCount") or 0
            if total > len(reviews):
                truncated.append((f"{owner}/{repo}", n["number"], total, len(reviews)))
            rec = {
                "repo": f"{owner}/{repo}",
                "number": n["number"],
                "title": n["title"],
                "url": n["url"],
                "state": n["state"],
                "merged": n["merged"],
                "author": author,
                "created_cst": iso_to_cst(n["createdAt"]),
                "updated_cst": iso_to_cst(n["updatedAt"]),
                "merged_cst": iso_to_cst(n.get("mergedAt")) if n.get("mergedAt") else None,
                "in_org": (owner, repo) in REPOS,
                "review_total": total,
            }
            scanned_prs.append(rec)
            for rv in reviews:
                rlogin = (rv.get("author") or {}).get("login")
                rrec = {
                    "repo": f"{owner}/{repo}",
                    "pr": n["number"],
                    "pr_url": n["url"],
                    "pr_title": n["title"],
                    "pr_author": author,
                    "pr_state": n["state"],
                    "pr_merged": n["merged"],
                    "reviewer": rlogin,
                    "state": rv.get("state"),
                    "submittedAt": rv.get("submittedAt"),
                    "submitted_cst": iso_to_cst(rv.get("submittedAt")),
                    "url": rv.get("url"),
                    "body": rv.get("body") or "",
                    "in_org": (owner, repo) in REPOS,
                }
                all_reviews_on_scanned.append(rrec)
                if rlogin in USER_SET:
                    reviews_by_user[rlogin].append(rrec)
        pageinfo = conn.get("pageInfo") or {}
        if stop or not pageinfo.get("hasNextPage"):
            break
        cursor = pageinfo.get("endCursor")
        if pages > 50:
            print(f"page cap {owner}/{repo}", file=sys.stderr)
            break
    print(f"GraphQL PRs scanned {owner}/{repo} pages={pages}")

# Smellwood authored PR details (org + any new)
def rest_pr(owner_repo, number):
    owner, repo = owner_repo.split("/", 1)
    data, _ = request(f"{API}/repos/{owner}/{repo}/pulls/{number}")
    reviews = rest_paginate(f"{API}/repos/{owner}/{repo}/pulls/{number}/reviews?")
    sha = data.get("head", {}).get("sha")
    checks, statuses = [], []
    if sha:
        cr, _ = request(f"{API}/repos/{owner}/{repo}/commits/{sha}/check-runs")
        checks = [{"name": c["name"], "status": c["status"], "conclusion": c.get("conclusion")} for c in cr.get("check_runs") or []]
        st, _ = request(f"{API}/repos/{owner}/{repo}/commits/{sha}/status")
        statuses = [{"name": s["context"], "state": s["state"], "description": s.get("description")} for s in st.get("statuses") or []]
    return data, reviews, checks, statuses, sha

authored_pr_details = []
for rec in authored.get("Smellwood", []):
    if not rec["is_pr"]:
        continue
    print(f"detail PR {rec['repo']}#{rec['number']}")
    data, reviews, checks, statuses, sha = rest_pr(rec["repo"], rec["number"])
    authored_pr_details.append({
        "repo": rec["repo"],
        "number": rec["number"],
        "title": data.get("title"),
        "state": data.get("state"),
        "merged": data.get("merged"),
        "html_url": data.get("html_url"),
        "created_at": data.get("created_at"),
        "created_cst": iso_to_cst(data.get("created_at")),
        "updated_at": data.get("updated_at"),
        "base": (data.get("base") or {}).get("ref"),
        "head_sha": sha,
        "mergeable": data.get("mergeable"),
        "mergeable_state": data.get("mergeable_state"),
        "labels": [l["name"] for l in data.get("labels") or []],
        "reviews": [{
            "user": (r.get("user") or {}).get("login"),
            "state": r.get("state"),
            "submitted_at": r.get("submitted_at"),
            "submitted_cst": iso_to_cst(r.get("submitted_at")),
            "html_url": r.get("html_url"),
            "body": (r.get("body") or "")[:400],
        } for r in reviews],
        "checks": checks,
        "statuses": statuses,
        "in_org": rec["in_org"],
    })

issue_details = []
for rec in authored.get("Smellwood", []):
    if rec["is_pr"]:
        continue
    owner, repo = rec["repo"].split("/", 1)
    data, _ = request(f"{API}/repos/{owner}/{repo}/issues/{rec['number']}")
    comments = rest_paginate(f"{API}/repos/{owner}/{repo}/issues/{rec['number']}/comments?")
    issue_details.append({
        "repo": rec["repo"],
        "number": rec["number"],
        "title": data.get("title"),
        "state": data.get("state"),
        "html_url": data.get("html_url"),
        "created_at": data.get("created_at"),
        "created_cst": iso_to_cst(data.get("created_at")),
        "labels": [l["name"] for l in data.get("labels") or []],
        "body": (data.get("body") or "")[:2000],
        "comments": [{
            "user": (c.get("user") or {}).get("login"),
            "created_at": c.get("created_at"),
            "created_cst": iso_to_cst(c.get("created_at")),
            "html_url": c.get("html_url"),
            "body": (c.get("body") or "")[:800],
        } for c in comments],
        "in_org": rec["in_org"],
    })

meta = {
    "collected_at_cst": datetime.now(CST).strftime("%Y-%m-%d %H:%M:%S CST"),
    "since": SINCE_UTC,
    "users": USERS,
    "truncated_reviews": truncated,
    "scanned_pr_count": len(scanned_prs),
}

for name, obj in {
    "meta.json": meta,
    "profiles.json": profiles,
    "authored.json": authored,
    "issue_comments.json": issue_comments,
    "review_comments.json": review_comments,
    "reviews_by_user.json": reviews_by_user,
    "all_reviews_on_scanned_prs.json": all_reviews_on_scanned,
    "scanned_prs.json": scanned_prs,
    "authored_pr_details.json": authored_pr_details,
    "issue_details.json": issue_details,
}.items():
    (OUT / name).write_text(json.dumps(obj, indent=2) + "\n")

print("WROTE", OUT, "at", meta["collected_at_cst"], "truncated", truncated)
