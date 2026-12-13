#!/usr/bin/env python3
"""Watches the upstream fix for each recheck finding, and starts the lab's paid recheck once the fix can reach the lab.

A finding is something a recheck found broken (showmerit data/recheck-findings.json). A finding with a `watch` names the
upstream pull request that fixes it, or the main-branch fix and the release branch it still has to reach. Each day this:
  1. finds the fix PR (searching the release branch for a backport of the main fix when no PR is named yet),
  2. checks it is merged, and finds the first stable release whose tag contains its merge commit,
  3. checks the newest version of what the lab installs carries that release (for an agent the OpenTelemetry Operator
     injects: the newest operator chart's app version, then that operator's versions.txt),
  4. once it does, tells the workflow to start recheck-aws.yml for that article, once per newest version set.
When no PR exists for a needed backport, it opens one private team-admin issue so it gets filed upstream.

Inputs: showmerit's public findings file, the upstream repo's pulls, releases and compare API, Helm indexes, the saved
state on the analytics branch. No model.
Outputs: analytics/fix-watch.json on the public analytics branch (PR links, merged, release, versions, recheck start date:
public facts only), which showmerit's build reads; a `start=<slug>` workflow output; at most one private team-admin issue
per finding.
Must not: write to any upstream project, start anything but recheck-aws.yml (and only through the workflow), start the
same recheck twice for the same versions, or fail the run because one finding couldn't be read.
"""
import datetime, json, os, re, sys, urllib.error

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import recheck as rc

FINDINGS = "https://api.github.com/repos/Abhimanyu9988/showmerit/contents/data/recheck-findings.json?ref=main"
STATE = "analytics/fix-watch.json"
PR_URL = re.compile(r"https://github\.com/([\w.-]+/[\w.-]+)/pull/(\d+)")
OPERATOR = {"chart_repo": "https://open-telemetry.github.io/opentelemetry-helm-charts", "chart": "opentelemetry-operator",
            "repo": "open-telemetry/opentelemetry-operator"}
# What an operator's versions.txt calls each instrumentation repo's agent.
OPERATOR_KEYS = {"open-telemetry/opentelemetry-java-instrumentation": "autoinstrumentation-java",
                 "open-telemetry/opentelemetry-dotnet-instrumentation": "autoinstrumentation-dotnet",
                 "open-telemetry/opentelemetry-js-contrib": "autoinstrumentation-nodejs",
                 "open-telemetry/opentelemetry-python-contrib": "autoinstrumentation-python"}


def api(path):
    return rc.fetch_json(f"https://api.github.com/{path}", rc.gh_headers())


def findings():
    """The findings that have a watch and aren't marked fixed by hand."""
    data = json.loads(rc.fetch(FINDINGS, {**rc.gh_headers(), "Accept": "application/vnd.github.raw+json"})[2])
    return [f for f in data.get("findings") or [] if isinstance(f, dict) and isinstance(f.get("watch"), dict)
            and re.fullmatch(r"[a-z0-9-]{1,120}", str(f.get("article", ""))) and f.get("status") != "fixed"]


def find_backport(main_pr, branch):
    """The PR into `branch` that carries `main_pr`, merged first, or None. Backport bots and people both put the main PR's
    number in the title or body, so a search on the number in that repo and branch finds it."""
    m = PR_URL.fullmatch(main_pr)
    q = f"repo:{m[1]} is:pr base:{branch} {m[2]} in:title,body"
    items = api(f"search/issues?q={rc.urllib.parse.quote(q)}&per_page=20").get("items") or []
    items = [i for i in items if str(m[2]) in f"{i.get('title', '')} {i.get('body') or ''}"]
    items.sort(key=lambda i: (not (i.get("pull_request") or {}).get("merged_at"), i.get("number", 0)))
    return f"https://github.com/{m[1]}/pull/{items[0]['number']}" if items else None


def pull(url):
    m = PR_URL.fullmatch(url)
    p = api(f"repos/{m[1]}/pulls/{m[2]}")
    return {"repo": m[1], "merged": bool(p.get("merged_at")), "merged_at": p.get("merged_at"),
            "sha": p.get("merge_commit_sha"), "base": (p.get("base") or {}).get("ref")}


def first_release(repo, sha, since):
    """The lowest stable release tag published after `since` whose history contains `sha`, or None."""
    rels = [r for r in api(f"repos/{repo}/releases?per_page=40") if not r.get("draft") and not r.get("prerelease")
            and re.fullmatch(r"v?\d+\.\d+\.\d+", str(r.get("tag_name", ""))) and str(r.get("published_at", "")) >= since]
    for r in sorted(rels, key=lambda r: rc.semver(r["tag_name"])):
        status = api(f"repos/{repo}/compare/{r['tag_name']}...{sha}").get("status")
        if status in ("behind", "identical"):          # the fix commit is already in the tag
            return r["tag_name"].lstrip("v")
    return None


def operator_injects(repo):
    """(newest operator chart version, the agent version it injects) for an instrumentation repo, or (None, None)."""
    key = OPERATOR_KEYS.get(repo)
    if not key:
        return None, None
    text = rc.fetch(OPERATOR["chart_repo"] + "/index.yaml", timeout=60)[2].decode("utf-8", "replace")
    charts, inside = [], False                  # read line by line: no YAML library
    for line in text.split("\n"):
        if re.match(r"  [\w.-]+:\s*$", line):
            inside = line.strip()[:-1] == OPERATOR["chart"]
        elif inside:
            if line.startswith("  - "):              # each chart release is one list item
                charts.append({})
                line = "    " + line[4:]
            v = re.match(r"    (appVersion|version):\s*[\"']?([\w.-]+)[\"']?\s*$", line)
            if v and charts:
                charts[-1][v[1]] = v[2]
    stable = [c for c in charts if re.fullmatch(r"\d+\.\d+\.\d+", c.get("version", "")) and c.get("appVersion")]
    if not stable:
        return None, None
    newest = max(stable, key=lambda c: rc.semver(c["version"]))
    versions = rc.fetch(f"https://raw.githubusercontent.com/{OPERATOR['repo']}/v{newest['appVersion']}/versions.txt")[2]
    found = re.search(rf"^{re.escape(key)}=(\d+\.\d+\.\d+)\s*$", versions.decode("utf-8", "replace"), re.M)
    return newest["version"], found[1] if found else None


def check(f, saved):
    """The public record for one finding, and whether to start its recheck now."""
    w, slug = f["watch"], f["article"]
    rec = {"finding": f["date"]}
    pr_url = w.get("pr") if PR_URL.fullmatch(str(w.get("pr", ""))) else None
    if not pr_url and PR_URL.fullmatch(str(w.get("main_pr", ""))) and w.get("branch"):
        pr_url = find_backport(w["main_pr"], w["branch"])
        if not pr_url:
            rec["needs_pr"] = {"main_pr": w["main_pr"], "branch": w["branch"]}
            return rec, False
    if not pr_url:
        return rec, False
    p = pull(pr_url)
    rec["pr"], rec["merged"] = pr_url, p["merged"]
    if not p["merged"]:
        return rec, False
    rec["merged_on"] = p["merged_at"][:10]
    rec["released_in"] = first_release(p["repo"], p["sha"], p["merged_at"])
    if not rec["released_in"]:
        return rec, False
    if w.get("via") == "opentelemetry-operator":
        chart, injected = operator_injects(p["repo"])
        rec["newest"] = {"opentelemetry-operator chart": chart, "agent": injected} if chart else {}
        reaches = bool(injected) and rc.semver(injected) >= rc.semver(rec["released_in"])
    else:
        rec["newest"] = {"release": rec["released_in"]}
        reaches = True
    rec["reaches_lab"] = reaches
    before = saved.get(slug) or {}
    if before.get("recheck_started") and before.get("started_for") == rec["newest"]:
        rec["recheck_started"], rec["started_for"] = before["recheck_started"], before["started_for"]
        return rec, False
    return rec, reaches


def passed_since(record, day):
    """Whether the article's paid recheck, or its free recheck with the newest versions, passed after `day`."""
    record = record or {}
    aws, free = record.get("aws") or {}, record.get("free") or {}
    if aws.get("passed") is True and str(aws.get("date", "")) > day:
        return True
    return str(free.get("date", "")) > day and any(r.get("set") == "newest" and r.get("passed") is True
                                                   for r in free.get("results") or [])


def ask_for_pr(slug, need):
    """One private issue per finding: a backport is needed and nobody has opened it yet."""
    title = f"Upstream PR needed: {slug}"
    open_ = rc.admin("GET", "issues?labels=recheck&state=open&per_page=100") or []
    if any(i.get("title") == title for i in open_):
        return
    body = (f"The recheck finding for {rc.SITE_URL}/{slug}/ is fixed by {need['main_pr']}, but no pull request brings "
            f"that fix to `{need['branch']}` yet, and the lab's releases come from that branch.\n\n"
            f"File the backport (cherry-pick the main fix onto `{need['branch']}`), then the daily fix watch picks it up, "
            "follows it to a release and starts the lab's recheck by itself.")
    rc.admin("POST", "issues", {"title": title, "body": body, "labels": [rc.LABEL], "assignees": [rc.OWNER]})


def main():
    import analytics
    analytics.ensure_branch()
    text, sha = analytics.read_file(STATE)
    saved = json.loads(text) if text.strip() else {}
    results = json.loads(analytics.read_file(rc.RESULTS)[0] or "{}").get("articles") or {}
    out, start = dict(saved), None
    for f in findings():
        if passed_since(results.get(f["article"]), f["date"]):
            continue                                     # a recheck passed after the finding: nothing left to watch
        try:
            rec, go = check(f, saved)
        except (OSError, ValueError, KeyError, TypeError, urllib.error.HTTPError) as e:
            print(f"::warning title=fix watch::{f['article']}: {' '.join(str(e).split())[:160]}")
            continue
        if go and start is None:                         # one paid recheck a day at most
            rec["recheck_started"], rec["started_for"] = datetime.date.today().isoformat(), rec["newest"]
            start = f["article"]
        if rec.get("needs_pr") and os.environ.get("ADMIN_TOKEN"):
            try:
                ask_for_pr(f["article"], rec["needs_pr"])
            except (OSError, urllib.error.HTTPError) as e:
                print(f"::warning title=fix watch::could not open the team-admin issue: {e}")
        out[f["article"]] = rec
        print(f"{f['article']}: {json.dumps(rec, sort_keys=True)}")
    if out != saved:
        analytics.write_file(STATE, json.dumps(out, indent=1, sort_keys=True) + "\n", sha, "fix watch: upstream state")
    rc.output(start=start or "")


if __name__ == "__main__":
    main()
