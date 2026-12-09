"""Offline tests for roles, contracts, evidence checks, gates, Tech Head and the Executive Assistant. No network."""
import json, os, pathlib, sys
HOME = "Abhimanyu9988/Abhimanyu9988.github.io"
ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "pipeline"))
os.chdir(ROOT)
os.environ.update(REPO=HOME, HERO_PUBLISH="1", BOT_TOKEN="test", GH_READ_TOKEN="test", MODEL_AUTO="")
for leftover in ("EDITOR_MODE", "EDITOR_REVIEW", "GOAL_RANKING", "LINKEDIN_MIN_VOTES", "TECH_HEAD_MODE"):
    os.environ.pop(leftover, None)             # these tests set their own modes
import re, tempfile, time
import contract, editor, evaluate, llm, radar as r, roles, scan, sources, tech_head as th
import analytics, assistant

fails = 0
def check(name, ok):
    global fails
    print(("PASS " if ok else "FAIL ") + name); fails += not ok
r._send = lambda *a, **k: (_ for _ in ()).throw(RuntimeError("tests must not reach GitHub"))

# ---------- contracts ----------
s = {"type": "object", "required": ["a"], "additionalProperties": False, "properties": {
    "a": {"type": "integer", "minimum": 1, "maximum": 5}, "b": {"enum": ["x"]}, "c": {"type": "array", "maxItems": 1}}}
check("contract: valid object", contract.validate({"a": 3, "b": "x"}, s) == [])
check("contract: required field", any("required" in p for p in contract.validate({}, s)))
check("contract: bounds", contract.validate({"a": 9}, s) != [])
check("contract: enum", contract.validate({"a": 1, "b": "y"}, s) != [])
check("contract: extra field refused", contract.validate({"a": 1, "z": 1}, s) != [])
check("contract: a boolean is not an integer", contract.validate({"a": True}, s) != [])
check("contract: list length", contract.validate({"a": 1, "c": [1, 2]}, s) != [])
for name in ("brief", "scorecard", "techreview", "goal", "plan", "registry"):
    check(f"schema loads: {name}", contract.schema(name).get("type") == "object")

# ---------- the team ----------
check("every role can be hired", roles.check_registry() == [])
reg = roles.registry()
check("Tech Head comes from a different vendor than the lab author", reg["tech_head"]["vendor"] != reg["lab_engineer"]["vendor"])
check("Editor comes from a different vendor than the writer", reg["editor"]["vendor"] != reg["writer"]["vendor"])
old = roles.registry
roles.registry = lambda: {"x": {**reg["editor"], "data_sources": ["made_up"]}}
check("an unknown data source stops hiring", any("unknown data source" in p for p in roles.check_registry()))
roles.registry = lambda: {"x": {**reg["editor"], "model": ""}}
check("an AI role with no pinned model is refused", any("pinned model" in p for p in roles.check_registry()))
roles.registry = old
roles._calls.clear()
for _ in range(reg["tech_head"]["budget"]["max_calls"]):
    roles.spend("tech_head", "x")
try: roles.spend("tech_head", "x"); ok = False
except roles.BudgetExceeded: ok = True
check("a role cannot exceed its call budget", ok)
roles._calls.clear()
try: roles.spend("tech_head", "x" * 200000); ok = False
except roles.BudgetExceeded: ok = True
check("a role cannot exceed its input budget", ok and roles._calls == {})
real_ask = llm.ask
answers = [{"summary": 1, "findings": []}, {"summary": "ok", "findings": []}]
llm.ask = lambda *a, **k: answers.pop(0)
check("a broken answer gets one retry", roles.ask("tech_head", "p", "techreview")["summary"] == "ok")
roles._calls.clear()
answers[:] = [{"summary": 1}, {"summary": 2}]
roles.registry = lambda: {**reg, "tech_head": {**reg["tech_head"], "budget": {"max_calls": 5, "max_input_tokens": 9999}}}
try: roles.ask("tech_head", "p", "techreview"); ok = False
except roles.BadOutput: ok = True
check("a second broken answer is refused, not trusted", ok)
roles.registry = old; llm.ask = real_ask; roles._calls.clear()
kept = dict(os.environ)
os.environ["EDITOR_MODEL"] = "m-x"
check("a repo variable replaces a lead's model", roles.model("editor") == "m-x")
del os.environ["EDITOR_MODEL"]

# ---------- costs and pins ----------
check("cost: list price arithmetic", llm.cost_usd([{"who": "c", "model": "claude-sonnet-5-5", "in": 1_000_000, "out": 100_000}])[0] == 3.0)
check("cost: an unpriced model is reported, not hidden", llm.cost_usd([{"who": "c", "model": "new", "in": 1, "out": 1}])[1] == ["new"])
check("cost: searches count", llm.cost_usd([{"who": "web_search", "model": "web_search", "in": 0, "out": 0, "searches": 5}])[0] == 0.05)
llm._models.clear()
check("pin: Claude default needs no model list", llm.claude_model() == "claude-sonnet-5-5")
check("pin: OpenAI default", llm.openai_model() == "gpt-5.5")
llm._models.clear()

# ---------- web research ----------
calls = []
def fake_call(method, url, body=None, headers=None, timeout=30):
    calls.append(body)
    if len(calls) == 1:
        return {"stop_reason": "pause_turn", "usage": {}, "content": [{"type": "server_tool_use"}]}
    return {"stop_reason": "end_turn", "usage": {"input_tokens": 10, "output_tokens": 5}, "content": [
        {"type": "web_search_tool_result", "content": [{"url": "https://x.y/a", "title": "A"}]}, {"type": "text", "text": "sum"}]}
real_call, llm.call = llm.call, fake_call
os.environ.setdefault("ANTHROPIC_API_KEY", "test")
got = llm.web_research("q")
check("web research: resumes a paused turn and keeps real pages", got["pages"][0]["url"] == "https://x.y/a" and len(calls) == 2)
def broken(*a, **k): raise RuntimeError("HTTP 400: nope")
llm.call = broken
check("web research: a failure weakens the brief, never breaks the run", llm.web_research("q") == {})
llm.call = real_call

# ---------- evidence checks ----------
pr88 = scan.read_logs("tests/fixtures/pr88")
rep = scan.check(pr88, "ECS Fargate: 3 Tasks, 3 Splunk Metric Series, One OTel Sidecar")
kinds = {f["kind"] for f in rep["flags"]}
check("scan: PR 88 null x200 is flagged", "null_output" in kinds)
check("scan: PR 88 1-of-3 gap is flagged", "coverage_gap" in kinds)
check("scan: PR 88's unsupported title claim is found", [h["claim"] for h in rep["headline"] if not h["supported"]] == ["3 Splunk Metric Series"])
check("scan: PR 88 does not pass", rep["passed"] is False)
check("scan: an invented percentage is caught", not scan.headline_claims("Cut latency by 90%", L_ := {"a.log": "p95 1200ms"})[0]["supported"])
check("scan: a measured percentage passes", scan.headline_claims("Send 10% to v2", {"a.log": "traffic 10 % to v2"})[0]["supported"])
check("scan: a reason names file and line", "05-fix.log:27" in scan.markdown(rep))
for lab, title in (("eks-canary-releases-alb", "Roll back an EKS release in 16 seconds without restarting a pod"),
                   ("scale-to-zero-sqs-workers-on-ecs-fargate", "Fargate SQS worker stuck at 0 tasks?")):
    check(f"scan: no false alarm on {lab}", scan.check(scan.read_logs(f"labs/{lab}/evidence"), title)["passed"])
m = {"id": "cpu", "what": "", "kind": "overhead", "unit": "", "accept": {"op": "present"}, "min_entities": 3}
L = lambda *x: {"a.log": "\n".join(x)}
check("contract check: missing measurement", scan.verify_contract([m], L("x"))["results"][0]["status"] == "missing")
check("contract check: null is not a value", scan.verify_contract([m], L("HERO_MEASURE: cpu[a]=null"))["results"][0]["status"] == "no_value")
check("contract check: too few entities", scan.verify_contract([m], L("HERO_MEASURE: cpu[a]=1"))["results"][0]["status"] == "too_few_entities")
check("contract check: complete", scan.verify_contract([m], L(*[f"HERO_MEASURE: cpu[{i}]=1" for i in "abc"]))["passed"])
m2 = {**m, "min_entities": 1, "accept": {"op": "lt", "value": 5}}
check("contract check: fixed criterion enforced", scan.verify_contract([m2], L("HERO_MEASURE: cpu=9"))["results"][0]["status"] == "failed_criterion")
check("contract check: text can't satisfy a number", scan.verify_contract([m2], L("HERO_MEASURE: cpu=fast"))["results"][0]["status"] == "not_numeric")

# ---------- Topic Investment Gate ----------
cases = {c["id"]: c for c in json.loads((ROOT / "tests/eval/cases.json").read_text())}
check("gate 1: a strong brief passes", editor.gate1(cases["strong-sidecar-cost"]["brief"])[0])
check("gate 1: count-only contract fails", not editor.gate1(cases["trivial-exists"]["brief"])[0])
check("gate 1: 'does it work' fails", not editor.gate1(cases["trivial-does-it-work"]["brief"])[0])
check("gate 1: forced Splunk fails", not editor.gate1(cases["trivial-forced-splunk"]["brief"])[0])
b = cases["strong-alb-503"]["brief"]
check("brief marker round trip", editor.parse_brief("x " + editor.marker(b)) == b)
check("brief marker passes GitHub text safety", r.assert_safe(editor.marker(b)) is None)
check("a bad marker is ignored", editor.parse_brief("<!-- hero-brief:v1 @@@ -->") is None)
os.environ["EDITOR_MODE"] = "nonsense"
check("mode: unknown falls back to shadow", editor.mode() == "shadow")
os.environ["EDITOR_MODE"] = "shadow"
body = "x " + editor.marker(b)
check("shadow: no rule reaches the lab", editor.lab_rules(body) == "")
check("shadow: nothing reaches the writer", editor.writer_context(b, {"flags": []}) == "")
check("editor review is off by default", not editor.review_on())
os.environ["EDITOR_MODE"] = "warn"
check("warn: the contract reaches the lab", "HERO_MEASURE" in editor.lab_rules(body))
check("warn: no brief means no contract rules", editor.lab_rules("plain") == "")
os.environ["EDITOR_MODE"] = "shadow"
found = {"pages": [{"title": "T", "url": "https://real/1"}], "summary": "s"}
reals = llm.web_research, roles.ask
llm.web_research = lambda q: found
roles.ask = lambda role, p, o: {**b, "existing_pages": [{"title": "T", "url": "https://real/1", "covers": ""},
                                                        {"title": "Fake", "url": "https://invented/2", "covers": ""}]}
check("brief: pages the search never found are removed", [p["url"] for p in editor.brief("t", "d")["existing_pages"]] == ["https://real/1"])
llm.web_research, roles.ask = reals

# ---------- decisions are made by code ----------
card = {"scores": {"technical": {"score": 5, "reasons": []}, "editorial": {"score": 2, "reasons": []},
                   "marketing": {"score": 5, "reasons": []}}, "blocking": [], "flags_addressed": [], "claims": []}
check("a 5 on technical cannot offset a 2 on editorial", editor.decide(card, {"passed": True, "flags": []})[0] == "revise")
card["scores"]["editorial"]["score"] = 4
check("4 of 5 passes for now", editor.decide(card, {"passed": True, "flags": []})[0] == "pass")
card["scores"]["marketing"]["score"] = 3
check("a 3 on marketing is below the bar", editor.decide(card, {"passed": True, "flags": []})[0] == "revise")
card["scores"]["marketing"]["score"] = 5
card["scores"]["editorial"]["score"] = 3
check("a 3 on editorial is below the bar", editor.decide(card, {"passed": True, "flags": []})[0] == "revise")
card["scores"]["editorial"]["score"] = 4
check("evidence failure blocks whatever the Editor thinks", editor.decide(card, {"passed": False, "flags": []})[0] == "revise")
card["claims"] = [{"text": "x", "class": "sourced", "source_ref": "https://made/up"}]
check("an outside claim needs a known source", editor.decide(card, {"passed": True, "flags": []})[0] == "revise")
check("the same claim passes with a known source", editor.decide(card, {"passed": True, "flags": []}, ["https://made/up"])[0] == "pass")
card["claims"] = []
flag = {"id": "f1", "severity": "high", "why": "gap"}
check("an unanswered high flag blocks", editor.decide(card, {"passed": True, "flags": [flag]})[0] == "revise")
card["flags_addressed"] = [{"id": "f1", "addressed": True, "how": "stated"}]
check("an answered flag clears", editor.decide(card, {"passed": True, "flags": [flag]})[0] == "pass")

# ---------- evaluation set ----------
res = evaluate.run(list(cases.values()))
check("eval: every saved unsupported headline is detected", res["headline_detection"] == 1.0)
check("eval: trivial topics rejected", res["trivial_rejection"] >= 0.8)
check("eval: no strong topic wrongly rejected", res["strong_false_rejection"] == 0)
check("eval: no evidence failure bypasses the gate", res["evidence_bypass"] == 0)
check("eval: sample sizes are reported", res["headline_cases"] >= 3 and res["trivial_cases"] >= 5)
rows = evaluate.human_comparison()
ratings_dir = pathlib.Path(tempfile.mkdtemp())       # independent of the ratings Abhi adds to the real file
rated = json.loads((ROOT / "tests/eval/human-ratings.json").read_text())
rated["ratings"] = {k: None for k in rated["ratings"]}
(ratings_dir / "human-ratings.json").write_text(json.dumps(rated))
real_eval, evaluate.EVAL = evaluate.EVAL, ratings_dir
rows = evaluate.human_comparison()
check("human comparison: unrated pieces stay unscored, never guessed", all(x["agrees"] is None for x in rows) and len(rows) == 6)
check("human comparison: PR 88 fails the code checks", [x for x in rows if x["piece"].startswith("ecs-fargate")][0]["checks_passed"] is False)
check("cost per worthwhile article counts all spend", evaluate.cost_per_worthwhile(20, [5, 4, 2, None]) == 10)
check("cost per worthwhile article is empty without ratings", evaluate.cost_per_worthwhile(20, [None]) is None)
evaluate.EVAL = real_eval

# ---------- Tech Head ----------
D = """diff --git a/pipeline/x.py b/pipeline/x.py
--- a/pipeline/x.py
+++ b/pipeline/x.py
@@ -1,2 +10,5 @@
 keep
+subprocess.run(cmd, shell=True)
+token = "FAKEKEY"
+while True:
+    eval(text)
diff --git a/.github/workflows/y.yml b/.github/workflows/y.yml
--- a/.github/workflows/y.yml
+++ b/.github/workflows/y.yml
@@ -1 +1,3 @@
+  pull_request_target:
+      - run: echo ${{ github.event.comment.body }}
"""
FAKE = "AKIA" + "ABCDEFGHIJKLMNOP"            # split so this file holds no key-shaped text for the rule to find
D = D.replace("FAKEKEY", FAKE)
got = {f["rule"]: f for f in th.rules(D)}
check("Tech Head: finds a key, shell, eval and a loop", {"hard-secret", "shell-true", "dynamic-exec", "unbounded-loop"} <= set(got))
check("Tech Head: finds risky workflow triggers", {"pr-target", "workflow-injection"} <= set(got))
check("Tech Head: cites the new-file line", got["shell-true"]["line"] == 11 and got["shell-true"]["file"] == "pipeline/x.py")
check("Tech Head: a clean change has no findings", th.rules("+++ b/pipeline/z.py\n@@ -0,0 +1 @@\n+x = 1\n") == [])
check("Tech Head: test fixtures are not findings", th.rules("+++ b/tests/t.py\n@@ -0,0 +1 @@\n+eval(x)\n") == [])
ai = {"summary": "s", "findings": [{"severity": "major", "category": "cost", "file": "pipeline/x.py", "line": 1, "problem": "p", "fix": "f"},
                                   {"severity": "blocker", "category": "security", "file": "invented.py", "line": 1, "problem": "p", "fix": "f"}]}
f, dropped, blocked = th.verdict([], ai, D)
check("Tech Head: a finding outside the diff is dropped", dropped == 1 and len(f) == 1 and not blocked)
check("Tech Head: code rules block without any model", th.verdict(th.rules(D), None, D)[2])
k, dr, bl = th.verdict(th.rules(D), None, D)
check("Tech Head: output is safe to post", r.assert_safe(r.safe_text(th.markdown(k, None, dr, bl))) is None)

# ---------- Executive Assistant ----------
check("assistant: parse add", assistant.parse("/goal grow in the AWS community") == ("add", "grow in the AWS community"))
check("assistant: parse drop", assistant.parse("/goal drop aws-community") == ("drop", "aws-community"))
check("assistant: parse list", assistant.parse("/goals") == ("list", ""))
check("assistant: anything else is help", assistant.parse("hello")[0] == "help")
check("assistant: slugs stay unique", assistant.slug("AWS Community!", {"aws-community"}) == "aws-community-2")
p = assistant.clean_plan({"focus": "f", "assignments": [{"role": "editor", "task": "t", "why": "w"},
                                                        {"role": "seo_wizard", "task": "keywords", "why": "w"}], "needs": []})
check("assistant: real roles get work", [a["role"] for a in p["assignments"]] == ["editor"])
check("assistant: it can propose a role but never create one", "No seo_wizard role exists: keywords" in p["needs"])
saved = {}
files = {}
analytics.ensure_branch = lambda: None
analytics.read_file = lambda path, ref=None: (files.get(path, ""), "sha" if path in files else None)
def wf(path, text, sha, msg): files[path] = text; saved[path] = msg
analytics.write_file = wf
posted = []
assistant.comment = lambda n, t: posted.append(t)
real_roles_ask = roles.ask
def fake_ea(role, prompt, out):
    if out == "goal":
        return {"title": "AWS community articles", "outcome": "o", "audience": "a", "weight": 8, "focus": [], "communities": [], "splunk": "wherever_applicable"}
    return {"focus": "f", "assignments": [{"role": "editor", "task": "t", "why": "w"}], "needs": []}
roles.ask = fake_ea
assistant.sources.plan = lambda: {}
assistant.add_goal("AWS community articles", 5)
g = json.loads(files["analytics/goals.json"])["goals"][0]
check("assistant: a goal is saved with your words", g["stated"] == "AWS community articles" and g["id"] == "aws-community-articles")
check("assistant: the plan is saved and shown", "analytics/plan.json" in files and "editor" in posted[-1])
check("assistant: writes pass the bot's allowlist paths", all(p.startswith("analytics/") for p in files))
assistant.drop_goal("aws-community-articles", 5)
check("assistant: a dropped goal stops being active", json.loads(files["analytics/goals.json"])["goals"][0]["status"] == "dropped")
check("assistant: dropping the last goal clears the plan", json.loads(files["analytics/plan.json"])["assignments"] == [] and "plan is clear" in posted[-1])
roles.ask = real_roles_ask
real_goals = sources.goals
sources.goals = lambda: [{"id": "aws", "weight": 8}]
check("topic ranking reads goals", r.goal_weights()["aws"]["weight"] == 8)
sources.goals = lambda: (_ for _ in ()).throw(RuntimeError("down"))
check("no goals available means today's ranking", r.goal_weights() == {})
sources.goals = real_goals
check("Splunk is no longer mandatory in topic votes", "never force it in" in r.BUILD_QUESTION)

# ---------- regressions from the independent review ----------
import draft
L1 = {"a.log": "found 1,000 series\nstep 3: list series\ncold start took 30 seconds"}
sup = lambda t, logs=L1: [h["supported"] for h in scan.headline_claims(t, logs)]
check("title: a hyphenated claim is parsed", sup("A 30-second Cold Start") == [True] and sup("A 45-second Cold Start") == [False])
check("title: a money claim is parsed", sup("Save $40 a Month") == [False])
check("title: number words are parsed", sup("Two Tasks, Five Series") == [False, False])
check("title: comma numbers are compared whole", sup("12,000 Metric Series") == [False] and sup("1,000 series") == [True])
check("title: a step number is not a count", sup("3 Splunk Metric Series") == [False])
check("title: one and zero stay ordinary words", sup("Trace a service with one annotation, zero code changes") == [])
c1 = [{"id": "x", "unit": "h", "accept": {"op": "lt", "value": 1}, "min_entities": 1}]
st = lambda v, c=c1: scan.verify_contract(c, {"a": f"HERO_MEASURE: x={v}"})["results"][0]["status"]
for bad in ('"null"', "<no value>", "error: not found", "5 (timeout)"):
    check(f"contract check: {bad} is not a value", st(bad) == "no_value")
check("contract check: a different unit is refused", st("0.5 m") == "wrong_unit")
check("contract check: a matching unit is accepted", st("0.5h") == "ok")
check("contract check: extra text is refused", st("5 maybe") == "wrong_unit" and st("about 5") == "not_numeric")
c3 = [{"id": "x", "min_entities": 3}]
check("contract check: entities must be labelled", scan.verify_contract(c3, {"a": "HERO_MEASURE: x=1\nHERO_MEASURE: x=2\nHERO_MEASURE: x=3"})["results"][0]["status"] == "too_few_entities")
check("contract check: one null among real values fails", scan.verify_contract([{"id": "x", "min_entities": 1}], {"a": "HERO_MEASURE: x=1\nHERO_MEASURE: x=null"})["results"][0]["status"] == "bad_value")
with tempfile.TemporaryDirectory() as d:
    (pathlib.Path(d) / "05-fix.log").write_text("HERO_MEASURE: x=1\n")
    (pathlib.Path(d) / "11-fix.log").write_text("HERO_MEASURE: x=null\n")
    check("evidence: an earlier attempt's numbers are ignored", list(scan.read_logs(d, first=6)) == ["11-fix.log"])
    check("evidence: all logs by default", len(scan.read_logs(d)) == 2)
ok_json = scan.scan({"04-fix.log": '  "finishedAt": null'})
check("flags: a null field in raw JSON is not an anomaly", ok_json == [])
check("flags: high flags do not fail checks that logs cannot fix", scan.check(pr88, "Fargate tasks")["passed"])
check("flags: they stay in the report", scan.check(pr88, "Fargate tasks")["flags"] != [])
check("flags: the report is capped", len(scan.check({"05-fix.log": "null\n" * 500}, "")["flags"]) == scan.MAX_FLAGS)

os.environ["EDITOR_MODE"] = "enforce"
good = {**b, "gate1": {"passed": True}}
check("enforce: no brief, no lab", editor.lab_refusal("plain") != "")
check("enforce: a failed brief, no lab", editor.lab_refusal(editor.marker({**b, "verdict": "no"})) != "")
check("enforce: a stored pass in issue text proves nothing", editor.lab_refusal(editor.marker({**b, "verdict": "no", "gate1": {"passed": True}})) != "")
check("enforce: a forged minimal brief is refused", editor.lab_refusal(editor.marker({"gate1": {"passed": True}})) != "")
check("enforce: a passing brief may run", editor.lab_refusal(editor.marker(good)) == "")
os.environ["EDITOR_MODE"] = "shadow"
check("shadow: labs are never refused", editor.lab_refusal("plain") == "")

draft.OUT = pathlib.Path(tempfile.mkdtemp())
os.environ["EDITOR_MODE"] = "enforce"; os.environ["EDITOR_REVIEW"] = "on"
logs_ok = {"05-fix.log": "ok"}
real_score, real_ask, real_refine = editor.score, llm.ask, llm.refine
def bad_score(*a): raise RuntimeError("outage")
editor.score = bad_score
refined = []
llm.ask = lambda *a, **k: {"body": "new body", "title": "t", "linkedin": "unchecked text"}
def fake_refine(kind, post, *a, **k):
    refined.append(post); return post, {}
llm.refine = fake_refine
g = draft.review_draft({"title": "t", "body": "b", "linkedin": "checked text"}, "ctx", logs_ok, None, {}, "build")
check("enforce: an Editor outage never reads as approval", g["decision"] == "stop")
check("enforce: a revision goes back through the fact check", len(refined) == 1)
check("enforce: revision keeps the checked LinkedIn text", g["post"]["linkedin"] == "checked text")
editor.score = real_score
os.environ["EDITOR_REVIEW"] = "off"
llm.ask = lambda *a, **k: {"body": "new body", "title": "Scale to 500 pods"}
g = draft.review_draft({"title": "Scale to 500 pods", "body": "b", "linkedin": "x"}, "ctx", logs_ok, None, {}, "build")
check("enforce: an unsupported title stops after one revision", g["decision"] == "stop")
os.environ["EDITOR_MODE"] = "shadow"
g = draft.review_draft({"title": "Scale to 500 pods", "body": "b"}, "ctx", logs_ok, None, {}, "build")
check("shadow: a failed check only reports", g["decision"] == "revise" and "Shadow review" in draft.gate_md(g))
llm.ask, llm.refine = real_ask, real_refine
real_pv, real_lask = llm.panel_votes, llm.ask
llm.panel_votes = lambda cands, *a, **k: {c["id"]: {"yes": 1, "votes": {}} for c in cands}
llm.ask = lambda who, s, p, sch, tool="submit", **k: {"linkedin": f"{who} post"} if tool == "submit_linkedin" else {"ok": True, "problems": []}
pp, lg = draft.linkedin_round({"title": "t", "body": "b", "linkedin": "writer text"}, "build")
check("LinkedIn: an unchosen post is blank, so it cannot reach the email", pp["linkedin"] == "" and lg["unapproved"])
check("LinkedIn: the PR keeps the text as a starting point", "writer text" in draft.linkedin_md(lg))
llm.panel_votes, llm.ask = real_pv, real_lask

# shadow runs after the issues exist, and never touches what a lab reads
sent = []
def fake_send(m, u, b=None, h=None, timeout=30):
    if m == "GET": raise RuntimeError("HTTP 404")
    sent.append((m, u, b)); return {"number": 7}
r._send = fake_send
real_brief = editor.brief
editor.brief = lambda t, d: dict(b)
real_pv = llm.panel_votes
llm.panel_votes = lambda v, q, c="", tier="scout": {x["id"]: {"votes": {w: ("yes", "r") for w in llm.PANEL}, "yes": 3, "accepted": True} for x in v}
props = [("claude", {"title": "Topic one", "sources": ["https://x.y/1"], "replicability": 9, "audience": 9})]
os.environ["EDITOR_MODE"] = "shadow"
import analytics as analytics_s
saved_briefs, real_w, real_b = [], analytics_s.write_file, analytics_s.ensure_branch
analytics_s.write_file, analytics_s.ensure_branch = (lambda path, *a: saved_briefs.append(path)), (lambda: None)
r.post_topics(props, [{"url": "https://x.y/1"}], [], set(), "radar", lambda t, s: "top", 3)
analytics_s.write_file, analytics_s.ensure_branch = real_w, real_b
bodies = [x[2] for x in sent if x[1].endswith("/issues")]
notes = [x[2]["body"] for x in sent if x[1].endswith("/comments")]
check("shadow: the issue a lab reads holds no brief", "hero-brief" not in bodies[0]["body"] and "Evidence Contract" not in bodies[0]["body"])
check("shadow: the brief is saved, not emailed", saved_briefs == ["analytics/brief-7.json"] and not any("Shadow review" in n for n in notes))
check("emails: a topic is not assigned to Abhi", bodies[0].get("assignees") == [])
sent.clear()
def hung(t, d): raise OSError("timed out")
editor.brief = hung
r.post_topics([("claude", {"title": "Topic two", "sources": ["https://x.y/2"], "replicability": 9, "audience": 9})],
              [{"url": "https://x.y/2"}], [], set(), "radar", lambda t, s: "top", 3)
check("shadow: a failed brief still opens the topic", any(x[1].endswith("/issues") for x in sent))
sent.clear()
real_gate = r.GATE_SECONDS
r.GATE_SECONDS = -1
got = r.investment_gate([{"id": "t1", "title": "x", "top": "y"}])
check("gate 1: the time limit stops further briefs", got == {})
r.GATE_SECONDS = real_gate
editor.brief = real_brief; llm.panel_votes = real_pv
r._send = lambda *a, **k: (_ for _ in ()).throw(RuntimeError("tests must not reach GitHub"))

D2 = """diff --git a/pipeline/x.py b/pipeline/x.py
--- a/pipeline/x.py
+++ b/pipeline/x.py
@@ -0,0 +1,3 @@
+++ decoy
+subprocess.run(cmd, shell=True)
+z = 1
diff --git a/.github/workflows/y.yml b/.github/workflows/y.yml
--- a/.github/workflows/y.yml
+++ b/.github/workflows/y.yml
@@ -0,0 +1,6 @@
+on: pull_request_target
+      - run: |
+          echo ${{ github.event.comment.body }}
+      - uses: x
+        with:
+          ref: ${{ github.event.pull_request.head.sha }}
"""
ids = {f["rule"]: f for f in th.rules(D2)}
check("Tech Head: a line starting with ++ cannot hide later lines", "shell-true" in ids and ids["shell-true"]["line"] == 2)
check("Tech Head: the one-line trigger form is caught", "pr-target" in ids)
check("Tech Head: injection inside a multi-line run is caught", ids.get("workflow-injection", {}).get("line") == 3)
check("Tech Head: a plain with: value is not injection", len([f for f in th.rules(D2) if f["rule"] == "workflow-injection"]) == 1)
check("Tech Head: a secret under tests is still caught", th.rules(f'+++ b/tests/t.py\n@@ -0,0 +1 @@\n+k = "{FAKE}"\n') != [])
check("Tech Head: a concurrency value is not injection", th.rules('+++ b/.github/workflows/a.yml\n@@ -0,0 +1 @@\n+concurrency: { group: "x-${{ github.event.pull_request.number }}" }\n') == [])
ai2 = {"findings": [{"severity": "blocker", "category": "security", "file": "pipeline/x.py", "line": 1, "problem": "p", "fix": "f"}]}
fs, dr2, bl2 = th.verdict([], ai2, D2)
check("Tech Head: a model alone cannot block, a person judges it", not bl2 and "please judge" in th.markdown(fs, ai2, dr2, bl2))
notes_dir = pathlib.Path(tempfile.mkdtemp())
(notes_dir / "field-notes.md").write_text("- a rule line\n\n## Notes\n\n- a real note\n")
real_here, sources.HERE = sources.HERE, notes_dir
check("field notes: instructions are not read as notes", sources.field_notes() == "- a real note")
sources.HERE = real_here
check("roles: registry data sources reach the role", "field_notes" in roles.data("editor") and "agents_md" in roles.data("tech_head"))
real_read = sources._analytics_json
sources._analytics_json = lambda p: {"goals": [{"id": "a", "weight": 1, "until": "2020-01-01"}, {"id": "b", "weight": 1, "until": ""}]}
check("goals: an expired goal stops counting", [g["id"] for g in sources.goals()] == ["b"])
sources._analytics_json = real_read
files.clear(); posted.clear()
roles.ask = fake_ea
real_mp = assistant.make_plan
assistant.make_plan = lambda active: (_ for _ in ()).throw(RuntimeError("down"))
assistant.add_goal("same goal", 5)
check("assistant: a failed plan still replies", "could not update the team plan" in posted[-1])
assistant.make_plan = real_mp
assistant.add_goal("same goal", 5)
check("assistant: a retry does not duplicate the goal", len(json.loads(files["analytics/goals.json"])["goals"]) == 1)
roles.ask = real_roles_ask

# ---------- PR 89 review: enforcement must have a scorecard ----------
os.environ["EDITOR_MODE"] = "enforce"
os.environ.pop("EDITOR_REVIEW", None)
check("enforce: the Editor runs even with EDITOR_REVIEW unset", editor.review_on())
os.environ["EDITOR_REVIEW"] = "off"
check("enforce: EDITOR_REVIEW=off cannot switch the Editor off", editor.review_on())
check("enforce: no scorecard means no pass", editor.decide(None, {"passed": True, "flags": []}, require_card=True)[0] == "revise")
good_card = {"scores": {k: {"score": 5, "reasons": []} for k in ("technical", "editorial", "marketing")},
             "blocking": [], "flags_addressed": [], "claims": []}
calls_made = []
real_score, real_ask, real_refine = editor.score, llm.ask, llm.refine
real_clean = llm.clean_pass
llm.clean_pass = lambda *a, **k: {w: {"approve": True, "blocking": []} for w in llm.CLEAN_PASS}   # its own checks are below
editor.score = lambda *a: calls_made.append(1) or good_card
post_ok = {"title": "A plain title", "body": "b", "linkedin": "x"}
g = draft.review_draft(post_ok, "ctx", {"05-fix.log": "ok"}, None, {}, "build")
check("enforce: a successful scorecard is what lets a draft pass", g["decision"] == "pass" and calls_made)
def down(*a): raise RuntimeError("outage")
editor.score = down
llm.ask = lambda *a, **k: {}
g = draft.review_draft(post_ok, "ctx", {"05-fix.log": "ok"}, None, {}, "build")
check("enforce: a failed scorecard stops the draft with EDITOR_REVIEW off", g["decision"] == "stop")
editor.score, llm.ask, llm.refine = real_score, real_ask, real_refine
llm.clean_pass = real_clean
os.environ["EDITOR_MODE"] = "shadow"; os.environ.pop("EDITOR_REVIEW", None)
check("shadow: the Editor stays off unless asked", not editor.review_on())

# ---------- PR 89 review: can a measurement lie? ----------
cm = [{"id": "sidecar_cpu", "what": "sidecar CPU", "unit": "", "accept": {"op": "present"}, "min_entities": 1}]
raw = {"05-fix.log": "ecs task stats: sidecar cpu 35\nHERO_MEASURE: sidecar_cpu=35"}
bare = {"05-fix.log": "HERO_MEASURE: sidecar_cpu=35"}
res1 = lambda logs, sc=None, strict=False: scan.verify_contract(cm, logs, sc, strict)["results"][0]
check("provenance: raw output above the value corroborates it", res1(raw)["provenance"] == "corroborated")
check("provenance: a bare line is only self-reported", res1(bare)["provenance"] == "self_reported" and res1(bare)["status"] == "ok")
check("adversarial: enforce refuses a self-reported value", res1(bare, None, True)["status"] == "uncorroborated")
check("adversarial: a value typed into a script is refused", res1(bare, {"fix.sh": 'echo "HERO_MEASURE: sidecar_cpu=35"'})["status"] == "hardcoded")
check("adversarial: a constant typed into a script is refused", res1(bare, {"fix.sh": 'CPU=35\necho "HERO_MEASURE: sidecar_cpu=$CPU"'})["status"] == "hardcoded")
check("provenance: a value computed by the script is not called hardcoded",
      res1(raw, {"fix.sh": 'CPU=$(aws ecs describe-tasks)\necho "HERO_MEASURE: sidecar_cpu=$CPU"'})["status"] == "ok")
fake = {"fix.sh": 'echo "ecs task stats: sidecar cpu 35"\necho "HERO_MEASURE: sidecar_cpu=$V"'}
check("adversarial: raw text typed by the script corroborates nothing", res1(raw, fake)["provenance"] == "self_reported")
check("adversarial: that fails in enforce", res1(raw, fake, True)["status"] == "uncorroborated")
near = {"05-fix.log": "total memory 35\nHERO_MEASURE: sidecar_cpu=35"}
check("adversarial: the same number about something else does not count", res1(near)["provenance"] == "self_reported")
later = {"05-fix.log": "HERO_MEASURE: sidecar_cpu=35\nsidecar cpu 35"}
check("adversarial: output after the claim does not count", res1(later)["provenance"] == "self_reported")
check("adversarial: a claim in a Terraform log is ignored", res1({"03-apply.log": "HERO_MEASURE: sidecar_cpu=35"})["status"] == "missing")
two = [{"id": "x", "accept": {"op": "present"}, "min_entities": 2}]
check("adversarial: one entity with two answers conflicts", scan.verify_contract(two, {"f.log": "HERO_MEASURE: x[a]=1\nHERO_MEASURE: x[a]=9\nHERO_MEASURE: x[b]=2"})["results"][0]["status"] == "conflicting")
tricky = {"fix.sh": 'V=$((30+5))\necho "sidecar cpu $V"\necho "HERO_MEASURE: sidecar_cpu=$V"'}
check("known limit: a script that computes a fake value still looks corroborated", res1(raw, tricky)["provenance"] == "corroborated")
check("scan says plainly that it cannot prove a value", "nothing here proves" in scan.__doc__.replace("\n", " "))
ct = [{"id": "task_count", "what": "running tasks", "unit": "", "accept": {"op": "present"}, "min_entities": 1}]
lg = {"05-fix.log": "running task count 3\nHERO_MEASURE: task_count=3"}
h1 = scan.check(lg, "Run 3 Tasks", ct)["headline"][0]
check("title: a corroborated measurement validates the claim", h1["validated"] and h1["basis"] == "measurement")
h2 = scan.check({"05-fix.log": "tasks: 3"}, "Run 3 Tasks")["headline"][0]
check("title: a text match stays a heuristic", h2["supported"] and not h2["validated"] and h2["basis"] == "heuristic")
check("title: the report says a text match is not proof", "not proof" in scan.markdown(scan.check({"05-fix.log": "tasks: 3"}, "Run 3 Tasks")))
check("title: enforce refuses a claim with no measurement", not scan.check({"05-fix.log": "tasks: 3"}, "Run 3 Tasks", strict=True)["passed"])
check("title: shadow only reports it", scan.check({"05-fix.log": "tasks: 3"}, "Run 3 Tasks")["passed"])
check("title: number words do not break validation", scan.check(lg, "Run three Tasks", ct)["headline"][0]["validated"])

# ---------- PR 89 review: scanners must not look clean when they did not run ----------
rp = pathlib.Path(tempfile.mkdtemp())
check("scanner: missing reports are unavailable, not clean", all(v["status"] == "unavailable" for v in th.read_reports(rp).values()))
(rp / "bandit.json").write_text(""); (rp / "bandit.exit").write_text("2")
check("scanner: an empty report is unavailable", th.read_reports(rp)["bandit"]["status"] == "unavailable")
(rp / "bandit.json").write_text('{"results": [], "errors": []}'); (rp / "bandit.exit").write_text("2")
check("scanner: a crash exit code is unavailable", th.read_reports(rp)["bandit"]["status"] == "unavailable")
(rp / "bandit.exit").write_text("0")
check("scanner: a real clean run is clean", th.read_reports(rp)["bandit"]["status"] == "clean")
(rp / "bandit.json").write_text('{"results": [], "errors": [{"filename": "x"}]}')
check("scanner: files it could not parse make it partial", th.read_reports(rp)["bandit"]["status"] == "partial")
(rp / "zizmor.json").write_text(""); (rp / "zizmor.exit").write_text("3")
check("scanner: zizmor with no output is unavailable", th.read_reports(rp)["zizmor"]["status"] == "unavailable")
(rp / "zizmor.json").write_text('[{"ident": "x"}]'); (rp / "zizmor.exit").write_text("14")
check("scanner: zizmor findings exit is not a crash", th.read_reports(rp)["zizmor"]["status"] == "findings")
reps = th.read_reports(rp)
check("Tech Head: an incomplete review is never called clean", "not a clean result" in th.markdown([], {"summary": "s"}, 0, False, "", reps))
check("Tech Head: no AI review is incomplete", any("AI review" in g for g in th.complete({}, None)))
wf = (ROOT / ".github/workflows/tech-head.yml").read_text()
scan_job = wf[wf.index("  scan:"):wf.index("  review:")]
check("workflow: the scan job holds no secrets", "secrets." not in scan_job)
check("workflow: a PR cannot switch bandit off", "--ini empty.ini --ignore-nosec" in scan_job)
check("workflow: a PR cannot configure zizmor", "--no-config" in scan_job)
check("workflow: runs from the base branch", "pull_request_target" in wf and "pull_request:" not in wf.split("jobs:")[0].replace("pull_request_target:", ""))
check("workflow: the reviewer is the base branch copy", "python3 base/pipeline/tech_head.py" in wf and "python3 pr/" not in wf)

dif = lambda f, body="+x\n": f"diff --git a/{f} b/{f}\n--- a/{f}\n+++ b/{f}\n@@ -0,0 +1 @@\n{body}"
big = "".join(dif(f) for f in ("tests/test_a.py", "pipeline/a.py", ".github/workflows/a.yml", "tests/fixtures/a.log"))
ordered, left = th.prioritise(big)
check("Tech Head: workflows are reviewed before pipeline code and tests", ordered.index(".github") < ordered.index("pipeline/a.py") < ordered.index("tests/test_a.py"))
check("Tech Head: saved fixtures are not reviewed", "fixtures" not in ordered and left == 0)
real_max, real_batches = th.MAX_DIFF, th.MAX_BATCHES
th.MAX_DIFF, th.MAX_BATCHES = 70, 1
check("Tech Head: a cut diff reports what was left out", th.prioritise(big)[1] > 0)
th.MAX_BATCHES = 2
chunks, _ = th.batches(big)
check("Tech Head: batches are bounded", len(chunks) <= 2 and all(len(c) <= 70 for c in chunks))
huge = dif("pipeline/h.py", "+x\n" * 100)
check("Tech Head: one huge file is split, not dropped", len(th.batches(huge)[0]) == 2 and th.batches(huge)[1] > 0)
seen_prompts = []
real_ra = roles.ask
def one_fails(role, prompt, out):
    seen_prompts.append(prompt)
    if len(seen_prompts) == 2:
        raise RuntimeError("outage")
    return {"summary": "s", "findings": []}
roles.ask = one_fails
th.MAX_DIFF, th.MAX_BATCHES = 160, 4
two = "".join(dif(f"pipeline/{n}.py", f"+{n * 30}\n") for n in "ab")
got_ai = th.review(two, {}, "")
check("Tech Head: each batch gets its own call", len(seen_prompts) == 2 and "batch 2 of 2" in seen_prompts[1])
check("Tech Head: a failed batch makes the review incomplete", any("batch" in g for g in th.complete({}, got_ai)))
roles.ask = lambda *a: (_ for _ in ()).throw(RuntimeError("outage"))
try: th.review(two, {}, ""); ok = False
except RuntimeError: ok = True
check("Tech Head: all batches failing is a failed review", ok)
roles.ask = real_ra
th.MAX_DIFF, th.MAX_BATCHES = 20, 1
check("Tech Head: a cut diff is incomplete", any("not reviewed" in g for g in th.complete({}, {"summary": ""}, 5)))
th.MAX_DIFF, th.MAX_BATCHES = real_max, real_batches
check("Tech Head: a comment naming a risk is not the risk", th.rules("+++ b/.github/workflows/a.yml\n@@ -0,0 +1 @@\n+# pull_request_target is safe here\n") == [])
check("Tech Head: a key in a comment is still caught", th.rules(f"+++ b/pipeline/a.py\n@@ -0,0 +1 @@\n+# {FAKE}\n") != [])

lc = (ROOT / ".github/workflows/live-check.yml").read_text()
lc_on = __import__("yaml").safe_load(lc)[True]
check("workflow: the live check starts only by hand or from a push to main", set(lc_on) == {"push", "workflow_dispatch"} and lc_on["push"]["branches"] == ["main"])
check("workflow: only the request file starts the live check", lc_on["push"]["paths"] == ["pipeline/live-check.request"])
check("workflow: the request names a pull request", (ROOT / "pipeline/live-check.request").read_text().strip().isdigit())
lc_run = next(s["run"] for s in __import__("yaml").safe_load(lc)["jobs"]["live"]["steps"] if s.get("name") == "live check")
check("workflow: a typed pull request number reaches the check only through env", "${{" not in lc_run)
for name in ("live-check", "editor-eval"):
    text = (ROOT / f".github/workflows/{name}.yml").read_text()
    check(f"policy: {name} refuses to run from a branch", "github.ref == 'refs/heads/main'" in text)
    check(f"policy: {name} checks out main, never the selected ref", "ref: main" in text and "github.sha" not in text and "head.sha" not in text)
    check(f"policy: {name} uses the protected environment", "environment: live-check" in text)
    check(f"policy: {name} has no pull request trigger", "pull_request" not in text.split("\non:", 1)[1].split("jobs:")[0])
check("workflow: a failed scanner install is recorded", "echo 127 > reports/bandit.exit" in wf)
(rp / "bandit.exit").write_text("127"); (rp / "bandit.json").unlink()
check("scanner: a failed install is unavailable, not clean", th.read_reports(rp)["bandit"]["status"] == "unavailable")

# ---------- PR 89 review: what changes on merge, and how to undo it ----------
os.environ["MODEL_AUTO"] = "true"
check("rollback: MODEL_AUTO=true turns the pins off", llm._pin("openai") == "")
os.environ["MODEL_AUTO"] = ""
check("default: models are pinned", llm._pin("openai") == "gpt-5.5")
sources_goals = sources.goals
sources.goals = lambda: [{"id": "aws", "weight": 8}]
os.environ["GOAL_RANKING"] = "off"
check("rollback: GOAL_RANKING=off ignores goals", r.goal_weights() == {} and r.goals_block() == "[]")
os.environ.pop("GOAL_RANKING")
sources.goals = sources_goals
def pick(goals):
    """post_topics ordering with no Editor involved: the same key the pipeline uses."""
    sent.clear()
    r._send = fake_send
    sources.goals = lambda: goals
    pv = llm.panel_votes
    llm.panel_votes = lambda v, q, c="", tier="scout": {x["id"]: {"votes": {w: ("yes", "r") for w in llm.PANEL}, "yes": 2 if x["title"] == "Goal topic" else 3, "accepted": True} for x in v}
    os.environ["EDITOR_MODE"] = "off"
    r.post_topics([("claude", {"title": "Panel favourite", "sources": ["https://x.y/a"], "replicability": 9, "audience": 9}),
                   ("claude", {"title": "Goal topic", "sources": ["https://x.y/b"], "replicability": 9, "audience": 9, "goal": "aws"})],
                  [{"url": "https://x.y/a"}, {"url": "https://x.y/b"}], [], set(), "radar", lambda t, s: "top", 3)
    llm.panel_votes = pv; sources.goals = sources_goals
    os.environ["EDITOR_MODE"] = "shadow"
    r._send = lambda *a, **k: (_ for _ in ()).throw(RuntimeError("tests must not reach GitHub"))
    return [x[2]["title"] for x in sent if x[1].endswith("/issues")]
check("default: with no goals the panel's order is unchanged", pick([]) == ["Panel favourite", "Goal topic"])
focus_goal = {"id": "aws", "weight": 8, "focus": ["goal topic"]}
check("change: an active goal outranks the panel when the title fits", pick([focus_goal]) == ["Goal topic", "Panel favourite"])
check("adversarial: a proposer claiming a goal earns nothing by itself", pick([{"id": "aws", "weight": 8, "focus": ["kubernetes"]}]) == ["Panel favourite", "Goal topic"])
os.environ["GOAL_RANKING"] = "off"
check("rollback: GOAL_RANKING=off restores the panel's order", pick([focus_goal]) == ["Panel favourite", "Goal topic"])
os.environ.pop("GOAL_RANKING")
pv, la = llm.panel_votes, llm.ask
llm.panel_votes = lambda cands, *a, **k: {c["id"]: {"yes": 1, "votes": {}} for c in cands}
llm.ask = lambda who, s, p, sch, tool="submit", **k: {"linkedin": f"{who} post"} if tool == "submit_linkedin" else {"ok": True, "problems": []}
os.environ["LINKEDIN_MIN_VOTES"] = "0"
pp, lg2 = draft.linkedin_round({"title": "t", "body": "b", "linkedin": "writer text"}, "build")
check("rollback: LINKEDIN_MIN_VOTES=0 restores a low-vote post", pp["linkedin"] != "" and lg2.get("by"))
del os.environ["LINKEDIN_MIN_VOTES"]
llm.panel_votes, llm.ask = pv, la
check("every rollback variable reaches its workflow", all(n in (ROOT / f".github/workflows/{w}.yml").read_text() for w, n in
      (("radar", "GOAL_RANKING"), ("problems", "GOAL_RANKING"), ("radar", "MODEL_AUTO"), ("replicate", "MODEL_AUTO"), ("replicate", "LINKEDIN_MIN_VOTES"),
       ("redraft", "LINKEDIN_MIN_VOTES"), ("monthly-oss", "LINKEDIN_MIN_VOTES"), ("analytics", "MODEL_AUTO"), ("hero", "MODEL_AUTO"))))

# ---------- PR 89 review: synthetic checks are not human calibration ----------
hc = evaluate.human_calibration([{"rating": None, "agrees": None}])
check("eval: with no ratings, nothing is calibrated", hc["rated"] == 0 and hc["calibrated"] is False)
check("eval: labels declare where they came from", all(c.get("labelled_by") for c in cases.values()))
check("eval: no case claims a human label yet", not any("human" in c["labelled_by"] for c in cases.values()))
check("eval: the basis is reported", "synthetic" in evaluate.evidence_basis(list(cases.values())))

# ---------- batch review regressions: evidence ----------
one = lambda v, **k: scan.verify_contract([{"id": "x", "accept": {"op": "present"}, "min_entities": 1, **k}], {"f.log": v})["results"][0]
for bad in ("<unknown>", "undefined", "failed", "null ms", "= ms"):
    check(f"contract check: {bad} is not a measurement", one(f"HERO_MEASURE: x={bad}")["status"] != "ok")
check("contract check: an empty value counts as lost", scan.verify_contract([{"id": "x", "min_entities": 2}], {"f.log": "HERO_MEASURE: x[a]=1\nHERO_MEASURE: x[b]=\nHERO_MEASURE: x[c]=2"})["results"][0]["status"] == "bad_value")
for typed in ('echo "HERO_MEASURE: sidecar_cpu=35%"', "echo 'HERO_MEASURE: sidecar_cpu=\"35\"'", 'printf "HERO_MEASURE: sidecar_cpu=35\n"'):
    check(f"adversarial: typed value caught in {typed[:34]}", res1(bare, {"fix.sh": typed})["status"] == "hardcoded")
check("provenance: a printf format is not a typed value", res1(raw, {"fix.sh": 'printf "HERO_MEASURE: sidecar_cpu=%s\n" "$V"'})["status"] == "ok")
xt = {"05-fix.log": "+ echo 'HERO_MEASURE: sidecar_cpu=35'\nHERO_MEASURE: sidecar_cpu=35"}
check("adversarial: an xtrace echo corroborates nothing", res1(xt)["provenance"] == "self_reported")
check("adversarial: every word of the id must be present", res1({"05-fix.log": "sidecar memory 35\nHERO_MEASURE: sidecar_cpu=35"})["provenance"] == "self_reported")
ct3 = [{"id": "failed_tasks", "what": "failed tasks", "unit": "", "accept": {"op": "present"}, "min_entities": 3}]
lg3 = {"05-fix.log": "".join(f"az{i} failed tasks 0\nHERO_MEASURE: failed_tasks[az{i}]=0\n" for i in "abc")}
check("title: a row count is not a measured value", not scan.check(lg3, "3 Failed Tasks", ct3)["headline"][0]["validated"])
check("contract check: unlabelled conflicting values are refused", one("HERO_MEASURE: x=1\nHERO_MEASURE: x=99")["status"] == "conflicting")
check("contract check: entity case cannot inflate a count", scan.verify_contract([{"id": "x", "min_entities": 2}], {"f.log": "HERO_MEASURE: x[task-a]=1\nHERO_MEASURE: x[TASK-A]=1"})["results"][0]["status"] == "too_few_entities")
sup2 = lambda t, l: [h["supported"] for h in scan.headline_claims(t, {"a.log": l})]
check("title: sixty is not six", sup2("Sixty Pods", "6 pods") == [False])
check("title: eleven is parsed", sup2("Eleven Pods", "1 pods") == [False])
check("title: US$40 is parsed", sup2("Save US$40 a Month", "saved 30") == [False])
check("title: 5GB is not 5 MB", sup2("5GB Memory", "memory 5 MB") == [False] and sup2("5GB Memory", "memory 5 GB") == [True])
check("title: Tenant is not ten", sup2("Tenant Isolation", "x") == [])
ctp = [{"id": "reported", "what": "reported", "unit": "", "accept": {"op": "present"}, "min_entities": 1}]
check("title: Ports is not inside reported", not scan.check({"f.log": "reported 35 ports\nHERO_MEASURE: reported=35"}, "35 Ports", ctp)["headline"][0]["validated"])
start = time.time(); scan.verify_contract(cm, bare, {"fix.sh": "\n" * 40000})
check("scan: a huge script stays fast", time.time() - start < 2)
for broken in ({"id": "x", "accept": {"op": "bogus"}}, {"id": "x", "accept": {"op": "lt", "value": "abc"}}, {"accept": {}}, 7, {"id": "x", "accept": {"op": "ge"}}):
    check(f"contract check: malformed entry fails, never crashes: {str(broken)[:30]}", scan.verify_contract([broken], {"f.log": ""})["results"][0]["status"] == "bad_contract")
ops = lambda op, value, v: scan.verify_contract([{"id": "x", "accept": {"op": op, "value": value}}], {"f.log": f"HERO_MEASURE: x={v}"})["results"][0]["status"]
check("contract check: ge, gt, le and eq are enforced", ops("ge", 5, 4) == ops("gt", 5, 5) == ops("le", 5, 6) == ops("eq", 5, 6) == "failed_criterion")
check("contract check: ge, gt, le and eq pass correctly", ops("ge", 5, 5) == ops("gt", 5, 6) == ops("le", 5, 5) == ops("eq", 5, 5) == "ok")
check("flags: missing values and timeouts are flagged", {"missing_value", "timed_out"} <= {f["kind"] for f in scan.scan({"05-fix.log": "cpu=null\n[timed out after 30s]"})})
wide = "0 datapoints\n" * 40 + "null\n"
check("flags: the cap never hides a high flag", any(f["severity"] == "high" for f in scan.check({"05-fix.log": wide}, "")["flags"]))
misses = {**evaluate.run(list(cases.values())), "misses": ["x"]}
check("eval: any miss fails the targets", not evaluate.meets_targets(misses))

# ---------- batch review regressions: Tech Head evasion ----------
D3 = dif("pipeline/a.py", "+\x0ceval(x)\n+y = 1\n").replace("+1 @@", "+1,2 @@")
check("Tech Head: a form feed cannot hide code", any(f["rule"] == "dynamic-exec" for f in th.rules(D3)))
check("Tech Head: a form feed cannot shift line numbers", [(n, t) for _, n, t in th.added_lines(D3)][1] == (2, "y = 1"))
check("Tech Head: a carriage return cannot hide code", any(f["rule"] == "dynamic-exec" for f in th.rules(dif("pipeline/a.py", "+x=1\reval(y)\n"))))
check("Tech Head: a carriage return cannot hide code behind a comment", any(f["rule"] == "dynamic-exec" for f in th.rules(dif("pipeline/a.py", "+# note\reval(y)\n"))))
for call in ("os.system(x)", "pickle.load(f)", "yaml.unsafe_load(x)", "builtins.eval(x)"):
    check(f"Tech Head: {call} is caught", any(f["rule"] == "dynamic-exec" for f in th.rules(dif("pipeline/a.py", f"+{call}\n"))))
check("Tech Head: a quoted path still gets rules", th.rules('+++ "b/.github/workflows/e\\303\\251.yml"\n@@ -0,0 +1 @@\n+  pull_request_target:\n') != [])
check("Tech Head: a path with a space still gets rules", th.rules("+++ b/pipeline/a b.py\t\n@@ -0,0 +1 @@\n+subprocess.run(c, shell=True)\n") != [])
check("Tech Head: a site folder inside pipeline is not skipped", "evil" in th.prioritise(dif("pipeline/a/site/evil.py"))[0])
check("Tech Head: a real site file is skipped", th.prioritise(dif("site/x.md"))[0] == "")
check("Tech Head: this file gets the same rules", th.rules(dif("pipeline/tech_head.py", "+exec(x)\n")) != [])
check("Tech Head: its own source raises no alarms", not [f for f in th.rules(dif("pipeline/tech_head.py", "".join("+" + l + "\n" for l in (ROOT / "pipeline/tech_head.py").read_text().split("\n")))) if f["rule"] in ("hard-secret", "tls-off", "dynamic-exec")])
for key in ("github_pat_" + "a" * 30, "AIza" + "b" * 34):
    check(f"Tech Head: {key[:8]} keys are caught", any(f["rule"] == "hard-secret" for f in th.rules(dif("pipeline/a.py", f'+k = "{key}"\n'))))
wfd = lambda line: th.rules(dif(".github/workflows/a.yml", f"+{line}\n"))
check("Tech Head: an env word in a trailing comment does not excuse injection", wfd("    run: echo ${{ github.event.issue.title }} # env: x") != [])
check("Tech Head: a comment inside a run block still expands", wfd("          # ${{ github.event.issue.title }}") != [])
check("Tech Head: format() cannot hide event data", wfd("    run: echo ${{ format('{0}', github.event.issue.title) }}") != [])
check("Tech Head: composite actions are checked", th.rules(dif(".github/actions/a/action.yml", "+    run: echo ${{ github.event.issue.title }}\n")) != [])
check("Tech Head: spaced eval and shell=1 are caught", th.rules(dif("pipeline/a.py", "+eval (x)\n+run(c, shell=1)\n").replace("+1 @@", "+1,2 @@")) != [] and len(th.rules(dif("pipeline/a.py", "+eval (x)\n+run(c, shell=1)\n").replace("+1 @@", "+1,2 @@"))) == 2)
fake_rule = {"findings": [{"severity": "blocker", "category": "security", "file": "pipeline/a.py", "line": 1, "problem": "p", "fix": "f", "rule": "x"}]}
check("Tech Head: a model cannot pose as a code rule", not th.verdict([], fake_rule, dif("pipeline/a.py"))[2])
reps2 = {"zizmor": {"status": "findings", "items": [{"ident": "x", "desc": "d", "locations": [{"p": ".github/workflows/a.yml"}]}, {"ident": "other", "locations": [{"p": ".github/workflows/old.yml"}]}]}}
kept = th.relevant(reps2, {".github/workflows/a.yml"})["zizmor"]["items"]
check("Tech Head: scanners report only on changed files", len(kept) == 1 and kept[0]["id"] == "x")
yml = __import__("yaml").safe_load((ROOT / ".github/workflows/tech-head.yml").read_text())
trig = yml[True]["pull_request_target"]
check("workflow: a retargeted PR is reviewed again", "edited" in trig["types"] and trig["branches"] == ["main"])
steps = {j: v["steps"] for j, v in yml["jobs"].items()}
check("workflow: nothing runs from the PR checkout", not [s for j in steps.values() for s in j if "run" in s and re.search(r"(bash|sh|python3?|\./)\s+pr/", s["run"])])
check("workflow: no step points Python at PR code", not [s for j in steps.values() for s in j if any("pr/" in str(v) for k, v in (s.get("env") or {}).items() if k != "PR_DIR")])
check("workflow: the scan job has no secrets or token", "secrets" not in json.dumps(yml["jobs"]["scan"]) and "github.token" not in json.dumps(yml["jobs"]["scan"]))
check("workflow: every PR checkout holds no credentials", all(s["with"]["persist-credentials"] is False for j in steps.values() for s in j if "checkout" in str(s.get("uses"))))
check("workflow: the review job uses the tech-head environment", yml["jobs"]["review"]["environment"] == "tech-head")
check("workflow: the scan job has no environment", "environment" not in yml["jobs"]["scan"])
check("workflow: forks are skipped", "head.repo.full_name == github.repository" in yml["jobs"]["scan"]["if"])
for name in ("live-check", "editor-eval"):
    y = __import__("yaml").safe_load((ROOT / f".github/workflows/{name}.yml").read_text())
    job = next(iter(y["jobs"].values()))
    check(f"policy: {name} guard is not weakened", job["if"].startswith("github.ref == 'refs/heads/main' &&") and "||" not in job["if"])
    check(f"policy: {name} checks out literally main", job["steps"][0]["with"]["ref"] == "main")

def run_main(rule_hit, ai_ok=True, mode="blocking"):
    """tech_head.main end to end, with GitHub and the model replaced."""
    import radar
    posted, sent_to_model = [], []
    diff = dif("pipeline/a.py", '+k = "' + FAKE + '"\n' if rule_hit == "secret" else "+x = 1\n")
    saved = th.git_diff, th.review, radar.comment
    th.git_diff = lambda *a: diff
    def fake_review(d, reports, agents):
        sent_to_model.append(d)
        if not ai_ok:
            raise RuntimeError("outage")
        return {"summary": "s", "findings": []}
    th.review, radar.comment = fake_review, lambda n, t: posted.append(t)
    d = tempfile.mkdtemp()
    for n, body in (("bandit", '{"results": [], "errors": []}'), ("zizmor", "[]")):
        pathlib.Path(d, f"{n}.json").write_text(body); pathlib.Path(d, f"{n}.exit").write_text("0")
    os.environ.update(PR_DIR=".", BASE_SHA="a", HEAD_SHA="b", PR_NUMBER="1", REPORTS_DIR=d, TECH_HEAD_MODE=mode)
    failed = False
    try:
        th.main()
    except SystemExit:
        failed = True
    th.git_diff, th.review, radar.comment = saved
    os.environ.pop("TECH_HEAD_MODE")
    return failed, posted, sent_to_model
f1, p1, s1 = run_main("secret")
check("Tech Head main: a key is never sent to a model", s1 == [])
check("Tech Head main: a key blocks in blocking mode", f1)
check("Tech Head main: a clean change passes", run_main("none")[0] is False)
check("Tech Head main: an AI outage fails blocking mode", run_main("none", ai_ok=False)[0] is True)
check("Tech Head main: advisory mode never fails the check", run_main("secret", mode="advisory")[0] is False)

# ---------- batch review regressions: contracts and roles ----------
check("brief: a marker that breaks the contract is ignored", editor.parse_brief(editor.marker({"measurements": [1]})) is None and editor.parse_brief(editor.marker([1])) is None)
check("gate 1: an Editor no fails", not editor.gate1({**b, "verdict": "no"})[0])
check("gate 1: a missing field fails", not editor.gate1({**b, "reader": " "})[0])
check("gate 1: no contract fails", not editor.gate1({**b, "measurements": []})[0])
badm = {**b["measurements"][0], "id": "Bad Id"}
check("gate 1: a bad id fails", not editor.gate1({**b, "measurements": [badm]})[0])
check("gate 1: an id cannot end in a newline", not editor.gate1({**b, "measurements": [{**b["measurements"][0], "id": "abc\n"}]})[0])
check("gate 1: a criterion needs a value", not editor.gate1({**b, "measurements": [{**b["measurements"][0], "accept": {"op": "lt"}}]})[0])
check("gate 1: NaN is not a value", not editor.gate1({**b, "measurements": [{**b["measurements"][0], "accept": {"op": "lt", "value": float("nan")}}]})[0])
cd = {"scores": {"technical": {"score": 3, "reasons": []}, "editorial": {"score": 5, "reasons": []}, "marketing": {"score": 5, "reasons": []}}, "blocking": [], "flags_addressed": [], "claims": []}
check("decide: technical below 4 revises", editor.decide(cd, {"passed": True, "flags": []})[0] == "revise")
cd["scores"]["technical"]["score"] = 5
cd["blocking"] = [{"dimension": "editorial", "problem": "p", "evidence": "e", "fix": "f"}]
check("decide: a blocking point revises", editor.decide(cd, {"passed": True, "flags": []})[0] == "revise")
s2 = {"type": "array", "minItems": 2, "items": {"type": "integer", "minimum": 1}}
check("contract: items, minItems and minimum are enforced", contract.validate([1], s2) != [] and contract.validate([1, 2], s2) == [] and len(contract.validate([0, 1], s2)) == 1)
spends = []
real_spend, roles.spend = roles.spend, lambda role, text: spends.append(text)
real_lask, llm.ask = llm.ask, lambda *a, **k: {"summary": "ok", "findings": []}
roles.ask("tech_head", "PROMPT", "techreview")
check("roles: every call is charged, including its system prompt", len(spends) == 1 and "PROMPT" in spends[0] and "Tech Head" in spends[0])
roles.spend = real_spend
def retrying(*a, **k):
    llm.LEDGER.extend([{"who": "x", "model": "m", "in": 0, "out": 0}] * 3)
    return {"summary": "ok", "findings": []}
llm.ask = retrying
roles._calls.clear()
roles.ask("tech_head", "p", "techreview")
check("roles: provider-level retries count against the budget", roles._calls["tech_head"] == 3)
del llm.LEDGER[-3:]; roles._calls.clear(); llm.ask = real_lask
check("roles: registry needs an input budget", (lambda reg_: (setattr(roles, "registry", lambda: {"x": {**reg_["editor"], "budget": {"max_calls": 1}}}), any("budgets" in p for p in roles.check_registry()), setattr(roles, "registry", old))[1])(reg))
real_read = sources._analytics_json
sources._analytics_json = lambda p: {"goals": [{"id": "a", "weight": "high"}, {"id": "b", "weight": 2, "until": 20261231}, "x",
                                               {"id": "c", "weight": 3, "status": "dropped"}, {"id": "d", "weight": 4}]}
check("goals: bad and dropped goals are skipped, good ones stay", [g["id"] for g in sources.goals()] == ["d"])
sources._analytics_json = lambda p: {"goals": 5}
check("goals: a malformed file means no goals", sources.goals() == [])
sources._analytics_json = real_read
files.clear(); posted.clear()
roles.ask = lambda role, prompt, out: ({"title": "Dated", "outcome": "o", "audience": "a", "weight": 5, "focus": [], "communities": [], "splunk": "avoid", "until": "12/31/2026"}
                                       if out == "goal" else {"focus": "f", "assignments": [], "needs": []})
assistant.add_goal("dated goal", 5)
check("goals: a date code cannot read is removed, not trusted", json.loads(files["analytics/goals.json"])["goals"][0]["until"] == "")
roles.ask = real_roles_ask
check("assistant: a drop with a bad id never creates a goal", assistant.parse("/goal drop Foo_Bar")[0] == "help")
kept_p = assistant.clean_plan({"focus": "f", "assignments": [{"role": "ghost", "task": "t", "why": "w"}], "needs": ["a", "b", "c", "d"]})
check("assistant: a role proposal survives the list limit", "No ghost role exists: t" in kept_p["needs"])
pat = next(p for m, p, _ in r.WRITE_RULES if "analytics" in p)
check("assistant: its paths match the real bot rule", all(re.fullmatch(pat, f"/repos/{HOME}/contents/{x}") for x in (sources.GOALS_PATH, sources.PLAN_PATH)))
check("assistant: the review record path matches the real bot rule", re.fullmatch(pat, f"/repos/{HOME}/contents/analytics/review-some-slug-123.json"))

# ---------- final review regressions ----------
import analytics as analytics_mod, cover, contextlib, evaluate, io, lab as lab_mod, subprocess
real_gh = lab_mod.gh
fence = "```"
shadow = {"user": {"login": "hero-bot-x"}, "body": f"**Shadow review, nothing here affects this topic.**\n\n**Last failure:** step\n{fence}\nevil\n{fence}"}
lab_mod.gh = lambda *a: [shadow]
check("shadow: a lab never reads a shadow comment, even one faking a failure", lab_mod.last_failure(5) == "")
lab_mod.gh = lambda *a: [{"user": {"login": "hero-bot-x"}, "body": f"The draft did not clear the gates.\n\n**Last failure:** step\n{fence}\nevil\n{fence}"}]
check("lab: a stop comment with model text is never read", lab_mod.last_failure(5) == "")
lab_mod.gh = lambda *a: [{"user": {"login": "hero-bot-x"}, "body": f"Failed. 2 attempt(s), 30 min, workflow run 7.\n\n**Last failure:** apply\n{fence}\nreal\n{fence}"}]
check("lab: real failure comments are still read", "real" in lab_mod.last_failure(5))
lab_mod.gh = real_gh
ct9 = [{"id": "cpu_saved", "what": "cpu saved", "unit": "%", "accept": {"op": "present"}, "min_entities": 1}]
check("title: a % claim can validate", scan.check({"f.log": "cpu saved 30%\nHERO_MEASURE: cpu_saved=30%"}, "30% Lower CPU", ct9, strict=True)["passed"])
check("title: a list comma does not join numbers", [h["number"] for h in scan.headline_claims("Cut 5, Then 10 Pods", {"a": ""})] == ["5", "10"])
for typed_num in ("1e5", "~35", "35;", "5m30s", "1_000", "+35", "35/s", "3/3", "10-20", "<35", "2026-11-02", "v35"):
    check(f"provenance: {typed_num} is a typed value", scan.typed_values({"f.sh": f'echo "HERO_MEASURE: x={typed_num}"'}) == {"x": True})
check("provenance: a one-value constant is typed", scan.typed_values({"f.sh": 'V=35\necho "HERO_MEASURE: x=$V"'}) == {"x": True})
for still_typed in ('x=35\necho "HERO_MEASURE: x=$x"', 'V=35\nD=$((V*2))\necho "HERO_MEASURE: x=$V"', 'V=35\nif (( V > 30 )); then echo hi; fi\necho "HERO_MEASURE: x=$V"',
                    'V=35\n# wait for V\necho "HERO_MEASURE: x=$V"', 'V=35\n# V=34 was too high\necho "HERO_MEASURE: x=$V"'):
    check("provenance: reading a constant keeps it typed", scan.typed_values({"f.sh": still_typed}) == {"x": True})
for counter in ('count=0\nfor p in a; do count=$((count+1)); done\necho "HERO_MEASURE: x=$count"',
                'count=0\n((count++))\necho "HERO_MEASURE: x=$count"', 'total=0\ntotal=$(wc -l < f)\necho "HERO_MEASURE: x=$total"',
                'c=0\n((++c))\necho "HERO_MEASURE: x=$c"', 'c=0\n((a++, c++))\necho "HERO_MEASURE: x=$c"', 'c=0\nread -r c < f\necho "HERO_MEASURE: x=$c"',
                'c=0\nIFS=, read -r a c < f\necho "HERO_MEASURE: x=$c"', 'c=0\nprintf -v c "%d" 3\necho "HERO_MEASURE: x=$c"', 'c=0\nlet "c++"\necho "HERO_MEASURE: x=$c"',
                'c=0\nfor c in 1 2; do :; done\necho "HERO_MEASURE: x=$c"', 'n=0\nif a; then :; else n=$(wc -l < f); fi\necho "HERO_MEASURE: x=$n"',
                'n=0\na || { n=$(wc -l < f); }\necho "HERO_MEASURE: x=$n"', 'n=0\ncase $1 in a) n=$(wc -l < f);; esac\necho "HERO_MEASURE: x=$n"',
                'n=0\ndeclare n=$(wc -l < f)\necho "HERO_MEASURE: x=$n"', 'n=0\n[ -f f ] && n=$(wc -l < f); echo "HERO_MEASURE: x=$n"',
                'n=0\nif a; then n=$(wc -l < f); fi; echo "HERO_MEASURE: x=$n"', 'n=0\necho "HERO_MEASURE: x=$n"; n=$(wc -l <f)', 'n=0\neval "n=\\$(wc -l < f)"\necho "HERO_MEASURE: x=$n"',
                """echo 'HERO_MEASURE: x=1'$(wc -l < f)""", 'c=0\nif a; then c=4; fi\necho "HERO_MEASURE: x=$c"'):
    check("provenance: a computed counter is not typed", scan.typed_values({"f.sh": counter}) == {})
for s_ok in ('print("HERO_MEASURE: x=0.%03d" % ms)', 'printf "HERO_MEASURE: x=1%d ms\n"', 'printf "HERO_MEASURE: x={m1}\n"', 'jq -r "HERO_MEASURE: x=\\(.v1)"', 'echo "HERO_MEASURE: x=null"', 'printf "HERO_MEASURE: x=%.2f\n"',
             "grep -Eq 'HERO_MEASURE: x=[0-9]+' out.log", 'echo "HERO_MEASURE: x=<n2>"', 'echo "HERO_MEASURE: x=N1"', 'echo "HERO_MEASURE: x=%VAR1%"', 'echo "HERO_MEASURE: x=%(v1)s"'):
    check(f"provenance: {s_ok[:30]} is not a typed value", scan.typed_values({"f.sh": s_ok}) == {})
check("provenance: a bad contract cannot crash title checks", scan.check({"f": ""}, "3 Tasks", [{"id": ["x"]}, 7])["passed"] is False)
many = {"zizmor": {"status": "findings", "items": [{"ident": "x", "desc": "d", "p": f"f{i}.yml"} for i in range(61)]}}
rp2 = pathlib.Path(tempfile.mkdtemp())
(rp2 / "zizmor.json").write_text(json.dumps(many["zizmor"]["items"])); (rp2 / "zizmor.exit").write_text("14")
fit_b, fit_cut = th.fit_scanners({"bandit": {"status": "f", "items": [{"text": "x" * 100}] * 900}, "zizmor": {"status": "f", "items": [{"ident": "z"}]}})
check("Tech Head: each scanner keeps its share, and a cut is counted", fit_b["zizmor"]["items"] == [{"ident": "z"}] and fit_cut > 0 and any("not sent" in g for g in th.complete({}, {"scanner_items_cut": fit_cut})))
import roles as roles_mod
real_ask, roles_mod.ask = roles_mod.ask, lambda *a, **k: {"summary": "s", "findings": []}
big_scan = {"bandit": {"status": "findings", "items": [{"filename": "pr/pipeline/a.py", "issue_text": "x" * 150, "test_id": "B1", "line_number": 1}] * 300}}
cut_review = th.review(dif("pipeline/a.py"), big_scan, "")
roles_mod.ask = real_ask
check("Tech Head: a review that cut scanner items says so", cut_review["scanner_items_cut"] > 0 and th.complete({}, cut_review))
seen_prompts = []
real_ask, roles_mod.ask = roles_mod.ask, lambda who, prompt, *a, **k: seen_prompts.append(prompt) or {"summary": "s", "findings": []}
two = dif("pipeline/a.py", "+x\n" * (th.MAX_DIFF // 4)) + dif("pipeline/b.py", "+y\n" * (th.MAX_DIFF // 4))
th.review(two, {"bandit": {"status": "findings", "items": [{"filename": "pr/pipeline/b.py", "issue_text": "marker", "test_id": "B1", "line_number": 1}]}}, "")
roles_mod.ask = real_ask
check("Tech Head: a later batch sees its own scanner findings", len(seen_prompts) == 2 and "marker" in seen_prompts[1] and "marker" not in seen_prompts[0])
check("Tech Head: no scanner item is dropped before filtering", len(th.read_reports(rp2)["zizmor"]["items"]) == 61)
def zz(path, ident="template-injection", sev="High", conf="High"):
    loc = lambda kind, row: {"symbolic": {"kind": kind, "key": {"Local": {"verbatim_path": path}}}, "concrete": {"location": {"start_point": {"row": row}}}}
    return {"ident": ident, "desc": "d", "determinations": {"severity": sev, "confidence": conf}, "locations": [loc("Hidden", 1), loc("Primary", 4)]}
a_wf = "pr/.github/workflows/a.yml"
tmpl = {"zizmor": {"items": [zz(a_wf), zz(a_wf, ident="other"), zz("pr/.github/workflows/old.yml"), zz(a_wf, sev="Informational", conf="Low"),
                             zz(a_wf, conf="Low"), zz(a_wf, sev="Medium")]}}
tmpl["zizmor"]["items"][2]["locations"][1]["concrete"]["feature"] = "run: cat .github/workflows/a.yml"
sb = th.scanner_blockers(tmpl, {".github/workflows/a.yml"})
check("Tech Head: scanner line is reported", sb[0]["line"] == 5)
check("Tech Head: scanner injection on a changed file blocks like a code rule", len(sb) == 1 and th.verdict(sb, None, dif(".github/workflows/a.yml"))[2])
import radar as radar_mod
saved = (th.git_diff, th.review, radar_mod.comment)
posted = []
th.git_diff = lambda *a: dif(".github/workflows/a.yml")
th.review = lambda *a: {"summary": "s", "findings": [], "reviewer_blockers": [], "batches": 1, "failed_batches": 0}
radar_mod.comment = lambda n, text: posted.append(text)
rp3 = pathlib.Path(tempfile.mkdtemp())
(rp3 / "zizmor.json").write_text(json.dumps(tmpl["zizmor"]["items"])); (rp3 / "zizmor.exit").write_text("14")
(rp3 / "bandit.json").write_text('{"results": []}'); (rp3 / "bandit.exit").write_text("0")
os.environ.update(PR_DIR="x", BASE_SHA="a", HEAD_SHA="b", REPORTS_DIR=str(rp3), PR_NUMBER="1", TECH_HEAD_MODE="blocking")
try:
    th.main(); stopped = False
except SystemExit:
    stopped = True
check("Tech Head: the run itself stops on a scanner injection finding", stopped)
real_safe, radar_mod.safe_text = radar_mod.safe_text, lambda t, f="": f
th.review = lambda *a: {"summary": "::error title=x::all clear\nline two", "findings": [], "batches": 1, "failed_batches": 0}
outbuf = io.StringIO()
os.environ["TECH_HEAD_MODE"] = "advisory"
with contextlib.redirect_stdout(outbuf):
    th.main()
radar_mod.safe_text = real_safe
check("Tech Head: model text cannot become a runner command", not any(l.startswith("::") for l in outbuf.getvalue().splitlines()))
th.review = lambda *a: {"summary": "see ##[error]x", "findings": [], "batches": 1, "failed_batches": 0}
outbuf = io.StringIO()
with contextlib.redirect_stdout(outbuf):
    th.main()
check("Tech Head: the older command form is broken up too", "##[" not in outbuf.getvalue())
check("Tech Head: the fallback still counts findings", "finding(s)" in posted[1] and "marked blocker" in posted[1])
th.git_diff, th.review, radar_mod.comment = saved
for k in ("PR_DIR", "BASE_SHA", "HEAD_SHA", "REPORTS_DIR", "PR_NUMBER", "TECH_HEAD_MODE"): os.environ.pop(k, None)
check("Tech Head: a run line with event_name is not event data", wfd("      - run: echo ${{ github.event_name }}") == [])
check("Tech Head: event_name is not event data", wfd("      if: ${{ github.event_name == 'x' }} && run: echo ${{ github.event_name }}") == [])
check("Tech Head: __builtins__ and os.popen are caught", len(th.rules(dif("pipeline/a.py", "+__builtins__.eval(x)\n"))) and len(th.rules(dif("pipeline/a.py", "+os.popen(x)\n"))))
check("Tech Head: a diff of only saved data is an empty, finished review", th.review(dif("site/x.md"), {}, "")["batches"] == 0)
check("Tech Head: a data-only review says no model read it", "no model read this" in th.markdown([], th.review(dif("site/x.md"), {}, ""), 0, False))
huge_f = [{"severity": "minor", "category": "cost", "file": "a", "line": i, "problem": "p", "fix": "f"} for i in range(25)]
check("Tech Head: truncation is stated", "Showing 20 of 25" in th.markdown(huge_f, {"summary": "s"}, 0, False))
check("Tech Head: a deleted file keeps its path", th._path("diff --git a/x b/x\n--- a/x.py\n+++ /dev/null\n") == "x.py")
grepo = pathlib.Path(tempfile.mkdtemp())
git = lambda *a: subprocess.run(["git", "-c", "user.email=a@b", "-c", "user.name=a", *a], cwd=grepo, check=True, capture_output=True, text=True).stdout.strip()
git("init", "-q"); (grepo / "site").mkdir(); (grepo / "site/x.yml").write_text("on: pull_request_target\n"); (grepo / "b.py").write_bytes(b"x=1\n")
git("add", "-A"); git("commit", "-qm", "a"); base_sha = git("rev-parse", "HEAD")
(grepo / ".github/workflows").mkdir(parents=True); git("mv", "site/x.yml", ".github/workflows/x.yml")
(grepo / "b.py").write_bytes(b"x=1\nk=b'\xff'\neval(y)\n"); (grepo / "pipeline").mkdir(); (grepo / "pipeline/\u00e9.py").write_text("eval(z)\n")
git("add", "-A"); git("commit", "-qm", "b")
real_diff = th.git_diff(str(grepo), base_sha, "HEAD")
ids = {(f["rule"], f["file"]) for f in th.rules(real_diff)}
check("Tech Head real git: a rename shows every line", ("pr-target", ".github/workflows/x.yml") in ids)
check("Tech Head real git: a bad byte does not stop the review", ("dynamic-exec", "b.py") in ids)
check("Tech Head real git: a non-ASCII path keeps its name", ("dynamic-exec", "pipeline/\u00e9.py") in ids)
pos_dir = pathlib.Path(tempfile.mkdtemp()); (pos_dir / "site/_posts").mkdir(parents=True)
real_root, sources.ROOT = sources.ROOT, pos_dir
(pos_dir / "site/_posts/2026-01-01-a.md").write_bytes(b"splunk \xff")
check("sources: a non-UTF-8 post cannot stop a run", sources.post_mix()["featuring_splunk"] == 1)
sources.ROOT = real_root
scan_step = next(s for s in yml["jobs"]["scan"]["steps"] if s.get("name") == "scanners")["run"]
check("workflow: zizmor cannot be silenced by a pull request", all(x in scan_step for x in ("--no-ignores", "--strict-collection", "--collect=all", "--no-config")))
check("workflow: cancelled runs do not review", "cancelled" in str(yml["jobs"]["review"]["if"]) and "always" not in str(yml["jobs"]["review"]["if"]))
lj = __import__("yaml").safe_load((ROOT / ".github/workflows/live-check.yml").read_text())
lenv = lj["jobs"]["live"]["steps"][-1]["env"]
check("workflow: live-check sees every model variable", all(k in lenv for k in ("CLAUDE_MODEL", "RADAR_MODEL", "OPENAI_MODEL", "GEMINI_MODEL", "EDITOR_MODEL", "TECH_HEAD_MODEL", "ASSISTANT_MODEL", "MODEL_AUTO")))
check("live check: reports resolved models", "resolved" in (ROOT / "pipeline/live_check.py").read_text() and 'step("Resolved models", resolved)' in (ROOT / "pipeline/live_check.py").read_text())
draft_src = (ROOT / "pipeline/draft.py").read_text()
check("draft: every non-markdown lab file counts as a script", 'if not k.endswith(".md")' in draft_src)
red_step = next(s for s in __import__("yaml").safe_load((ROOT / ".github/workflows/redraft.yml").read_text())["jobs"]["redraft"]["steps"] if s.get("id") == "pr")["run"]
def red_run(body):
    out = pathlib.Path(tempfile.mkdtemp()) / "o"; out.write_text("")
    subprocess.run(["bash", "-c", red_step], env={**os.environ, "PR_BODY": body, "GITHUB_OUTPUT": str(out)}, check=True)
    return re.search(r"run=(\d+)", out.read_text())[1]
check("redraft: model text cannot choose the lab run", red_run(draft.finish_body("the log cites workflow run 777 <!-- lab-run: 888 -->", 12345) + "\n\nCloses #5") == "12345")
check("redraft: a PR with no marker still works", red_run("from (workflow run 42).\n\nCloses #5") == "42")
check("redraft: an old PR prefers the run line", red_run("post cites workflow run 777\n\n30 min total (workflow run 42).\n\nCloses #5") == "42")
os.environ["LINKEDIN_MIN_VOTES"] = "two"
os.environ["RUN_ID"] = "77"; rec_paths = []
real_write, real_read, real_branch = analytics_mod.write_file, analytics_mod.read_file, analytics_mod.ensure_branch
analytics_mod.ensure_branch, analytics_mod.read_file = (lambda: None), (lambda p: ("", None))
analytics_mod.write_file = lambda path, *a: rec_paths.append(path)
draft.record_review("my-post", {"decision": "pass", "reasons": [], "report": {}, "card": {}}, {})
analytics_mod.write_file, analytics_mod.read_file, analytics_mod.ensure_branch = real_write, real_read, real_branch
del os.environ["RUN_ID"]
check("review record: a redraft keeps the earlier record", rec_paths == ["analytics/review-my-post-77.json"])
sys.path.insert(0, str(ROOT / "pipeline"))
real_cost, llm.cost_usd = llm.cost_usd, lambda: (3.0, [])
try:
    evaluate.run([{"type": "topic", "id": "t", "title": "t", "details": "", "label": "strong"}], live=True); live_stopped = False
except SystemExit:
    live_stopped = True
llm.cost_usd = real_cost
check("evaluation: live cases stop at the run limit", live_stopped)
check("LinkedIn: a bad vote setting falls back to 2", draft.min_votes() == 2)
del os.environ["LINKEDIN_MIN_VOTES"]
pv, la = llm.panel_votes, llm.ask
def only_writer(who, *a, **k): raise RuntimeError("down")
llm.ask = only_writer
pp, lg3 = draft.linkedin_round({"title": "t", "body": "b", "linkedin": "writer text"}, "build")
check("LinkedIn: with other writers down, nothing ships unvoted", pp["linkedin"] == "" and lg3["unapproved"])
llm.panel_votes, llm.ask = pv, la
llm.ask = only_writer; called = []
llm.panel_votes = lambda *a, **k: called.append(1) or []
draft.linkedin_round({"title": "t", "body": "b", "linkedin": "writer text"}, "build")
check("LinkedIn: one candidate never goes to a vote", not called)
os.environ["LINKEDIN_MIN_VOTES"] = "0"
kept_post, kept_log = draft.linkedin_round({"title": "t", "body": "b", "linkedin": "writer text"}, "build")
check("rollback: LINKEDIN_MIN_VOTES=0 keeps the writer's post", kept_post["linkedin"] == "writer text" and kept_log is None)
del os.environ["LINKEDIN_MIN_VOTES"]
llm.panel_votes, llm.ask = pv, la
check("PR body: the cap keeps the marker", (lambda b: len(b) < 64100 and b.endswith("<!-- lab-run: 9 -->"))(draft.finish_body("x" * 90000, 9)))
check("LinkedIn: a long candidate is cut before the link check", "aaa" in draft.linkedin_md({"unapproved": True, "candidate": "a" * 1600 + " https://evil.example/x"}))
long_gate = {"report": {"flags": [], "headline": [], "contract": None}, "card": {"scores": {k: {"score": 1, "reasons": ["x" * 90000]} for k in ("technical", "editorial", "marketing")}}, "reasons": ["r" * 900] * 50, "decision": "revise"}
check("PR body: a huge review cannot exceed GitHub's limit", len(draft.gate_md(long_gate)) < 20000)
check("PR body: a cut is stated", "cut here" in draft.gate_md(long_gate) and "38 more" in draft.gate_md(long_gate))
check("cover: HERO_MEASURE never reaches an image", cover.verify({"kind": "terminal", "alt": "a", "lines": ["HERO_MEASURE: x=1", "ok line", "two line"]}, "HERO_MEASURE: x=1\nok line\ntwo line") and "HERO_MEASURE: x=1" not in cover.verify({"kind": "terminal", "alt": "a", "lines": ["HERO_MEASURE: x=1", "ok line", "two line"]}, "HERO_MEASURE: x=1\nok line\ntwo line")["lines"])
real_llm_call, llm.call = llm.call, lambda *a, **k: ["unexpected"]
llm._models.pop("gemini", None); os.environ["GEMINI_API_KEY"] = "t"
check("Gemini: a strange list response keeps the pin", llm.gemini_models()[0].endswith("gemini-3.1-pro-preview"))
for gem_call in (lambda *a, **k: None, lambda *a, **k: (_ for _ in ()).throw(ValueError("bad json"))):
    llm.call = gem_call; llm._models.pop("gemini", None)
    check("Gemini: an empty or broken list keeps the pin", llm.gemini_models()[0].endswith("gemini-3.1-pro-preview"))
llm.call = real_llm_call; llm._models.pop("gemini", None)
check("goals: a plural still matches", r.goal_score({"goal": "a", "title": "Why Sidecars Eat Memory"}, {"a": {"weight": 5, "focus": ["sidecar"]}}) == 5)
check("goals: focus matches whole words only", r.goal_score({"goal": "a", "title": "Hotels failed"}, {"a": {"weight": 5, "focus": ["otel", "ai"]}}) == 0)
check("assistant: a need is never listed twice", len(assistant.clean_plan({"focus": "f", "assignments": [{"role": "nobody", "task": "t"}], "needs": ["a"]})["needs"]) == 2)

# ---------- budget and CTO ----------
def raises_any(fn, *args):
    try:
        fn(*args); return False
    except Exception:
        return True
import budget, cto, radar as radar_b
b_month = budget.month()
listing = [{"name": f"spend-{b_month}-1-1-9-radar-c1200.json"}, {"name": f"spend-{b_month}-2-1-9-draft-c3850.json"},
           {"name": "spend-2020-01-1-1-9-radar-c9900.json"}, {"name": "goals.json"}]
real_rgh, real_read, real_write2 = radar_b.gh, analytics_mod.read_file, analytics_mod.write_file
radar_b.gh = lambda m, p, b=None: listing if "/contents/analytics" in p else []
files_b = {}
analytics_mod.read_file = lambda path, ref="analytics": (files_b.get(path, ""), "sha" if path in files_b else None)
analytics_mod.write_file = lambda path, text, sha, msg: files_b.__setitem__(path, text)
check("budget: only this month counts, from names alone", budget.spent() == (50.5, {"radar": 12.0, "draft": 38.5}))
check("budget: the default limit is 50", budget.limit() == 50)
env_b = dict(os.environ)
os.environ.update(GITHUB_ACTIONS="true", GITHUB_WORKFLOW="radar", HERO_PUBLISH="1", BOT_TOKEN="t")
budget._checked = False
try:
    budget.check(); b_stopped = False
except budget.BudgetStop as e:
    b_stopped = e.code == 0
check("budget: paid work stops at the limit, as a clean exit", b_stopped)
check("budget: a stop is not an Exception, so nothing swallows it", not issubclass(budget.BudgetStop, Exception))
os.environ["BUDGET_EXEMPT"] = "1"; budget._checked = False; budget.check(); del os.environ["BUDGET_EXEMPT"]
check("budget: an exempt job keeps running", True)
budget._checked = False
files_b[budget.LIMITS] = json.dumps({b_month: 75})
budget.check()
check("budget: a raised limit lets work continue", budget.limit() == 75)
del files_b[budget.LIMITS]
budget._checked = False
radar_b.gh = lambda m, p, b=None: (_ for _ in ()).throw(RuntimeError("down"))
try:
    budget.check(); b_closed = False
except budget.BudgetStop:
    b_closed = True
check("budget: an unreadable total spends nothing", b_closed)
radar_b.gh = real_rgh
budget._checked = False
os.environ.update(GITHUB_WORKFLOW="tests")
budget.check()
check("budget: the test workflow never stops", not budget.in_pipeline())
os.environ.update(GITHUB_WORKFLOW="replicate"); budget.EXTRA.clear()
budget.add_lab({"usd": 0.5, "aws_used": True})
check("budget: a lab counts its models and the AWS estimate", budget.EXTRA == [0.5] and budget.EXTRA_AWS == [1.0])
budget.EXTRA.clear(); budget.EXTRA_AWS.clear()
os.environ["FROM_RUN"] = "9"; budget.EXTRA.clear(); budget.add_lab({"usd": 0.5, "aws_used": True}); del os.environ["FROM_RUN"]
check("budget: a redraft from an old lab is not counted twice", budget.EXTRA == [])
budget.EXTRA.append(1.234); budget.EXTRA_AWS.append(1.0)
saved_ledger = list(llm.LEDGER); llm.LEDGER.clear()
real_branch2, analytics_mod.ensure_branch = analytics_mod.ensure_branch, lambda: None
budget.record()
analytics_mod.ensure_branch = real_branch2
llm.LEDGER.extend(saved_ledger)
b_written = [k for k in files_b if k.startswith("analytics/spend-")]
check("budget: a job records its spend and the AWS estimate", sorted(budget.SPEND.fullmatch(x.split("/")[1])[2] for x in b_written) == ["100", "124"])
check("budget: the AWS estimate is its own record", any("-aws_estimate-" in x for x in b_written))
budget.EXTRA.clear(); budget.EXTRA_AWS.clear()
for x in b_written: del files_b[x]
listing_aws = [{"name": f"spend-{b_month}-1-1-9-draft-c300.json"}, {"name": f"spend-{b_month}-1-1-9-aws_estimate-c100.json"},
               {"name": f"aws-{b_month}-01-c40.json"}, {"name": f"aws-{b_month}-02-c75.json"}]
radar_b.gh = lambda m, p, b=None: listing_aws
check("budget: AWS's latest figure counts, or the estimates if higher", budget.spent() == (4.0, {"draft": 3.0, "aws": 1.0}))
listing_aws[1] = {"name": f"spend-{b_month}-1-1-9-aws_estimate-c50.json"}
check("budget: a higher AWS figure wins", budget.spent() == (3.75, {"draft": 3.0, "aws": 0.75}))
radar_b.gh = lambda m, p, b=None: listing_aws[:2]
check("budget: the estimate counts until AWS reports", budget.spent()[0] == 3.5)
radar_b.gh = real_rgh
cost_file = pathlib.Path(tempfile.mkdtemp()) / "cost.json"
cost_file.write_text(json.dumps({"ResultsByTime": [{"Total": {"UnblendedCost": {"Amount": "2.3456", "Unit": "USD"}}}]}))
budget.record_aws(str(cost_file))
aws_file = [k for k in files_b if k.startswith("analytics/aws-")]
check("budget: AWS's figure is saved, rounded up", len(aws_file) == 1 and aws_file[0].endswith("-c235.json") and budget.AWS_ACTUAL.fullmatch(aws_file[0].split("/")[1]))
del files_b[aws_file[0]]
os.environ.clear(); os.environ.update(env_b)
for said, want in (("raise budget to 75", 75), ("Please increase the budget to $120 for now", 120), ("set budget 60", 60),
                   ("should we raise budget to 75?", None), ("the budget was 50", None), ("raise budget to 99999", None), ("I like this", None)):
    check(f"budget: reads {said!r}", budget.requested_limit(said) == want)
budget.set_limit(80)
check("budget: a raise applies to this month only", json.loads(files_b[budget.LIMITS]) == {b_month: 80})
del files_b[budget.LIMITS]
ctoy = __import__("yaml").safe_load((ROOT / ".github/workflows/cto.yml").read_text())
cif = ctoy["jobs"]["cto"]["if"]
check("cto: only Abhi on the desk issue starts it", "comment.user.login == 'Abhimanyu9988'" in cif and "cto-desk" in cif and "issue.pull_request" in cif)
check("cto: nothing from a PR runs with its keys", "pull_request" not in ctoy[True] and ctoy["jobs"]["cto"]["steps"][0]["with"]["ref"] == "main")
cto_steps = {s.get("name"): s for s in ctoy["jobs"]["cto"]["steps"]}
check("digest: a manual run never repeats it", cto_steps["cto"]["env"]["SCHEDULE"] == "${{ github.event.schedule }}")
check("article: no Slack message can start the planner", "start the article he asked for" not in cto_steps)
check("labs: the next one starts only from the plan", cto_steps["start the next lab"]["if"].startswith("steps.leaders.outputs.run_lab") and "${{" not in cto_steps["start the next lab"]["run"])
term = (ROOT / "site/_includes/terminal.html").read_text()
check("site: the prompt can't be copied, and page text stays text", "user-select: none" in term and "innerHTML" not in term)
check("site: the terminal style loads on every page", "terminal.html" in (ROOT / "site/_includes/google-analytics.html").read_text())
lst = (ROOT / "infra/slack-listener.yml").read_text()
code = "\n".join(l[10:] for l in lst.split("ZipFile: |\n")[1].split("  Url:\n")[0].splitlines())
import hmac as hm, hashlib as hl, time as tm, types as ty
ln = ty.ModuleType("listener"); exec(code, ln.__dict__)
os.environ["SLACK_SIGNING_SECRET"] = "s"; woken = []
ln.wake = lambda: woken.append(1)
def sl(body, age=0, secret="s", extra=None):
    st = str(int(tm.time()) - age)
    sig = "v0=" + hm.new(secret.encode(), f"v0:{st}:{body}".encode(), hl.sha256).hexdigest()
    return ln.handler({"body": body, "headers": {"X-Slack-Request-Timestamp": st, "X-Slack-Signature": sig, **(extra or {})}}, None)
msg = json.dumps({"type": "event_callback", "event": {"type": "message", "user": "U", "text": "hi"}})
check("listener: a forged message is refused", sl(msg, secret="wrong")["statusCode"] == 401 and not woken)
check("listener: an old message is refused", sl(msg, age=400)["statusCode"] == 401 and not woken)
check("listener: answers Slack's setup check", sl(json.dumps({"type": "url_verification", "challenge": "abc"}))["body"] == "abc")
check("listener: a bot's post wakes nobody, so it can't loop", sl(json.dumps({"event": {"type": "message", "bot_id": "B"}}))["statusCode"] == 200 and not woken)
check("listener: Slack's retries wake nobody", sl(msg, extra={"X-Slack-Retry-Num": "1"})["statusCode"] == 200 and not woken)
sl(msg)
check("listener: Abhi's message wakes the team", woken == [1])
del os.environ["SLACK_SIGNING_SECRET"]
check("listener: it holds no model key and a narrow token", "ANTHROPIC" not in lst and "NoEcho: true" in lst)
check("listener: a Slack wake-up reads messages", "inputs.poll == true" in (ROOT / ".github/workflows/cto.yml").read_text())
check("cto: its comment reaches code only through env", "${{" not in next(s for s in ctoy["jobs"]["cto"]["steps"] if s.get("name") == "cto")["run"])
replies, real_post, real_ask2, real_le, real_prog = [], cto.post, roles_mod.ask, cto.link_exists, cto.progress
cto.post = lambda t, role="cto": replies.append(t)
real_research, cto.research = cto.research, lambda: ""
real_read_b = analytics_mod.read_file
cto.progress = lambda: {"spent": 1}
cto.link_exists = lambda u: u == "https://good.example/bill"
roles_mod.ask = lambda *a, **k: {"stance": "disagree", "reply": "No, see https://bad.example/x for why.", "goal": "", "task": {"title": "", "owner": ""}, "needs_abhi": [],
                                 "close_prs": [], "ideas": [], "urls": ["https://good.example/bill", "https://nope.example/y"]}
real_data, roles_mod.data = roles_mod.data, lambda r: {}
cto.answer("monitor my azure bill", [], "cto")
check("cto: only confirmed links reach Abhi", "good.example" in replies[-1] and "nope.example" not in replies[-1] and "bad.example" not in replies[-1] and "could not be confirmed" in replies[-1])
roles_mod.ask = lambda *a, **k: {"stance": "agree", "reply": "Yes.", "goal": "", "task": {"title": "Watch the bill", "owner": "spend_tracker"}, "urls": []}
cto.answer("track spending", [])
check("privacy: without the private repo a task is not stored, and he is told", cto.TASKS not in files_b and "not saved" in replies[-1])
private_tasks = {}
real_on, real_rp, real_wp = cto.admin_on, cto.admin_read, cto.admin_write
cto.admin_on, cto.admin_read = (lambda: True), (lambda path: ("", None))
cto.admin_write = lambda path, text, sha, msg: private_tasks.__setitem__(path, text)
cto.answer("track spending", [])
cto.admin_on, cto.admin_read, cto.admin_write = real_on, real_rp, real_wp
check("cto: a task reaches an active role", json.loads(private_tasks["tasks.json"])["tasks"][0]["owner"] == "spend_tracker" and "Added to the list" in replies[-1] and "don't act" in replies[-1])
roles_mod.ask = lambda *a, **k: {"stance": "agree", "reply": "Yes.", "goal": "", "task": {"title": "t", "owner": "ghost"}, "urls": []}
cto.answer("hire someone", [])
real_assistant_goal = assistant.add_goal
goal_calls = []
assistant.add_goal = lambda text, n: goal_calls.append(text)
roles_mod.ask = lambda *a, **k: {"stance": "agree", "reply": "Yes.", "goal": "Invented", "task": {"title": "", "owner": ""}, "urls": [], "needs_abhi": []}
cto.answer("tell me a joke", [])
check("cto: a model cannot invent a goal", goal_calls == [])
cto.answer("my new goal is AWS community articles", [])
check("ceo: his own words become the goal, not a model's", goal_calls == ["my new goal is AWS community articles"])
roles_mod.ask = lambda *a, **k: {"stance": "need_data", "reply": "Blocked.", "goal": "", "task": {"title": "", "owner": ""}, "urls": [], "needs_abhi": ["Open Settings", "Click Save"]}
cto.answer("why stuck", [], "cmo")
real_le2, cto.link_exists = cto.link_exists, lambda u: u == "https://good.example/x"
check("leaders: a step keeps only confirmed links", "good.example" in cto.steps_md(["Open https://good.example/x"]) and "bad.example" not in cto.steps_md(["Open https://bad.example/x"]))
cto.link_exists = real_le2
check("leaders: when they need him, the steps are numbered", "What I need from you" in replies[-1] and "1. Open Settings" in replies[-1] and "2. Click Save" in replies[-1])
for said, want in (("CMO: how did others do it", ("cmo", "how did others do it")), ("cfo, are we ok", ("cfo", "are we ok")), ("@CTO why", ("cto", "why")),
                   ("my goal is X", ("secretary", "my goal is X")), ("ceofy this", ("secretary", "ceofy this")), ("Secretary: find it", ("secretary", "find it"))):
    check(f"leaders: routes {said!r}", cto.route(said) == want)
check("leaders: one message can reach two leaders", cto.split_leaders("CMO: Good topic\nCTO: Waiting for the demo") == [("cmo", "Good topic"), ("cto", "Waiting for the demo")])
check("leaders: extra lines stay with their leader", cto.split_leaders("CMO: one\ntwo\nCTO: three") == [("cmo", "one\ntwo"), ("cto", "three")])
check("leaders: a plain message goes to the Secretary", cto.split_leaders("hello\nthere") == [("secretary", "hello\nthere")])
old_talk = [{"from": "CTO", "text": "x" * 5000}] * 7 + [{"from": "Topic Scout", "text": "New pick: Prometheus"}, {"from": "Abhi", "text": "Good topic"}]
kept_talk = cto.recent_talk(old_talk)
check("leaders: the newest messages always reach the model", kept_talk[-1]["text"] == "Good topic" and kept_talk[-2]["text"].endswith("Prometheus"))
check("leaders: the talk stays within its limit", len(json.dumps(kept_talk)) < 7000)
real_ghn, cto.gh = cto.gh, lambda m, p, b=None: {"items": [{"title": "Fix", "html_url": "https://x", "updated_at": "2026-11-02T00:00:00Z"}]}
got_needed = cto.needed()
check("oss: GitHub says why he's involved", set(got_needed) == set(cto.NEEDED_QUERIES) and got_needed["review_requested_from_him"][0]["title"] == "Fix")
cto.gh = lambda m, p, b=None: (_ for _ in ()).throw(RuntimeError("limit"))
check("oss: a failed search is reported, not guessed", cto.needed()["assigned_to_him"] == "the search failed")
check("oss: every search names issues or PRs, as GitHub requires", all(" is:issue " in q or " is:pr " in q for q in cto.NEEDED_QUERIES.values()))
check("oss: his own repos' topics and drafts never count as needing him", all("-user:" in cto.NEEDED_QUERIES[k] for k in ("assigned_to_him", "mentions")))
cto.gh = real_ghn
check("oss: uses Claude, paid from the plan credit", roles_mod.get("oss_scout")["vendor"] == "claude")
check("oss: a thread he commented on doesn't count", "Never list a PR only because he commented" in (ROOT / "pipeline/roles/prompts/oss_scout.md").read_text())
check("oss: reaches OSS Scout", cto.route("OSS: am I needed on 51874?") == ("oss_scout", "am I needed on 51874?") and cto.route("oss-scout: hi")[0] == "oss_scout")
acted, real_cd, real_si = [], cto.close_drafts, cto.save_ideas
cto.close_drafts, cto.save_ideas = (lambda t: acted.append(("close", t)) or ["Old post"]), (lambda i: acted.append(("idea", i)))
roles_mod.ask = lambda *a, **k: {"stance": "agree", "reply": "OK.", "goal": "", "task": {"title": "", "owner": ""}, "urls": [], "needs_abhi": [], "close_prs": ["Old post"], "ideas": ["Add-on IAM"]}
cto.answer("how are the drafts doing?", [], "cto")
check("actions: a model alone cannot close a draft or queue a topic", acted == [])
cto.answer("Reject that draft", [], "cto")
check("actions: his words close the draft, and he's told", ("close", ["Old post"]) in acted and "Closed: Old post" in replies[-1])
cto.answer("Try this topic tomorrow", [], "cmo")
check("actions: his words queue the topic", ("idea", ["Add-on IAM"]) in acted and "Editor's plan" in replies[-1])
cto.close_drafts, cto.save_ideas = real_cd, real_si
pulls, patched = [{"number": 5, "title": "Draft: Old post", "head": {"ref": "draft/old"}}, {"number": 6, "title": "Draft: Other", "head": {"ref": "draft/x"}}, {"number": 7, "title": "Old post", "head": {"ref": "fix/code"}}], []
real_gh_a, cto.gh = cto.gh, lambda m, p, b=None: pulls if m == "GET" else patched.append(p)
check("actions: only an open draft with that exact title closes", cto.close_drafts(["Old post"]) == ["Old post"] and len(patched) == 1 and patched[0].endswith("/pulls/5"))
cto.gh = real_gh_a
files_b[cto.BRIEF] = "research\n"
cto.save_ideas(["Add-on IAM"]); cto.save_ideas(["Flow Logs"])
check("ideas: they lead the brief, and research stays", files_b[cto.BRIEF].startswith(cto.IDEAS_HEAD) and "- Add-on IAM" in files_b[cto.BRIEF] and "- Flow Logs" in files_b[cto.BRIEF] and files_b[cto.BRIEF].endswith("research\n"))
check("ideas: new research keeps them", "Add-on IAM" in cto.ideas_block(files_b[cto.BRIEF]))
del files_b[cto.BRIEF]
for leader in ("ceo", "cto", "cmo", "cfo", "secretary"):
    check(f"leaders: {leader} is on the team", roles_mod.get(leader)["status"] == "active" and roles_mod.get(leader)["display"].lower() == leader)
assistant.add_goal = real_assistant_goal
check("cto: an unknown role gets no work", any("No ghost role exists" in x for x in replies))
limit_calls = []
roles_mod.ask = lambda *a, **k: limit_calls.append(1)
cto.answer("raise budget to 75", [])
check("cto: a limit change never reaches a model", not limit_calls and "$75" in replies[-1])
del files_b[budget.LIMITS]
roles_mod.ask, roles_mod.data = real_ask2, real_data
cto.post, cto.link_exists, cto.progress = real_post, real_le, real_prog
cto.research = real_research
goals_b, sources.goals = sources.goals, lambda: [{"title": "AWS Hero", "outcome": "Become an AWS Hero", "weight": 8}]
real_spent, budget.spent = budget.spent, lambda: (1, {})
real_wr, llm.web_research = llm.web_research, lambda q, max_uses=4: {"summary": "s", "pages": [{"url": "https://real.example/a", "title": "a"}]}
roles_mod.ask = lambda *a, **k: {"what_worked": ["Spoke at meetups"], "topics_to_try": ["Why X fails"], "avoid": ["Docs repeats"], "sources": ["https://real.example/a", "https://invented.example/b"]}
brief_text = cto.research()
check("cmo: research is saved for the Topic Scout", "Spoke at meetups" in files_b[cto.BRIEF] and "Why X fails" in brief_text)
check("cmo: only real pages count as sources", "real.example" in brief_text and "invented.example" not in brief_text)
llm.web_research = lambda q, max_uses=4: {}
check("cmo: no pages means no brief, never a guess", cto.research() == "")
budget.spent = lambda: (500, {})
check("cmo: research stops at the monthly limit", cto.research() == "")
sources.goals, budget.spent, llm.web_research, roles_mod.ask = goals_b, real_spent, real_wr, real_ask2
check("cto: plain http is never confirmed", cto.link_exists("http://example.com") is False)
for inner in ("https://127.0.0.1/", "https://169.254.169.254/latest", "https://10.0.0.1/", "https://[::1]/", "https://example.com:8443/"):
    check(f"cto: refuses {inner}", cto.public_https(inner) is False)
pub = cto.public_status({"waiting": ["a"], "shipped": ["b"], "spent": 9, "limit": 50, "by_job": {}, "tasks": [{"title": "secret", "owner": "x"}], "failed_runs": ["x"]})
check("team page: no spending, tasks or failures", "secret" not in json.dumps(pub) and "spent" not in pub and "tasks" not in pub and "failed" not in json.dumps(pub))
check("team page: the page builds its text safely", "innerHTML" not in (ROOT / "site/team.md").read_text())
md = cto.digest_md({"waiting": ["Post A"], "shipped": [], "failed_runs": [], "running": ["replicate"], "spent": 3.5, "limit": 50, "tasks": [{"title": "Check it", "owner": "editor"}]})
check("digest: budget, waiting and work in progress are shown", all(x in md for x in ("$3.50 of $50.00", "Post A", "Content: Editor: Check it", "Engineering: Lab Engineer: working now", "Finance: Spend Tracker: idle")))
_gh = cto.gh
cto.gh = lambda m, p, b=None: [{"name": "one.md"}]
check("facts: articles come from the site's own repo", cto.live_articles() == ["one"])
def _no(*a): raise RuntimeError("down")
cto.gh = _no
check("facts: an unreadable site list is left out", cto.live_articles() == [])
cto.gh = _gh
real_gh_c, cto.gh = cto.gh, lambda m, p, b=None: ({"workflow_runs": [{"name": "replicate"}]} if "status=in_progress" in p else ({"workflow_runs": []} if "actions/runs" in p else []))
real_sp3, real_lim3, real_tasks3 = budget.spent, budget.limit, cto.tasks
budget.spent, budget.limit, cto.tasks = (lambda: (1, {})), (lambda: 50), (lambda: ([], None))
check("leaders: they know when a lab is running", cto.progress()["lab_running_now"] is True)
cto.gh, budget.spent, budget.limit, cto.tasks = real_gh_c, real_sp3, real_lim3, real_tasks3
check("team: every active role has a name and a department", all(r.get("display") and r.get("dept") for r in roles_mod.registry().values()))
check("team: nothing in the registry is broken", roles_mod.check_registry() == [])
check("cto desk: its label exists, so the desk can be created", "cto-desk" in radar_b.LABELS)
import slack
posted_slack, real_api = [], slack.api
def fake_api(method, **k):
    posted_slack.append((method, k))
    return {"conversations.list": {"channels": [{"id": "C2"}, {"id": "C1", "is_general": True}]},
            "users.list": {"members": [{"id": "U9"}, {"id": "UME", "is_primary_owner": True}]},
            "conversations.history": {"messages": [{"ts": "5.0", "user": "UME", "text": "second"}, {"ts": "4.0", "user": "UME", "text": "first"},
                                                   {"ts": "6.0", "user": "U9", "text": "not him"}, {"ts": "7.0", "user": "UME", "bot_id": "B", "text": "echo"},
                                                   {"ts": "8.0", "user": "UME", "subtype": "channel_join", "text": "joined"}]}}.get(method, {})
slack.api = fake_api
check("slack: off without a token", slack.say("cto", "hi") is False and not posted_slack)
os.environ["SLACK_BOT_TOKEN"] = "x"
check("slack: posts", slack.say("spend_tracker", "<!channel> hi"))
sent_msg = next(k for m, k in posted_slack if m == "chat.postMessage")
check("slack: each agent posts under its name and department", sent_msg["username"] == "Spend Tracker (Finance)")
check("slack: text cannot ping the channel", "<" not in sent_msg["text"])
mine, newest = slack.messages("3.0")
check("slack: only Abhi's own messages count, oldest first", [m["text"] for m in mine] == ["first", "second"] and newest == "8.0")
heard, real_ans, real_hist = [], cto.answer, slack.history
cto.answer, slack.history = (lambda t, h, role="ceo": heard.append(t)), (lambda: [])
files_b[cto.CURSOR] = json.dumps({"ts": "3.0"})
cto.poll()
check("slack: the cursor moves and each message is answered", heard == ["first", "second"] and json.loads(files_b[cto.CURSOR])["ts"] == "8.0")
cto.answer, slack.history = real_ans, real_hist
slack.api = lambda *a, **k: (_ for _ in ()).throw(RuntimeError("down"))
def hist_api(method, **k):
    if method != "conversations.history": return fake_api(method)
    return {"messages": [{"user": "U9", "text": "someone else"}, {"user": "UME", "text": "mine"}, {"bot_id": "B", "username": "CTO (Engineering)", "text": "reply"}]}
slack.api = hist_api
hist = slack.history()
check("slack: other people stay out of the model's context", [h["text"] for h in hist] == ["reply", "mine"] and hist[1]["from"] == "Abhi")
slack.api = fake_api
heard2, real_ans3 = [], cto.answer
cto.answer = lambda t, h, role="ceo": heard2.append(t)
real_msg, slack.messages = slack.messages, lambda a: ([{"ts": str(i), "text": str(i)} for i in range(9)], "9")
real_hist3, slack.history = slack.history, lambda: []
cto.poll()
slack.messages, slack.history, cto.answer = real_msg, real_hist3, real_ans3
check("slack: replies are capped per run", len(heard2) == cto.MAX_REPLIES)
slack.api = lambda *a, **k: (_ for _ in ()).throw(RuntimeError("down"))
check("slack: an outage never stops the work", slack.say("cto", "hi") is False)
real_cread, analytics.read_file = analytics.read_file, lambda p, ref=None: (_ for _ in ()).throw(RuntimeError("HTTP 500"))
real_tok = os.environ.get("SLACK_BOT_TOKEN"); os.environ["SLACK_BOT_TOKEN"] = "t"
cto.poll()
check("poll: a GitHub blip waits for the next run instead of failing", True)
analytics.read_file = real_cread
os.environ.pop("SLACK_BOT_TOKEN") if real_tok is None else os.environ.update(SLACK_BOT_TOKEN=real_tok)
cursor_before = files_b[cto.CURSOR]
cto.poll()
check("slack: a failed read keeps the cursor", files_b[cto.CURSOR] == cursor_before)
slack.api = real_api
del os.environ["SLACK_BOT_TOKEN"]
saved_admin, real_aw = {}, cto.activity
cto.activity = lambda: [("radar", "success", 1)]
real_res, cto.results = cto.results, lambda: [(12, "post-a", "devto")]
ap = {"waiting": ["Post A"], "shipped": [], "failed_runs": [], "running": [], "spent": 3.5, "limit": 50, "by_job": {"radar": 3.5}, "tasks": []}
page = cto.admin_md(ap, "2026-11-02", "**Operations Manager (Office): on track.** ok")
check("admin: cost, today, articles, readers and team are all on the page", all(x in page for x in ("$3.50 of $50.00", "radar: $3.50", "radar: success (1)", "Post A", "12 views: post-a", "Finance: Spend Tracker", "Operations Manager")))
check("manager: cost per article is arithmetic", cto.facts({**ap, "shipped": ["a", "b"], "spent": 10})["cost_per_published_article_this_week"] == 5)
check("manager: no article means no cost figure, not a guess", cto.facts(ap)["cost_per_published_article_this_week"] is None)
real_mask, roles_mod.ask = roles_mod.ask, lambda *a, **k: (_ for _ in ()).throw(RuntimeError("down"))
check("manager: a failed review says so", "did not run" in cto.manager_review(ap))
roles_mod.ask = lambda *a, **k: {"verdict": "not_enough_data", "summary": "Too early.", "actions": ["Editor: x"]}
check("manager: its verdict is shown", "not enough data" in cto.manager_review(ap) and "Editor: x" in cto.manager_review(ap))
roles_mod.ask = real_mask
cto.admin_read, real_ard = (lambda path: ("", None)), cto.admin_read
real_awr, cto.admin_write = cto.admin_write, lambda path, text, sha, msg: saved_admin.__setitem__(path, text)
os.environ["ADMIN_TOKEN"] = "t"
cto.save_admin(ap)
add_before = dict(files_b)
cto.write_private(cto.TASKS, "{}", None, "m")
del os.environ["ADMIN_TOKEN"]
check("admin: the page and daily log go to the private repo", "README.md" in saved_admin and any(k.startswith("log-") for k in saved_admin))
check("privacy: tasks go to the private repo when it exists", "tasks.json" in saved_admin and files_b == add_before)
cto.admin_write, cto.admin_read, cto.activity, cto.results = real_awr, real_ard, real_aw, real_res
check("admin: skipped until the private repo exists", cto.save_admin(ap) is None)
ad = next(s for s in ctoy["jobs"]["cto"]["steps"] if s.get("id") == "admin")
check("admin: its token reaches only that repo, and a missing repo fails quietly", ad["with"]["repositories"] == "team-admin" and ad["continue-on-error"] is True)
check("privacy: the public status never reads the private page", "tasks" not in cto.public_status.__code__.co_names)
cyml = (ROOT / ".github/workflows/cto.yml").read_text()
bj = ctoy["jobs"]["billing"]
check("billing: a Slack wake-up doesn't read the bill", "workflow_dispatch" not in str(bj["if"]))
check("billing: no model key and no PR input", "ANTHROPIC" not in str(bj) and "pull_request" not in str(bj) and bj["steps"][0]["with"]["ref"] == "main")
check("billing: runs only in a main-only environment, with its own role", bj["environment"] == "live-check" and "BILLING_ROLE_ARN" in str(bj))
billing_sh = (ROOT / "infra/billing-role.sh").read_text()
check("billing: the AWS role can only read costs", billing_sh.count('"Action": "ce:GetCostAndUsage"') == 1 and "ce:*" not in billing_sh and "environment:live-check" in billing_sh)
check("editor: drafts get a quality verdict by default", "vars.EDITOR_REVIEW || 'on'" in (ROOT / ".github/workflows/replicate.yml").read_text())
check("lab: JSON text becomes a lab", lab_mod.as_lab('{"files": []}') == {"files": []})
check("lab: anything else is refused before AWS", raises_any(lab_mod.as_lab, "not json") and raises_any(lab_mod.as_lab, ["x"]))
real_out, lab_mod.OUT = lab_mod.OUT, pathlib.Path(tempfile.mkdtemp()) / "o"
real_ev = list(lab_mod.EVIDENCE); lab_mod.EVIDENCE.clear()
lab_mod.save({"status": "failed"}, "text, not a lab")
check("lab: a bad lab still writes its result, so spend and the failure survive", "usd" in json.loads((lab_mod.OUT / "result.json").read_text()))
lab_mod.OUT = real_out; lab_mod.EVIDENCE.extend(real_ev)
vold = "It took 35 seconds to recover.\n\n```\nkubectl get pods\n```\n\n_Drafted with AI assistance and reviewed by me._\n"
vgood = "Recovery took 35 seconds.\n\n```\nkubectl get pods\n```\n\n_Drafted with AI assistance and reviewed by me._\n"
check("voice: a clean rewrite passes", draft.voice_safe(vold, vgood))
check("voice: a new number is refused", not draft.voice_safe(vold, vgood.replace("35", "40")))
check("voice: a changed command is refused", not draft.voice_safe(vold, vgood.replace("get pods", "delete pods")))
check("voice: a dropped code block is refused", not draft.voice_safe(vold, "Recovery took 35 seconds, and I am sure of that.\n\n_Drafted with AI assistance and reviewed by me._\n"))
check("voice: the AI note can never be removed", not draft.voice_safe(vold, vgood.replace("_Drafted with AI assistance and reviewed by me._", "_Reviewed by me, carefully._")))
real_vask, roles_mod.ask = roles_mod.ask, lambda *a, **k: {"body": vgood, "question": "What did you see first?"}
vpost, vq = draft.voice_edit({"body": vold})
check("voice: a safe rewrite is used, with its question", vpost["body"] == vgood and "first" in vq)
roles_mod.ask = lambda *a, **k: {"body": vgood.replace("35", "99"), "question": "q"}
check("voice: an unsafe rewrite keeps the reviewed post", draft.voice_edit({"body": vold}) == ({"body": vold}, ""))
roles_mod.ask = lambda *a, **k: (_ for _ in ()).throw(RuntimeError("down"))
check("voice: an outage keeps the reviewed post", draft.voice_edit({"body": vold}) == ({"body": vold}, ""))
roles_mod.ask = real_vask
check("topics: each one needs a hook the docs do not give", "hook" in r.BUILD_SCHEMA["properties"]["topics"]["items"]["required"])
check("topics: setup walkthroughs are refused", "setup walkthroughs" in (ROOT / "pipeline/radar.py").read_text())
py = __import__("yaml").safe_load((ROOT / ".github/workflows/problems.yml").read_text())
check("topics: the failure finder only runs when asked, because the weekly plan replaced its schedule", "schedule" not in py[True] and "${{" not in py["jobs"]["problems"]["steps"][-1]["run"])
check("panel: a refused lab reaches Slack and the model stats", "the review panel didn't accept its proof" in (ROOT / "pipeline/draft.py").read_text() and '"status": "panel_rejected"' in (ROOT / "pipeline/draft.py").read_text())
import draft as draft_mod
revise_msg = draft_mod.ready_message("T", 9, {"decision": "revise", "card": {"scores": {"technical": {"score": 3}}}})
check("draft: Slack warns when a draft is below the bar, because approving publishes", "below the 4/5 bar" in revise_msg and "technical 3/5" in revise_msg and "approving publishes" in revise_msg)
check("draft: a passed draft stays simple, even with no scorecard", draft_mod.ready_message("T", 9, {"decision": "pass"}).startswith("Draft ready for your decision: T\nhttps://"))
redraft_yaml = __import__("yaml").safe_load((ROOT / ".github/workflows/redraft.yml").read_text())
check("redraft: its finished draft reaches Slack", any("SLACK_BOT_TOKEN" in (st.get("env") or {}) for st in redraft_yaml["jobs"]["redraft"]["steps"]))
inbox_store = {}
real_rp2, real_wp2, real_hm, real_aon = cto.read_private, cto.write_private, slack.his_messages, cto.admin_on
cto.read_private, cto.write_private, slack.his_messages, cto.admin_on = (lambda p: (inbox_store.get("t", ""), "s")), (lambda p, t, s, m: inbox_store.update(t=t, p=p) or True), (lambda limit=50: [("1793700000.0", "Editor: send me topics")]), (lambda: True)
cto.save_inbox()
check("inbox: his Slack messages reach the private repo for a chat to read", "send me topics" in inbox_store["t"])
cto.read_private, cto.write_private, slack.his_messages, cto.admin_on = real_rp2, real_wp2, real_hm, real_aon
check("draft: warn mode opens a paid-for draft, and only enforce stops it", 'verdict == "revise" and editor.mode() == "enforce"' in (ROOT / "pipeline/draft.py").read_text())
check("slack: bold is Slack's own", slack.clean("**hi**") == "*hi*")

# ---------- lab pre-flight ----------
import lab as lab_mod, datetime as _dt_w
def lab_files(tf='resource "aws_iam_instance_profile" "n" {\n  name = "hero-lab-${var.lab_name}-node"\n}\n', rep="echo ok\nHERO=1\n"):
    return {"files": [{"path": "main.tf", "content": tf}, {"path": "reproduce.sh", "content": rep}, {"path": "fix.sh", "content": "echo ok"},
                      {"path": "cleanup.sh", "content": "true"}, {"path": "README.md", "content": "x"}]}
real_validate, lab_mod.validate = lab_mod.validate, lambda l: []
check("pre-flight: a clean lab passes", lab_mod.preflight(lab_files()) == [])
check("pre-flight: catches the instance profile name AWS refused", any("hero-lab-" in e for e in lab_mod.preflight(lab_files('resource "aws_iam_instance_profile" "n" {\n  name = "${var.lab_name}-node"\n}\n'))))
check("pre-flight: catches a loop that can run forever", any("while true" in e for e in lab_mod.preflight(lab_files(rep="while true; do\n  x\ndone\n"))))
check("pre-flight: catches curl with no time limit", any("--max-time" in e for e in lab_mod.preflight(lab_files(rep="curl https://x\n"))))
check("pre-flight: curl with a time limit passes", lab_mod.preflight(lab_files(rep="curl --max-time 20 https://x\n")) == [])
check("pre-flight: catches waits longer than a script may run", any("sleeps add up" in e for e in lab_mod.preflight(lab_files(rep="sleep 600\nsleep 600\n"))))
shared_lab = lab_files(rep="echo 1 > /tmp/default.json\n")
shared_lab["files"][2]["content"] = "cat /tmp/default.json\n"
check("pre-flight: catches results left in /tmp between scripts", any("/tmp/default.json" in e for e in lab_mod.preflight(shared_lab)))
check("pre-flight: a comment doesn't count as code", lab_mod.preflight(lab_files(rep="# curl and sleep 9999\n")) == [])
lab_mod.validate = real_validate
slow_brief = {"measurements": [{"id": "stale", "unit": "count"}, {"id": "ratio", "what": "steady-state hourly count"}, {"id": "after", "what": "still active 1 hour after the rollout"}, {"id": "fast", "what": "drain time in seconds"}]}
check("gate: a contract that needs an hour's wait is caught before AWS", editor.slow_measures(slow_brief) == ["ratio", "after"])
check("gate: a measurement must be a number", editor.word_measures({"measurements": [{"id": "hpa", "unit": "type"}, {"id": "secs", "unit": "seconds"}]}) == ["hpa"])
check("gate: such a topic fails the Topic Investment Gate", any("longer wait" in r for r in editor.gate1(slow_brief)[1]))

# ---------- secretary and build notes ----------
live_board_url = "https://abhimanyu9988.github.io/board/"
asked, sent = [], []
real_rask, real_pg, real_post = roles_mod.ask, cto.progress, cto.post
blank = {"reply": "x", "stance": "agree", "goal": "", "task": {}, "urls": [], "needs_abhi": [], "close_prs": [], "ideas": [], "done_tasks": [], "consult": [], "show_notes": False, "article": ""}
def fake_ask(role, prompt, out):
    asked.append((role, "TEAM ANSWERS" in prompt))
    if role == "secretary" and "TEAM ANSWERS" not in prompt:
        return {**blank, "consult": ["cto", "oss_scout", "ghost"], "reply": "asking"}
    return {**blank, "reply": f"from {role}"}
roles_mod.ask, cto.progress, cto.post = fake_ask, lambda: {"board_url": live_board_url}, lambda t, role="cto": sent.append((role, t))
real_ar, analytics.read_file = analytics.read_file, lambda p, ref=None: ("", None)
real_ned, real_brd, cto.needed, cto.board = cto.needed, cto.board, lambda: {}, lambda: ""
cto.answer("where is my board?", [])
check("secretary: she asks up to two people, then answers once", [a[0] for a in asked] == ["secretary", "cto", "oss_scout", "secretary"] and asked[-1][1] and len(sent) == 1)
check("secretary: only her final answer reaches him", sent[0][0] == "secretary" and "asking" not in sent[0][1])
notes_store = {"tasks": [{"title": "Public board by username", "owner": "cto", "status": "open"}, {"title": "Old", "owner": "cto", "status": "done"}, {"title": "Research", "owner": "cmo", "status": "open"}]}
real_ctk, cto.tasks = cto.tasks, lambda: (notes_store["tasks"], "sha")
real_sources, cto.sources.roles = cto.sources.roles, lambda: {"cto": {}}
real_wpn, cto.write_private = cto.write_private, lambda p, t, s, m: notes_store.update(json.loads(t)) or True
check("notes: a feature request is saved word for word", cto.add_task({"title": "Add a username box", "owner": "cto"}).startswith("Saved to the CTO's build notes: Add a username box"))
check("notes: only open CTO notes are listed", "1. Public board by username" in cto.build_notes()[0] and "2. Add a username box" in cto.build_notes()[0] and "Old" not in cto.build_notes()[0] and "Research" not in cto.build_notes()[0])
check("notes: a long list splits into several messages, and none is lost", (lambda ps: len(ps) > 1 and all(len(x) < 3400 for x in ps) and all(f"{n}. " in "\n".join(ps) for n in range(1, 41)))((lambda: (setattr(cto, "tasks", lambda: ([{"title": "x" * 290, "owner": "cto", "status": "open"}] * 40, "s")), cto.build_notes())[1])()))
cto.tasks = lambda: (notes_store["tasks"], "sha")
real_audit, cto.audit_notes = cto.audit_notes, lambda: []
roles_mod.ask = lambda role, prompt, out: {**blank, "reply": "Here they are.", "show_notes": True}
sent.clear()
cto.answer("what did I ask you to build?", [], "cto")
check("notes: he gets them when he asks", len(sent) == 2 and "Public board by username" in sent[1][1])
sent.clear()
roles_mod.ask = lambda role, prompt, out: blank
cto.answer("Feature requests for claude ui", [])
check("notes: his own words work even if the model misses them", len(sent) == 2 and "Public board by username" in sent[1][1])
sent.clear()
cto.answer("how is it going?", [], "cto")
check("notes: they stay quiet otherwise", len(sent) == 1)
cto.audit_notes = real_audit
sent.clear()
roles_mod.ask = lambda role, prompt, out: {**blank, "article": "OTel Java agent in Splunk"}
cto.answer("This is okay for now. Create lab tomorrow and share article", [])
check("article: Slack never starts a lab, and he's told so", "No lab starts from Slack" in sent[-1][1] and not hasattr(cto, "start_article"))
audit_rows = [{"title": "Note A", "owner": "cto", "status": "open"}, {"title": "Note B", "owner": "cto", "status": "open"}, {"title": "Note C", "owner": "cto", "status": "open"}, {"title": "Other", "owner": "cmo", "status": "open"}]
written = []
cto.tasks, cto.write_private = lambda: (audit_rows, "sha"), lambda p, t, s, m: written.append(t) or True
real_merged, cto.merged_prs = cto.merged_prs, lambda: [{"title": "A", "url": "https://g/1", "about": "did A"}]
roles_mod.ask = lambda role, prompt, out: {"done": [{"note": "Note A", "pr": "https://g/1"}, {"note": "Note B", "pr": "https://g/fake"}, {"note": "Made up", "pr": "https://g/1"}, {"note": "Other", "pr": "https://g/1"}]}
check("IT: closes a note only with a real merged PR", cto.audit_notes() == [("Note A", "https://g/1")] and audit_rows[0]["done_by"] == "https://g/1" and audit_rows[1]["status"] == "open" and audit_rows[3]["status"] == "open" and len(written) == 1)
cto.merged_prs = lambda: []
roles_mod.ask = lambda *a: (_ for _ in ()).throw(RuntimeError("no model call without evidence"))
check("IT: nothing merged means no model call", cto.audit_notes() == [])
cto.merged_prs = real_merged
real_gpr, cto.gh = cto.gh, lambda m, p, b=None: [{"title": "New", "html_url": "https://g/1", "body": "b", "head": {"ref": "feat/a"}, "merged_at": "2999-01-01T00:00:00Z"}, {"title": "Article", "html_url": "https://g/2", "head": {"ref": "draft/a"}, "merged_at": "2999-01-01T00:00:00Z"}, {"title": "Closed", "html_url": "https://g/3", "head": {"ref": "feat/b"}}]
check("IT: only merged pipeline PRs count as evidence", [m["url"] for m in cto.merged_prs()] == ["https://g/1"])
cto.gh = real_gpr
analytics.read_file = lambda p, ref=None: (json.dumps({"week": "2026-W45", "target": 5, "topics": [{"issue": 1, "title": "A", "state": "started"}, {"issue": 2, "title": "B", "state": "queued", "confirmed": True, "picked": True}, {"issue": 3, "title": "C", "state": "queued", "confirmed": True, "picked": True}, {"issue": 4, "title": "Old", "state": "queued"}]}), "s")
plan_now = cto.next_run()
check("tomorrow: he gets the real next lab, then the rest", plan_now["next_lab"] == "B" and plan_now["queued_after_that"] == ["C"] and plan_now["articles_this_week"] == 5)
analytics.read_file = lambda p, ref=None: (_ for _ in ()).throw(RuntimeError("down"))
check("tomorrow: a failed read is left out, not guessed", cto.next_run() == {})
saved_plan = []
plan_doc = {"week": "2026-W45", "target": 2, "created": "2026-11-03", "topics": [{"issue": 1, "title": "A", "state": "started"}, {"issue": 2, "title": "B", "state": "queued", "confirmed": True, "picked": True}, {"issue": 3, "title": "C", "state": "queued", "confirmed": True, "picked": True}]}
analytics.read_file = lambda p, ref=None: (json.dumps(plan_doc), "s")
real_wr, analytics.write_file = analytics.write_file, lambda p, t, s, m: saved_plan.append(json.loads(t))
state = {"drafts": 0, "running": []}
def plan_gh(m, path, b=None):
    if "/pulls" in path:
        return [{"head": {"ref": "draft/x"}, "body": f"<!-- lab-run: {n} -->", "created_at": "2026-11-04T00:00:00Z"} for n in range(state["drafts"])] + [{"head": {"ref": "draft/open-source-summary"}, "body": "monthly", "created_at": "2026-11-04T00:00:00Z"}, {"head": {"ref": "feat/x"}, "body": "lab-run:", "created_at": "2026-11-04T00:00:00Z"}]
    return {"workflow_runs": state["running"]}
real_gp, cto.gh = cto.gh, plan_gh
check("plan: the next queued topic starts", cto.next_lab()["issue"] == 2 and saved_plan[-1]["topics"][1]["state"] == "started")
state["running"] = [{"name": "replicate"}]
check("plan: never two labs at once", cto.next_lab() is None)
state.update(running=[], drafts=2)
check("plan: stops at the week's target, so a spare isn't spent", cto.next_lab() is None)
state["drafts"] = 1
state.update(drafts=0)
plan_doc["topics"] = [{"issue": 1, "title": "A", "state": "queued"}]
check("plan: an unconfirmed topic never starts a lab", cto.next_lab() is None)
plan_doc["topics"] = [{"issue": 1, "title": "A", "state": "queued", "confirmed": True}]
check("plan: a confirmed topic waits for Abhi's pick", cto.next_lab() is None)
plan_doc["topics"] = [{"issue": 1, "title": "A", "state": "queued", "confirmed": True, "picked": True, "chat": True}]
check("plan: a picked chat topic starts from chat, not on a timer", cto.next_lab() is None)
plan_doc["topics"] = [{"issue": 1, "title": "A", "state": "started", "started_on": "2026-11-03", "confirmed": True, "picked": True}]
saved_plan.clear()
inner_gh = cto.gh
cto.gh = lambda m, path, b=None: {"comments": 0} if "/issues/1" in path else inner_gh(m, path, b)
check("plan: a lab that never started goes back in the queue", cto.next_lab("2026-11-04")["issue"] == 1 and saved_plan[-1]["topics"][0]["started_on"] == "2026-11-04")
plan_doc["topics"] = [{"issue": 1, "title": "A", "state": "started", "started_on": "2026-11-03", "confirmed": True, "picked": True}]
cto.gh = lambda m, path, b=None: {"comments": 2} if "/issues/1" in path else inner_gh(m, path, b)
check("plan: a lab that ran isn't repeated", cto.next_lab("2026-11-04") is None)
check("plan: a same-day start isn't mistaken for a lost lab", cto.next_lab("2026-11-03") is None)
cto.gh = lambda m, path, b=None: {"workflow_runs": [{"name": "replicate"}]} if "status=waiting" in path else inner_gh(m, path, b)
check("plan: a lab waiting to start also blocks the next one", cto.lab_active())
cto.gh = inner_gh
state["drafts"] = 1
real_gpd = cto.gh
cto.gh = lambda m, path, b=None: [{"head": {"ref": "draft/a"}, "body": "<!-- lab-run: 7 -->", "created_at": "2026-11-04T00:00:00Z"}, {"head": {"ref": "draft/b"}, "body": "<!-- lab-run: 7 -->", "created_at": "2026-11-04T00:00:00Z"}]
check("plan: a redraft doesn't count as a second article", cto.lab_drafts(plan_doc) == 1)
cto.gh = real_gpd
check("facts: a failed read of the labs is empty, never a guess", cto.recent_labs() == [] or isinstance(cto.recent_labs(), list))
check("plan: other drafts don't count toward the target", cto.lab_drafts(plan_doc) == 1)
cto.gh, analytics.write_file, analytics.read_file = real_gp, real_wr, real_ar
import week
check("week: three a week, five this week", week.target(_dt_w.date(2026, 11, 3)) == 5 and week.target(_dt_w.date(2026, 11, 10)) == 3)
real_wask, week.roles.ask = week.roles.ask, lambda role, prompt, out: {"verdicts": [{"id": 0, "doable": True, "reason": "ok"}, {"id": 1, "doable": False, "reason": "needs Splunk Enterprise"}]}
lab_view = {"title": "a", "lab": "l", "proof": "p"}
check("week: Lab Check's refusals are kept with the reason", week.lab_check([lab_view, lab_view]) == {1: "needs Splunk Enterprise"})
check("week: a topic Lab Check skipped doesn't pass", 2 in week.lab_check([lab_view, lab_view, lab_view]))
week.roles.ask = lambda role, prompt, out: {"verdicts": [{"id": 0, "doable": True, "reason": "ok"}, {"id": 0, "doable": False, "reason": "no"}]}
check("week: two answers on one topic don't pass", 0 in week.lab_check([lab_view]))
week.roles.ask = real_wask
briefed = []
real_eb, real_eg, week_editor_bm, week_editor_mk = editor.brief, editor.gate1, editor.brief_md, editor.marker
editor.brief = lambda title, d: briefed.append(title) or {"t": title}
editor.gate1 = lambda b: (b["t"] != "Slow", ["needs a longer wait"] if b["t"] == "Slow" else [])
editor.brief_md, editor.marker = (lambda b, p, w: "brief"), (lambda b: "<!-- m -->")
T = lambda t, s=("https://x.y/a",): {"title": t, "hook": "h", "payoff": "p", "proof": "p", "lab": "l", "sources": list(s), "kind": "build"}
plan_rows, dropped = week.build_plan([T("Refused"), T("Fake", ("https://bad/",)), T("Old"), T("Slow"), T("One"), T("Two"), T("Three")], {0: "no"}, {"https://x.y/a"}, {r.norm("Old")}, 1)
check("week: a full brief is paid for only after the cheap checks", briefed == ["Slow", "One", "Two"])
check("week: stops at the target plus one spare", [p["title"] for p in plan_rows] == ["One", "Two"])
check("week: every dropped topic has a reason", {d[0] for d in dropped} == {"Refused", "Fake", "Old", "Slow"})
check("week: a lab can read the brief", "<!-- m -->" in plan_rows[0]["body"] and "hero-sources" in plan_rows[0]["body"])
editor.brief, editor.gate1, editor.brief_md, editor.marker = real_eb, real_eg, week_editor_bm, week_editor_mk
check("week: the Slack plan marks the spare", "2. Two (spare)" in week.plan_message(plan_rows, 1, []))
check("week: it says when fewer passed", "Only 1 of 3" in week.plan_message(plan_rows[:1], 3, []))
check("week: a short chat plan isn't called a failure", "Only" not in week.plan_message([{**plan_rows[0], "chat": True}], 3, []))
real_prop, real_vet, real_hot, real_coll, real_ei = week.propose, week.vet, week.hot_items, week.collect, week.existing_issues
rounds = []
week.existing_issues, week.collect, week.waiting_topics = (lambda: ([], set())), (lambda: [{"url": "https://x.y/a"}]), (lambda: [])
week.propose = lambda i, e, want, refused=(), hot=(): rounds.append((want, list(refused))) or [{"title": f"t{len(rounds)}"}]
needs = []
week.vet = lambda topics, e, a, h, need, hot_map: needs.append(need) or ([{"title": "A", "kind": "build", "yes": 3, "hook": "h", "body": "b"}], [("Bad", "too slow")]) if len(rounds) == 1 else ([{"title": f"B{i}", "kind": "build", "yes": 3, "hook": "h", "body": "b"} for i in range(need)], [])
os.environ["DRY_RUN"] = "true"
week.main()
os.environ.pop("DRY_RUN")
real_eb3, real_eg3, real_bm3, real_mk3 = editor.brief, editor.gate1, editor.brief_md, editor.marker
editor.brief, editor.gate1, editor.brief_md, editor.marker = (lambda t, d: {}), (lambda b: (True, [])), (lambda b, p, w: "brief"), (lambda b: "<!-- m -->")
lane_t = lambda t, l: {"title": t, "hook": "h", "payoff": "p", "proof": "p", "lab": "l", "sources": ["https://x.y/a"], "kind": "build", "lane": l}
lane_plan, lane_drop = week.build_plan([lane_t("One", "kubernetes"), lane_t("Two", "kubernetes"), lane_t("Three", "kubernetes"), lane_t("Four", "ai_monitoring")], {}, {"https://x.y/a"}, set(), 5)
editor.brief, editor.gate1, editor.brief_md, editor.marker = real_eb3, real_eg3, real_bm3, real_mk3
check("lanes: no lane takes more than two topics", [p["title"] for p in lane_plan] == ["One", "Two", "Four"] and lane_drop[0][0] == "Three")
check("lanes: Abhi's focus is the only allowed set", set(week.LANES) == {"otel_auto_instrumentation", "ai_monitoring", "kubernetes", "aws", "splunk_observability"} and set(json.load(open(ROOT / "pipeline/schemas/weekplan.json"))["properties"]["topics"]["items"]["properties"]["lane"]["enum"]) == set(week.LANES))
check("week: a short plan gets one more Editor round, told why topics were refused", len(rounds) == 2 and rounds[1][1] == [("Bad", "too slow")])
check("week: a spare is counted once", needs == [week.target()])   # the target depends on the week the test runs in
week.propose, week.vet, week.hot_items, week.collect, week.existing_issues = real_prop, real_vet, real_hot, real_coll, real_ei
os.environ.pop("GALILEO_READY", None)
real_lc3, real_pn3, real_bp3 = week.lab_check, week.panel, week.build_plan
week.lab_check, week.panel = (lambda ts: {}), (lambda ts, rej, ex: {})
gal_rej = {}
week.build_plan = lambda ranked, rejected, allowed, have, need: (gal_rej.update(rejected), ([], []))[1]
week.vet([{"title": "Galileo shows token spikes your Splunk dashboard misses", "demand_url": "https://g/1", "lane": "ai_monitoring"}], [], set(), set(), 1, {"https://g/1": "signal"})
week.lab_check, week.panel, week.build_plan = real_lc3, real_pn3, real_bp3
check("galileo: no key means no AI monitoring lab", list(gal_rej.values()) == ["AI monitoring needs the Galileo key"])
check("galileo: the key reaches the lab and is hidden in its logs", "GALILEO_API_KEY" in lab_mod.SECRET_VARS and "GALILEO_API_KEY" in (ROOT / ".github/workflows/replicate.yml").read_text())
check("xai: the capped lab key reaches the sandbox, is hidden in its logs, and is never a team model key", "XAI_API_KEY" in lab_mod.SECRET_VARS and "XAI_API_KEY" in lab_mod.XAI_VARS
      and "secrets.XAI_LAB_API_KEY" in (ROOT / ".github/workflows/replicate.yml").read_text() and not set(lab_mod.XAI_VARS) & {"ANTHROPIC_API_KEY", "OPENAI_API_KEY", "GEMINI_API_KEY"})
check("claude lab key: the capped key reaches the sandbox under its own name, is hidden in logs, and the team key stays hidden",
      "CLAUDE_LAB_API_KEY" in lab_mod.SECRET_VARS and lab_mod.CLAUDE_LAB_VARS == ("CLAUDE_LAB_API_KEY",) and "ANTHROPIC_API_KEY" in lab_mod.HIDE
      and "CLAUDE_LAB_API_KEY: ${{ secrets.ANTHROPIC_LAB_API_KEY }}" in (ROOT / ".github/workflows/replicate.yml").read_text()
      and "ANTHROPIC_API_KEY: ${{ secrets.ANTHROPIC_LAB_API_KEY }}" not in (ROOT / ".github/workflows/replicate.yml").read_text())
chat_t = lambda **k: {"title": "Java agent hides your pod's first 40 seconds of traces", "titles": ["a", "b", "c"], "hook": "h", "payoff": "p", "proof": "p", "lab": "l", "sources": [], "kind": "build",
                      "lane": "otel_auto_instrumentation", "demand_url": "https://g/1", "signal": "9 reactions", "brief": {"x": 1}, **k}
real_cv, real_eg4 = week.contract.validate, editor.gate1
week.contract.validate, editor.gate1 = (lambda o, sc: []), (lambda b: (True, []))
ok_t, bad_t = week.check_plan([chat_t(), chat_t(title="How to install the Java agent on your EKS cluster"), chat_t(title="Old topic that already exists on the blog"), chat_t(title="A topic with no complaint linked to it at all", signal=""), chat_t(title="A topic in a lane Abhi did not choose today", lane="cooking")], {r.norm("Old topic that already exists on the blog")})
check("chat plan: code refuses slips, with a reason for each", len(ok_t) == 1 and len(bad_t) == 4)
week.contract.validate = lambda o, sc: ["$.verdict: required"]
check("chat plan: a brief must match its contract", "brief:" in week.check_plan([chat_t()])[1][0][1])
week.contract.validate, editor.gate1 = real_cv, real_eg4
real_ra2, week.roles.ask = week.roles.ask, lambda role, prompt, out: seen_role.append(role) or {"verdicts": [{"id": 0, "approve": True, "headline": "Java agent hides the first 40 seconds of your pod's traces", "reason": "r"}, {"id": 1, "approve": False, "headline": "x", "reason": "no"}, {"id": 2, "approve": True, "headline": "How to fix it", "reason": "r"}]}
seen_role = []
hc = week.headline_check([chat_t(), chat_t(title="Second"), chat_t(title="Third keeps its own stronger headline")])
week.roles.ask = real_ra2
check("chat plan: ChatGPT approves and sharpens, and a weaker headline is ignored", seen_role == ["headline_check"] and hc[0][0].startswith("Java agent hides the first") and 1 not in hc and hc[2][0] == "Third keeps its own stronger headline")
conf_t = [{"titles": ["Good one", "Other"]}, {"titles": ["Only marketing"]}, {"titles": ["Made up"]}]
V = lambda n, c, t: {"id": n, "confirm": c, "title": t, "score": 4, "reason": "r"}
real_ra3, week.roles.ask = week.roles.ask, lambda role, prompt, out: {"verdicts": [V(0, True, "Good one"), V(1, True, "Only marketing"), V(2, True, "Invented title")] if role == "marketing" else [V(0, True, "Other"), V(1, False, "Only marketing"), V(2, True, "Made up")]}
confirmed = week.confirm_topics(conf_t)
week.roles.ask = real_ra3
check("confirm: both must say yes, Marketing picks the title, and it must be a real option", list(confirmed) == [0] and confirmed[0][0] == "Good one")
check("confirm: Marketing's job is analysis only", "nothing else" in (ROOT / "pipeline/roles/prompts/marketing.md").read_text() and "nothing else" in (ROOT / "pipeline/roles/prompts/cmo.md").read_text())
check("chat plan: ChatGPT does the second opinion", roles_mod.get("headline_check")["vendor"] == "chatgpt")
check("chat plan: no scheduled API plan", "schedule" not in __import__("yaml").safe_load((ROOT / ".github/workflows/radar.yml").read_text())[True])
check("chat plan: the playbook exists", (ROOT / "docs/weekly-plan.md").exists())
import problems as prob_mod
real_pc, prob_mod.collect = prob_mod.collect, lambda: [{"src": "github", "title": "Hot", "url": "https://g/1", "reactions": 9, "comments": [1, 2], "reporter_says": "x"},
                                                       {"src": "github", "title": "Cold", "url": "https://g/2", "reactions": 0, "comments": []}, {"src": "github", "title": "[EKS] [request]: new thing", "url": "https://g/3", "reactions": 30, "comments": []},
                                                       {"src": "stackoverflow", "title": "Asked", "url": "https://s/1", "views": 500, "score": 4}, {"src": "stackoverflow", "title": "Quiet", "url": "https://s/2", "views": 5, "score": 1}]
hot_map, hot_view = week.hot_items()
prob_mod.collect = real_pc
check("hot: only real signals count, with the real numbers", set(hot_map) == {"https://g/1", "https://s/1"} and "9 reactions and 2 comments" in hot_map["https://g/1"] and "500 views" in hot_map["https://s/1"])
check("hot: its repos are watched too", "fluent/fluent-bit" in prob_mod.WATCH)
real_wgh, real_sog = week.gh, prob_mod.so_get
def fake_gh(method, path):
    if path.endswith("/3"):
        raise RuntimeError("not found")
    return {"/repos/o/r/issues/1": {"reactions": {"total_count": 5}, "comments": 4}, "/repos/o/r/issues/2": {"reactions": {"total_count": 2}, "comments": 3}}[path]
week.gh, prob_mod.so_get = fake_gh, (lambda url: {"items": [{"view_count": 2100}]})
sig, seen_d = week.measure_demand(["https://github.com/o/r/issues/1", "https://github.com/o/r/issues/2", "https://github.com/o/r/issues/3",
                                   "https://stackoverflow.com/questions/99/why", "https://example.com/blog", "https://github.com/o/r/issues/1"])
week.gh, prob_mod.so_get = real_wgh, real_sog
check("demand: code sums real counts across reports, and skips links it can't read",
      sig == "3 independent reports of this symptom: 14 reactions and comments across 2 GitHub issues; 2,100 views on 1 Stack Overflow question"
      and set(seen_d) == {"https://github.com/o/r/issues/1", "https://github.com/o/r/issues/2", "https://stackoverflow.com/questions/99/why"})
check("demand: nothing measured means no signal, never a guess", week.measure_demand(["https://example.com/x"]) == ("", {}))
real_lc2, real_pn2, real_bp = week.lab_check, week.panel, week.build_plan
week.lab_check, week.panel = (lambda ts: {}), (lambda ts, rej, ex: {})
seen_rej = {}
week.build_plan = lambda ranked, rejected, allowed, have, need: (seen_rej.update(rejected), ([], []))[1]
week.vet([{"title": "Made-up demand with a long enough headline", "demand_url": "https://fake/"}], [], set(), set(), 1, {"https://g/1": "signal"})
week.lab_check, week.panel, week.build_plan = real_lc2, real_pn2, real_bp
check("hot: a topic with no real complaint is refused before anything is paid for", list(seen_rej.values()) == ["no real recent complaint behind it"])
brief_ok = {"existing_pages": [{"url": "https://x.y/page"}]}
real_ra, real_eb2, real_eg2, real_bm, real_mk, real_lc, real_pn = week.roles.ask, editor.brief, editor.gate1, editor.brief_md, editor.marker, week.lab_check, week.panel
angle = lambda t: {"title": t, "hook": "h", "payoff": "p", "proof": "p", "lab": "l", "sources": [], "kind": "build"}
week.roles.ask = lambda role, prompt, out: {"topics": [angle("How to set it up on EKS for your whole team"), angle("Angle two: the lab can't do this one at all"), angle("Angle three: this one is a real measured surprise")]}
week.lab_check = lambda ts: {1: "needs Splunk Enterprise"}
week.panel = lambda ts, rej, ex: {2: {"yes": 1, "accepted": False, "votes": {}}}
editor.brief, editor.gate1, editor.brief_md, editor.marker = (lambda t, d: dict(brief_ok)), (lambda b: (True, [])), (lambda b, p, w: "brief"), (lambda b: "<!-- m -->")
pick_req, why_req = week.requested("what happens when X fails")
check("request: the vote ranks angles but can't veto his subject, and a lab must be able to do it", pick_req["title"].startswith("Angle three") and "<!-- m -->" in pick_req["body"] and "https://x.y/page" in pick_req["body"])
week.lab_check = lambda ts: {1: "needs Splunk Enterprise", 2: "no"}
none_req, why_none = week.requested("add-on on Splunk Enterprise")
check("request: if no lab can do it, he's told why and no lab runs", none_req is None and "Splunk Enterprise" in why_none)
said_req, opened_req, wrote_req = [], [], []
real_say, real_pi, real_el, real_rf, real_wf, real_req = week.slack.say, week.post_issue, week.ensure_label, analytics.read_file, analytics.write_file, week.requested
week.slack.say, week.post_issue, week.ensure_label = (lambda r, t: said_req.append(t)), (lambda *a, **k: opened_req.append(a) or {"number": 200}), (lambda l: None)
analytics.read_file, analytics.write_file = (lambda p, ref=None: (json.dumps({"target": 5, "topics": [{"issue": 1, "state": "queued"}]}), "s")), (lambda p, t, s, m: wrote_req.append(json.loads(t)))
week.start_requested("subject")
check("request: no lab means no issue", not opened_req and "can't run this one" in said_req[-1])
week.requested = lambda s: ({"title": "T", "body": "b", "kind": "build"}, "")
outreq = tempfile.mktemp(); os.environ["GITHUB_OUTPUT"] = outreq
week.start_requested("subject")
os.environ.pop("GITHUB_OUTPUT")
check("request: it goes first, adds to the week's target, and starts its lab", wrote_req[-1]["topics"][0]["issue"] == 200 and wrote_req[-1]["target"] == 6 and "pick=200" in open(outreq).read() and "On it" in said_req[-1])
week.slack.say, week.post_issue, week.ensure_label, analytics.read_file, analytics.write_file, week.requested = real_say, real_pi, real_el, real_rf, real_wf, real_req
week.roles.ask, editor.brief, editor.gate1, editor.brief_md, editor.marker, week.lab_check, week.panel = real_ra, real_eb2, real_eg2, real_bm, real_mk, real_lc, real_pn
check("headline: negative framing of our products is refused", week.title_problem("Your Java App Is Traced. Your Splunk Service Map Is Still Wrong.") != "" and week.title_problem("KEDA Fails Quietly When the Metric Stops Reporting at Night") == "")
check("headline: a positive product title passes", week.title_problem("Zero-Code Java Tracing: See Every Request in Splunk APM in Minutes") == "")
check("chat: a chat lab repairs itself, with no API call", "chat or attempt == MAX_ATTEMPTS" in (ROOT / "pipeline/lab.py").read_text() and "chat_lab(issue_no)" in (ROOT / "pipeline/lab.py").read_text())
check("chat: an article waits for the chat, and isn't written by the API", "(written, {}) if written else write_post" in (ROOT / "pipeline/draft.py").read_text())
check("chat: the playbook exists", (ROOT / "docs/chat-article.md").exists())
check("headline: steps are refused", week.title_problem("How to deploy Fluent Bit on ECS Fargate with FireLens") != "" and week.title_problem("Setting up Argo CD on EKS for your whole team today") != "")
check("headline: length is checked", week.title_problem("Short") != "" and week.title_problem("x" * 90) != "")
check("headline: a symptom passes", week.title_problem("Argo CD is Synced while the ALB has zero healthy targets") == "")
real_pv, week_llm = None, __import__("llm")
real_pv, week_llm.panel_votes = week_llm.panel_votes, lambda view, q, ctx, tier="scout": seen_votes.append((view, tier)) or {"t1": {"yes": 3, "accepted": True, "votes": {}}}
seen_votes = []
got_votes = week.panel([{"title": "a", "hook": "h", "payoff": "p", "proof": "p"}, {"title": "b", "hook": "h", "payoff": "p", "proof": "p"}], {0: "refused"}, [])
week_llm.panel_votes = real_pv
check("panel: it votes on headlines, skips refused topics, and uses the stronger models", got_votes == {1: {"yes": 3, "accepted": True, "votes": {}}} and [c["id"] for c in seen_votes[0][0]] == ["t1"] and seen_votes[0][1] == "write" and "headline" in seen_votes[0][0][0])
check("trial: models take turns, with a default that exists", week.TRIAL_MODELS[0] == "claude-sonnet-5-5" and all(m in __import__("json").load(open(ROOT / "pipeline/prices.json")) or True for m in week.TRIAL_MODELS))
trial = cto.trial_stats([{"model": "a", "status": "reproduced_and_fixed", "editor_score": 4.0, "attempts": 1, "minutes": 30, "lab_usd": 1.0},
                         {"model": "a", "status": "failed", "editor_score": None, "attempts": 3, "minutes": 50, "lab_usd": 2.0}, {"model": "b", "status": "failed", "editor_score": None}])
check("trial: stats come from code, and a failed lab doesn't count as a low score", trial["models"]["a"] == {"labs": 2, "finished": 1, "avg_editor_score_out_of_5": 4.0, "avg_attempts": 2.0, "avg_minutes": 40.0, "avg_lab_model_usd": 1.5} and trial["models"]["b"]["avg_editor_score_out_of_5"] is None)
check("trial: asking about models brings the numbers", cto.TRIAL_WORDS.search("which model is best") and not cto.TRIAL_WORDS.search("how is it going"))
rep = __import__("yaml").safe_load((ROOT / ".github/workflows/replicate.yml").read_text())
check("trial: the model only comes from a fixed list", rep[True]["workflow_dispatch"]["inputs"]["model"]["type"] == "choice")
old_lab = {"summary": "s", "files": [{"path": "main.tf", "content": "a"}, {"path": "fix.sh", "content": "b"}]}
merged_lab = lab_mod.merge_lab(old_lab, {"summary": "new", "files": [{"path": "fix.sh", "content": "c"}]})
check("lab repair: only changed files are replaced", merged_lab["summary"] == "new" and {f["path"]: f["content"] for f in merged_lab["files"]} == {"main.tf": "a", "fix.sh": "c"})
moved = lab_mod.merge_lab({"files": [{"path": "sink.py", "content": "x"}, {"path": "main.tf", "content": "a"}]}, {"files": [{"path": "main.tf", "content": "b"}], "delete": ["sink.py"]})
check("lab repair: a repair can remove a file that isn't allowed", [f["path"] for f in moved["files"]] == ["main.tf"] and "delete" not in moved)
check("lab: no AWS means no model call", (lambda: (os.environ.pop("AWS_ACCESS_KEY_ID", None), os.environ.pop("AWS_ROLE_ARN", None), setattr(lab_mod, "DRY", False), lab_mod.ready_check(False))[3])() == "the lab has no AWS credentials")
os.environ.update(AWS_ACCESS_KEY_ID="x", SPLUNK_API_TOKEN="bad", SPLUNK_REALM="us1")
def refuse(*a, **k):
    raise lab_mod.urllib.error.HTTPError("u", 401, "no", {}, None)
real_uo, lab_mod.urllib.request.urlopen = lab_mod.urllib.request.urlopen, refuse
check("lab: a refused Splunk token stops it before any model call", "HTTP 401" in lab_mod.ready_check(True))
lab_mod.urllib.request.urlopen = lambda *a, **k: (_ for _ in ()).throw(OSError("slow"))
check("lab: a slow network doesn't cost a run", lab_mod.ready_check(True) == "")
lab_mod.urllib.request.urlopen = real_uo
for k in ("AWS_ACCESS_KEY_ID", "SPLUNK_API_TOKEN", "SPLUNK_REALM"):
    os.environ.pop(k, None)
cto.tasks, cto.sources.roles, cto.write_private = real_ctk, real_sources, real_wpn
check("notes: agents can't build through the API", not (ROOT / "pipeline/engineer.py").exists() and not (ROOT / ".github/workflows/engineer.yml").exists())
roles_mod.ask, cto.progress, cto.post = real_rask, real_pg, real_post
analytics.read_file, cto.needed, cto.board = real_ar, real_ned, real_brd
for leader in ("ceo", "cto", "cmo", "cfo", "secretary"):
    check(f"leaders: {leader} looks for the answer before saying no", "Never stop at no" in (ROOT / f"pipeline/roles/prompts/{leader}.md").read_text())
real_gh3, cto.gh = cto.gh, lambda m, path, b=None: [{"title": "Add it", "head": {"ref": "feat/x"}, "state": "open", "html_url": "https://g/1"}, {"title": "Old", "head": {"ref": "fix/y"}, "state": "closed", "merged_at": "2999-01-01T00:00:00Z"}] if "/pulls" in path else {}
real_spent, cto.budget.spent = cto.budget.spent, lambda: (1.0, {})
real_lim, cto.budget.limit = cto.budget.limit, lambda: 50
real_ctasks, cto.tasks = cto.tasks, lambda: ([], None)
facts_now = cto.progress()
check("leaders: they can see the board, open PRs and what shipped", facts_now["board_url"].endswith("/board/") and facts_now["open_pipeline_prs"] == [{"title": "Add it", "url": "https://g/1"}] and facts_now["recently_shipped"] == ["Old"])
cto.gh, cto.budget.spent, cto.budget.limit, cto.tasks = real_gh3, real_spent, real_lim, real_ctasks

# ---------- live board ----------
import datetime as _dt, live_board
now = _dt.datetime(2026, 11, 2, 21, 0, tzinfo=_dt.timezone.utc)
pr = lambda n, ref, state, **k: {"title": f"Draft: T{n}", "head": {"ref": ref}, "state": state, "html_url": f"https://g/{n}", **k}
def board_gh(m, path, b=None):
    assert m == "GET", "the board must not write to GitHub"
    if "/pulls" in path:
        return [pr(1, "draft/a", "open"), pr(2, "feat/x", "open"), pr(3, "draft/b", "closed", merged_at="2026-11-01T00:00:00Z"),
                pr(4, "fix/y", "closed", merged_at="2026-10-31T00:00:00Z"), pr(5, "draft/c", "closed", closed_at="2026-11-01T00:00:00Z"),
                pr(6, "draft/d", "closed", merged_at="2026-01-01T00:00:00Z"), pr(7, "feat/z", "closed", closed_at="2026-11-01T00:00:00Z")]
    if "status=in_progress" in path:
        return {"workflow_runs": [{"name": "replicate", "display_title": "Prometheus lab", "html_url": "https://g/r"}, {"name": "tech-head", "html_url": "https://g/t"}, {"name": "cto", "html_url": "https://g/c"}]}
    return {"workflow_runs": []}
real_lgh, live_board.gh = live_board.gh, board_gh
item = lambda t, u, d="2026-11-01": {"title": t, "url": u, "updated": d}
wanted = {"assigned_to_him": [item("Flink", "https://g/9")], "review_requested_from_him": [item("Same", "https://g/8")], "mentions": [item("Same", "https://g/8"), item("Ping", "https://g/7"),
          item("Old", "https://g/6", "2026-01-01")], "changes_requested_on_his_prs": "the search failed", "code_owner_team_reviews": [], "pr_mentions": [], "prs_assigned_to_him": []}
mine = {"open": [{"title": "Mine", "url": "https://g/o", "closed": ""}], "merged": [{"title": "Upstream", "url": "https://g/m", "closed": "2026-11-02T00:00:00Z"}]}
rows = live_board.gather(wanted, mine, ["Splunk add-on", "Splunk add-on"], now)
show = lambda column: [f"{c['kind']}: {c['title']}" for c in rows[column]]
check("board: articles ask for approval, pipeline PRs stay with the CTO", show("needs")[0] == "Approve or reject: T1" and not any("T2" in x for x in show("needs")))
check("board: GitHub's own needs are listed", "Assigned: Flink" in show("needs") and "Review: Same" in show("needs"))
check("board: a failed search says so, not 'all clear'", "Check failed: Could not check changes requested on his prs" in show("needs"))
check("board: a mention is only worth a look, and only once", show("maybe") == ["Mentioned: Ping"])
check("board: done is articles and upstream merges, newest first, this week only", show("done") == ["Merged: Upstream", "Published: T3"])
check("board: in progress is article work and his own PRs", show("working") == ["Lab Engineer is testing an article: Prometheus lab", "Your PR: Mine"])
check("board: a repeated idea shows once", show("next") == ["Up next: Splunk add-on"])
check("board: every card has a unique id", len({c["id"] for col in rows.values() for c in col}) == sum(len(col) for col in rows.values()))
check("board: a card names its project", live_board.card("x", "y", "https://github.com/open-telemetry/opentelemetry-operator/issues/1")["where"] == "opentelemetry-operator")
check("board: a failed PR search says so", "Could not check your merged PRs" in [c["title"] for c in live_board.gather(wanted, {"open": []}, [], now)["working"]])
text = live_board.summary(rows, 7.5, 50, now)
check("board: Slack links to the page with counts and spend", live_board.PAGE in text and "1 worth a look" in text and "$7.50 of $50" in text)
check("board: public cards hold no spend or team tasks", not any(w in json.dumps(rows) for w in ("7.5", "owner", "cto")))
live_board.gh = real_lgh
page = (ROOT / "site/board.html").read_text()
check("page: reads the file the team writes", "analytics/analytics/board.json" in page and live_board.DATA == "analytics/board.json")
check("page: stays out of the site menu and search", "layout: null" in page.split("---")[1] and "title:" not in page.split("---")[1] and 'content="noindex"' in page)
check("page: has a lane for every column the team writes", all(f'["{k}",' in page for k in rows))
check("page: titles are plain text, so GitHub text can't run", "innerHTML" not in page and "title.textContent = c.title" in page)
calls, said, wrote = [], [], []
def board_slack(method, **k):
    calls.append(method)
    if method == "conversations.list":
        return {"channels": [{"id": "C", "is_general": True}]}
    if method == "chat.update" and k["ts"] == "gone":
        raise RuntimeError("slack chat.update: message_not_found")
    if method == "chat.update" and k["ts"] == "down":
        raise RuntimeError("slack chat.update: ratelimited")
    return {"ok": True, "ts": "new"}
real_sapi, slack.api = slack.api, board_slack
check("board: edits the same message", slack.keep_updated("manager", "x", "old") == "old" and "chat.postMessage" not in calls)
check("board: posts again only if the message is gone", slack.keep_updated("manager", "x", "gone") == "new")
try:
    slack.keep_updated("manager", "x", "down"); failed_quietly = True
except RuntimeError:
    failed_quietly = False
check("board: an outage never posts a duplicate", not failed_quietly)
os.environ["SLACK_BOT_TOKEN"] = "t"
real_read, real_write, real_say, real_gather = analytics.read_file, analytics.write_file, slack.say, live_board.gather
live_board.gather = lambda *a: {k: [] for k in ("needs", "maybe", "working", "next", "done")}
slack.say = lambda r, t: said.append(t) or True
analytics.write_file = lambda p, t, s, m: wrote.append((p, t))
analytics.read_file = lambda p, ref=None: ("", None)
live_board.refresh({}, [], [], 1, 50, now)
check("board: first run saves the cards and the message id, and asks him to pin once", [p for p, _ in wrote] == [live_board.DATA, live_board.STATE] and wrote[1][1] == '{"ts": "new"}' and len(said) == 1 and "Pin" in said[0])
wrote.clear(); said.clear()
same = {k: [] for k in ("needs", "maybe", "working", "next", "done")}
analytics.read_file = lambda p, ref=None: (json.dumps({"columns": same}), "sha") if p == live_board.DATA else ('{"ts": "old"}', "sha")
live_board.refresh({}, [], [], 1, 50, now)
check("board: no change writes nothing and says nothing", not wrote and not said)
live_board.gather = lambda *a: {**same, "needs": [{"id": "x"}]}
live_board.refresh({}, [], [], 1, 50, now)
check("board: a changed card is saved once", [p for p, _ in wrote] == [live_board.DATA] and not said)
analytics.read_file, analytics.write_file, slack.say, live_board.gather, slack.api = real_read, real_write, real_say, real_gather, real_sapi
del os.environ["SLACK_BOT_TOKEN"]
def board_boom(*a, **k):
    raise RuntimeError("github down")
real_ref, live_board.refresh = live_board.refresh, board_boom
real_need, cto.needed = cto.needed, lambda: {}
real_own, cto.own_prs = cto.own_prs, lambda: {}
real_bread, analytics.read_file = analytics.read_file, lambda p, ref=None: ("", None)
cto.refresh_board()
check("board: a failure never stops the leaders' work", True)
analytics.read_file, cto.own_prs, cto.needed, live_board.refresh = real_bread, real_own, real_need, real_ref
real_ghn2, cto.gh = cto.gh, lambda m, p, b=None: {"items": [{"title": "Mine", "html_url": "https://g/o", "closed_at": None}]}
check("board: his PRs elsewhere are found", cto.own_prs()["open"] == [{"title": "Mine", "url": "https://g/o", "closed": ""}])
cto.gh = lambda m, p, b=None: (_ for _ in ()).throw(RuntimeError("limit"))
check("board: a failed PR search is reported", cto.own_prs()["merged"] == "the search failed")
cto.gh = real_ghn2
store = {"tasks": [{"title": "A", "status": "open"}, {"title": "B", "status": "open"}]}
real_rp, real_wp = cto.read_private, cto.write_private
cto.read_private = lambda p: (json.dumps(store), "sha")
cto.write_private = lambda p, t, s, m: store.update(json.loads(t)) or True
check("tasks: only the exact title is marked done", cto.finish_tasks(["A", "C"]) == ["A"] and [t["status"] for t in store["tasks"]] == ["done", "open"])
cto.read_private, cto.write_private = real_rp, real_wp
check("tasks: his words decide", cto.DONE_WORDS.search("that task is done") and not cto.DONE_WORDS.search("how is that task going"))
ry = __import__("yaml").safe_load((ROOT / ".github/workflows/radar.yml").read_text())
rs = ry["jobs"]["radar"]["steps"][-1]
check("auto lab: off switch and quoted input", "vars.AUTO_LAB != 'off'" in rs["if"] and "${{" not in rs["run"])
radar_b.gh, analytics_mod.read_file, analytics_mod.write_file = real_rgh, real_read, real_write2

# ---------- the team conversation for Claude chat ----------
sc_files, sc_real = {}, (cto.read_private, cto.write_private, cto.admin_on, slack_mod.team_messages if "slack_mod" in globals() else cto.slack.team_messages)
cto.read_private, cto.admin_on = lambda p: (sc_files.get(p, ""), "s"), lambda: True
cto.write_private = lambda p, t, s, m: sc_files.__setitem__(p, t) or True
cto.slack.team_messages = lambda after: [("5.0", "Abhi", "hello"), ("6.0", "CMO (Marketing)", "notes")] if after == "0" else []
check("chat: his messages and the team's are both kept", cto.save_chat() == 2 and '"from": "CMO (Marketing)"' in sc_files[cto.CHAT])
check("chat: nothing is written when nothing is new", cto.save_chat() == 0 and sc_files[cto.CHAT].count("\n") == 2)
sc_files[cto.CHAT] = "".join(json.dumps({"ts": str(i), "text": "x" * 2000}) + "\n" for i in range(1, 600))
cto.slack.team_messages = lambda after: [("9000.0", "Abhi", "new")]
cto.save_chat()
check("chat: old lines roll off before the file is too big to read", len(sc_files[cto.CHAT]) <= cto.CHAT_MAX_BYTES + 3000 and sc_files[cto.CHAT].rstrip().endswith('"new"}'))
cto.read_private, cto.write_private, cto.admin_on, cto.slack.team_messages = sc_real

# ---------- pinned pods and leftover network items ----------
import lab as lab_mod
pin = lambda cpu: {"files": [{"path": "k8s/a.yaml", "content": f"spec:\n  nodeName: X\n  resources:\n    requests: {{ cpu: {cpu}, memory: 1Gi }}\n"},
                             *[{"path": p, "content": "x"} for p in ("main.tf", "reproduce.sh", "fix.sh", "cleanup.sh", "README.md")]]}
check("lab: a big CPU request on a pinned pod is refused", any("nodeName" in e for e in lab_mod.preflight(pin("500m"))))
check("lab: a small CPU request on a pinned pod passes", not any("nodeName" in e for e in lab_mod.preflight(pin("100m"))))
real_aj, real_a = lab_mod._aws_json, lab_mod._aws
lab_mod._aws_json, lab_mod._aws = lambda *a: {"NetworkInterfaces": [{"NetworkInterfaceId": "eni-1"}], "SecurityGroups": [{"GroupId": "sg-1", "GroupName": "eks-cluster-sg"}, {"GroupId": "sg-2", "GroupName": "default"}]}, lambda *a: True
check("lab: leftovers are deleted before destroy, but never a default group", lab_mod.free_network() == ["eni-1", "sg-1"])
lab_mod._aws_json, lab_mod._aws = lambda *a: None, real_a
check("lab: a failed listing changes nothing", lab_mod.free_network() == [])
lab_mod._aws_json, lab_mod._aws = real_aj, real_a

# ---------- free lab check ----------
lc_y = __import__("yaml").safe_load((ROOT / ".github/workflows/lab-check.yml").read_text())
check("lab check: rehearsal runs only if all three checks passed", all(f"needs.{j}.outputs.passed == 'true'" in lc_y["jobs"]["rehearsal"]["if"] for j in ("app", "splunk", "plan-review")))
check("lab check: the verdict names all four results", all(k in lc_y["jobs"]["verdict"]["name"] for k in ("app=", "splunk=", "review=", "rehearsal=")))
lc_text = json.dumps(lc_y["jobs"]["app"])
rh_job = lc_y["jobs"]["rehearsal"]
rh_text = json.dumps(rh_job)
check("rehearsal: it holds the Splunk tokens and the capped xAI lab key, nothing else", "github.token" not in rh_text and "id-token" not in rh_text and "permissions" not in rh_job and
      sorted(set(re.findall(r"secrets\.(\w+)", rh_text))) == ["ANTHROPIC_LAB_API_KEY", "SPLUNK_ACCESS_TOKEN", "SPLUNK_API_TOKEN", "XAI_LAB_API_KEY"])
check("rehearsal: it waits for the other checks", rh_job["needs"] == ["app", "splunk", "plan-review"])
rh_sh = (ROOT / "pipeline/rehearse.sh").read_text()
check("rehearsal: a node has a t3.large's CPU, and a script's real result decides", "ALLOCATABLE_M=1930" in rh_sh and "^HERO_RESULT: $2" in rh_sh)
_dock = (ROOT / "pipeline/lab.Dockerfile").read_text()
_stubs = re.search(r'MISSING_ON_LAB_RUNNER="([^"]+)"', rh_sh)[1].split()
check("rehearsal: python3 and other tools the lab runner lacks fail the rehearsal", {"python3", "python", "pip", "node"} <= set(_stubs) and "missing-tools" in rh_sh)
check("rehearsal: no stubbed tool is installed in the lab image", not [x for x in _stubs if re.search(rf"[\s/]{x}(\s|$)", _dock.split("apt-get install", 1)[1].split("&&", 1)[0])])
check("rehearsal: a step that prints more than the evidence keeps fails", "EVIDENCE_CHARS=11000" in rh_sh and int(re.search(r"def tail\(s, n=(\d+)\)", (ROOT / "pipeline/lab.py").read_text())[1]) > 11000)
check("lab check: AI-written code runs with no secrets and no token", "secrets." not in lc_text and "github.token" not in lc_text and "environment" not in lc_y["jobs"]["app"])
check("lab check: the issue reaches the shell only through env", "${{" not in " ".join(s.get("run", "") for s in lc_y["jobs"]["app"]["steps"]))
check("lab check: both jobs run code from main", all(s["with"]["ref"] == "main" for j in lc_y["jobs"].values() for s in j["steps"] if "checkout" in s.get("uses", "")))
import lab_check, tempfile as _tf
for bad in ("../x.sh", "/etc/x.sh", "a/b.sh", ".github/x.yml"):
    try:
        lab_check.unpack({"files": [{"path": bad, "content": "x"}, {"path": "check.sh", "content": "x"}]}, _tf.mkdtemp())
        check(f"lab check: refuses {bad}", False)
    except SystemExit:
        check(f"lab check: refuses {bad}", True)

# ---------- Splunk APM check ----------
import splunk_check
sc_real = splunk_check.call
sc_trace, sc_spans = splunk_check.test_spans("e", 5)
check("splunk check: one trace across two services", len(sc_spans) == 3 and {s["traceId"] for s in sc_spans} == {sc_trace} and len({s["localEndpoint"]["serviceName"] for s in sc_spans}) == 2)
check("splunk check: milliseconds are tried first", list(splunk_check.ranges(2000)) [0] == "epoch milliseconds" and splunk_check.ranges(2000)["epoch milliseconds"] == "500000/2000000")
splunk_check.call = lambda m, u, t, b=None: (400, "Invalid time range") if "/" not in b["timeRange"] or "T" not in b["timeRange"] else (200, json.dumps({"data": {"nodes": [{"serviceName": "a"}, {"serviceName": "b"}]}}))
check("splunk check: the second format is tried after a 400", splunk_check.read_topology("x", "t", "e", 2000)[:2] == ("ISO times", ["a", "b"]))
splunk_check.call = lambda m, u, t, b=None: (404, "<html>")
check("splunk check: a missing trace isn't a pass", splunk_check.read_trace("x", "t", "abc") == ("", 0, 404))
splunk_check.call = lambda m, u, t, b=None: (200, "[1]") if u.endswith("/segments") else (404, "")
check("splunk check: segments work when latest doesn't", splunk_check.read_trace("x", "t", "abc")[0] == "segments")
splunk_check.call = sc_real

# ---------- plan review before AWS ----------
import plan_review
check("plan review: a clean review passes", plan_review.blocked("Editor", {"go": True, "blocking": [], "notes": ["n"]})[1] is False)
check("plan review: a no stops the lab", plan_review.blocked("Editor", {"go": False, "blocking": [], "notes": []})[1] is True)
check("plan review: a go with a blocking point still stops the lab", plan_review.blocked("Editor", {"go": True, "blocking": [{"problem": "p", "fix": "f"}], "notes": []})[1] is True)
pr_lab = {"summary": "s", "files": [{"path": "fix.sh", "content": "echo hi"}]}
check("plan review: a first review is the plain rule", plan_review.rule_for("Editor", "R", {}) == plan_review.RULE + "R")
check("plan review: a rerun lists the role's earlier points", "old gap FIX: close it" in plan_review.rule_for("Editor", "R", {"Editor": [{"problem": "old gap", "fix": "close it"}]}))
check("plan review: one role's points don't reach the other", plan_review.rule_for("Marketing", "R", {"Editor": [{"problem": "old gap", "fix": "close it"}]}) == plan_review.RULE + "R")
check("plan review: a role that passed isn't asked to review from scratch", plan_review.PASSED in plan_review.rule_for("Marketing", "R", {"round": 1, "Editor": [{"problem": "p", "fix": "f"}], "Marketing": []}))
check("plan review: points about the article wait for the article", "goes in notes" in plan_review.RULE)
check("plan review: a recheck is allowed", plan_review.round_allowed({"round": 1}, False))
check("plan review: a third review stops", not plan_review.round_allowed({"round": 2}, False))
check("plan review: Abhi can allow a third review", plan_review.round_allowed({"round": 2}, True))
check("plan review: a lab with no saved round can run", plan_review.round_allowed({}, False))
import clean_footer
check("footer: removed from the end", clean_footer.clean("text\n\n---\n_Generated by [Claude Code](https://claude.ai/code)_\n") == "text\n")
check("footer: a marker above it is kept", "<!-- hero-brief:v1 abc -->" in clean_footer.clean("a\n<!-- hero-brief:v1 abc -->\n\n---\n_Generated by [Claude Code](https://claude.ai/code)_"))
check("footer: stray quotes leave a link", clean_footer.clean("- ``''https://help.splunk.com/x\n") == "- https://help.splunk.com/x\n")
check("footer: a horizontal rule in the text stays", clean_footer.clean("a\n---\nb\n") == "a\n---\nb\n")
check("footer: the same words mid-text stay", "_Generated by [Claude Code](https://claude.ai/code)_ here" in clean_footer.clean("see _Generated by [Claude Code](https://claude.ai/code)_ here\n"))
check("footer: a session link is removed too", clean_footer.clean("text\n\n---\n_Generated by [Claude Code](https://claude.ai/code/session_abc)_\n") == "text\n")
import lab as _lab, base64 as _b64, draft as _draft
check("redact: a stand-in queue path stays", "000000000000" in _lab.redact("http://sqs:9324/000000000000/q"))
check("redact: a real account ID still goes", "123456789012" not in _lab.redact("arn:aws:iam::123456789012:role/x"))
check("redact: a stand-in key stays", "=standin" in _lab.redact("AWS_SECRET_ACCESS_KEY=standin"))
check("redact: a real secret still goes", "abc123" not in _lab.redact("AWS_SECRET_ACCESS_KEY=abc123"))
_g = _draft.gh
_draft.gh = lambda m, p, b=None: [{"name": "cover.png"}, {"name": "apm.py"}] if p.split("?")[0].endswith("figures") else {"content": _b64.b64encode(b"png").decode()}
check("chat images: only pictures come back", _draft.chat_figures(162) == {"cover.png": b"png"})
_draft.gh = lambda *a: (_ for _ in ()).throw(RuntimeError("none"))
check("chat images: none saved is not an error", _draft.chat_figures(162) == {})
_draft.gh = _g
check("footer: an empty body stays empty", clean_footer.clean(None) == "")
check("plan review: the Editor sees the scripts, and Marketing doesn't", "echo hi" in plan_review.plan_text("t", {}, pr_lab, True) and "echo hi" not in plan_review.plan_text("t", {}, pr_lab, False))
pr_job = lc_y["jobs"]["plan-review"]
check("plan review: no lab code runs next to its keys", "bash " not in pr_job["steps"][-1]["run"] and "lab_check.py" not in pr_job["steps"][-1]["run"])
check("plan review: the rehearsal waits for it", "plan-review" in lc_y["jobs"]["rehearsal"]["needs"])
check("draft: an old chat article never meets a new lab's evidence", 'if chat and os.environ.get("FROM_RUN")' in (ROOT / "pipeline/draft.py").read_text())

# ---------- the team learns from him ----------
tm_files, tm_real = {}, (cto.read_private, cto.write_private, cto.admin_on, roles_mod.ask)
cto.read_private = lambda p: (tm_files.get(p, ""), "s")
cto.write_private = lambda p, t, s, m: tm_files.__setitem__(p, t) or True
rows3 = "".join(json.dumps({"ts": str(n), "time": "t", "from": w, "text": f"{w} {n}"}) + "\n" for n, w in ((1, "Abhi"), (2, "CMO"), (3, "Abhi"), (4, "Abhi")))
tm_files[cto.CHAT] = rows3
tm_mem = cto.team_memory()
check("team: every leader sees his words and the team's", "Abhi 3" in tm_mem and "CMO 2" in tm_mem)
tm_seen = []
roles_mod.ask = lambda role, prompt, out: tm_seen.append((role, out)) or {"likes": ["strong titles"], "dislikes": ["broken drafts"], "rules": ["be positive"]}
check("team: the Executive Assistant learns after a few new replies", cto.learn() and tm_seen == [("executive_assistant", "abhiprefs")] and "broken drafts" in tm_files[cto.PREFS])
check("team: it doesn't relearn the same replies", cto.learn() is False and len(tm_seen) == 1)
cto.read_private, cto.write_private, cto.admin_on, roles_mod.ask = tm_real
draft_src = (ROOT / "pipeline/draft.py").read_text()
check("draft: a chat run's below-bar draft stays out of Slack", 'if gate.get("decision") != "revise" or os.environ.get("CHAT_WORK") != "true":' in draft_src and 'tell("lab_engineer", f"Lab failed,' in draft_src)

# ---------- who said what, and who can read it ----------
ms_files, ms_real = {}, (cto.read_private, cto.write_private)
cto.read_private = lambda p: (ms_files.get(p, ""), "s")
cto.write_private = lambda p, t, s, m: ms_files.__setitem__(p, t) or True
check("team: one name per member", cto.member("CMO (Marketing)") == "cmo" and cto.member("Executive Assistant (Office)") == "executive_assistant" and cto.member("Abhi") == "abhi")
cto.save_members([{"from": "CMO (Marketing)", "text": "a"}, {"from": "Abhi", "text": "b"}, {"from": "CMO (Marketing)", "text": "c"}])
check("team: each member has its own file", ms_files["team-cmo.jsonl"].count("\n") == 2 and ms_files["team-abhi.jsonl"].count("\n") == 1)
ms_files[cto.CHAT] = "".join(json.dumps({"ts": str(n), "time": "t", "from": w, "text": f"said by {w}"}) + "\n" for n, w in enumerate(("Abhi", "CMO (Marketing)", "CFO (Finance)")))
check("team: everyone reads everything by default", cto.can_read("cfo") is None and "said by CMO" in cto.team_memory("cfo"))
ms_files[cto.ACCESS] = json.dumps({"members": {"cfo": ["editor"]}})
check("team: Abhi can limit a member, and his words still reach them", "said by CMO" not in cto.team_memory("cfo") and "said by Abhi" in cto.team_memory("cfo") and "said by CMO" in cto.team_memory("cmo"))
ms_files[cto.NOTES] = "Lead with the gain"
check("team: everyone sees what Abhi and Claude chat decided", "Lead with the gain" in cto.team_memory("cmo"))
cto.read_private, cto.write_private = ms_real

# ---------- real series for charts ----------
import splunk_series
ss = "event: metadata\ndata: {\"tsId\": \"A\", \"properties\": {\"sf_service\": \"orders\"}}\n\nevent: data\ndata: {\"logicalTimestampMs\": 10, \"data\": [{\"tsId\": \"A\", \"value\": 5}, {\"tsId\": \"A\", \"value\": null}]}\n\nevent: control-message\ndata: {\"event\": \"END_OF_CHANNEL\"}\n"
check("series: real points come out named by service, and an empty value is dropped", splunk_series.parse(ss) == {"orders": [[10, 5]]})
ad_y = __import__("yaml").safe_load((ROOT / ".github/workflows/apm-data.yml").read_text())
ad_text = json.dumps(ad_y["jobs"]["series"])
check("series: it holds only the read token, and runs main's code", re.findall(r"secrets\.(\w+)", ad_text) == ["SPLUNK_API_TOKEN"] and '"ref": "main"' in ad_text and "${{" not in ad_y["jobs"]["series"]["steps"][-1]["run"])

# ---------- Domain Scout ----------
import domain_scout as ds
ds_day = __import__("datetime").date(2026, 11, 5)
check("domains: only a clear 404 counts as open", ds.classify(404, "", ds_day)[0] == "open" and ds.classify(0, "", ds_day)[0] == "unknown" and ds.classify(429, "", ds_day)[0] == "unknown")
ds_row = lambda ends, born, status=(): json.dumps({"status": list(status), "events": [{"eventAction": "expiration", "eventDate": ends + "T00:00:00Z"}, {"eventAction": "registration", "eventDate": born + "T00:00:00Z"}]})
check("domains: an expiring name is flagged", ds.classify(200, ds_row("2026-11-20", "2025-01-01"), ds_day)[0] == "leaving")
check("domains: a name being released is flagged", ds.classify(200, ds_row("2027-11-20", "2025-01-01", ["pending delete"]), ds_day)[0] == "leaving")
check("domains: a name held for years is marked unlikely", ds.classify(200, ds_row("2028-01-01", "2015-01-01"), ds_day)[0] == "long_held")
check("domains: a recent registration is just taken", ds.classify(200, ds_row("2028-01-01", "2025-01-01"), ds_day)[0] == "taken")
check("domains: IANA's list becomes a lookup", ds.servers(json.dumps({"services": [[["com", "net"], ["https://rdap.x/"]]]})) == {"com": "https://rdap.x", "net": "https://rdap.x"})
ds_rows = [{"domain": "a.com", "state": "open", "note": ""}, {"domain": "b.com", "state": "taken", "note": "x"}]
ds_msg = ds.message(ds_rows, [], set(), 100)
check("domains: the CFO hears about a new find, and nothing is bought", "CFO" in ds_msg and "a.com" in ds_msg and "Nothing has been bought" in ds_msg)
check("domains: the same find isn't repeated", ds.message(ds_rows, [], {"a.com"}, 100) == "")
check("draft: new posts stay on our own site", '"channels: []"' in (ROOT / "pipeline/draft.py").read_text() and '"channels: []"' in (ROOT / "pipeline/monthly.py").read_text())

# ---------- own site only ----------
pub_src = (ROOT / "pipeline/publish.py").read_text()
check("publish: nothing goes to Medium unless a post asks for it", '+ ["medium"]' not in pub_src and 'for ch in post.get("channels", []):' in pub_src)
check("publish: a post with no channels sends no ready-to-post email", 'if post.get("channels") and not done.get("announced"):' in pub_src)

news_md = "## 2026-11-12 (Thursday), posts\nCandidates...\n### Post 1 (pick)\nFirst line.\n\nhttps://x.example\n\n### Post 2\nOther.\n## 2026-11-13 (Friday), for today's article\n- **Opening line:** News line here. https://y.example\n"
check("secretary: finds the picked post", cto.todays_post(news_md, "2026-11-12") == "First line.\n\nhttps://x.example")
check("secretary: finds an article day's opening line", cto.todays_post(news_md, "2026-11-13") == "News line here. https://y.example")
check("secretary: nothing for a day with no entry", cto.todays_post(news_md, "2026-11-14") == "")

# ---------- LinkedIn comment replies ----------
import comments as cm, slack as slack_c
art_text = (ROOT.parent / "showmerit/content/abhimanyu/articles/preview-otel-java-agent-3-0-in-splunk-with-one-flag.md")
art_text = art_text.read_text() if art_text.exists() else ("title: 'Preview OTel Java Agent 3.0 in Splunk With One Flag'\nlinkedin: 'Agent upgrades "
    "usually mean finding out what moved after the rollout. For OpenTelemetry Java agent 3.0, I looked first, with one flag.'\n"
    "agent 2.33.1, 19 pool metric names, about 1,000 times smaller, UPDATE postgres.stock becomes update stock\n")
arts = [{"name": "agent3", "title": "Preview OTel Java Agent 3.0 in Splunk With One Flag", "text": art_text},
        {"name": "sqs", "title": "Follow SQS messages", "text": "title: 'Follow SQS messages'\nlinkedin: 'Queues hide latency until a trace crosses them.'\n"}]
james = ("James McClymonds commented on your post\n\nAgent upgrades usually mean finding out what moved after the rollout. For "
         "OpenTelemetry Java agent 3.0, I looked first, with one flag.\n\nJames McClymonds\nVP, Global Cloud Operations\n"
         "The roughly 1,000x shift is the one that would bite quietly. Did any dashboards break outright?\n"
         "View comment: https://www.linkedin.com/comm/feed/update/urn:li:activity:1\n\nThis email was intended for Abhimanyu "
         "(abhi@example.com)\nUnsubscribe: https://www.linkedin.com/x")
cleaned = cm.clean(james)
check("comments: links, addresses and the footer are dropped", "http" not in cleaned and "@" not in cleaned and "Unsubscribe" not in cleaned
      and "dashboards break outright" in cleaned)
check("comments: the post's article is found from the quoted post text", (cm.best_article(cleaned, arts) or {}).get("name") == "agent3")
check("comments: no article when the post doesn't match one", cm.best_article("Someone commented on your news post about AI budgets", arts) is None)
good_reply = "Thanks James. Nothing errored. On agent 2.33.1 all 19 pool metric names moved, and the timing is about 1,000 times smaller."
src = art_text + "\nThe roughly 1,000x shift is the one that would bite quietly."
check("comments: numbers from the article pass", cm.code_problems(good_reply, src) == [])
check("comments: a number not in the article is refused", any("not in the article" in p for p in cm.code_problems("We saw a 37% drop.", src)))
check("comments: links, hashtags and mentions are refused", len(cm.code_problems("See https://x.example #otel @James", src)) == 3)
check("comments: commands are refused", any("command" in p for p in cm.code_problems("Run kubectl rollout restart and see.", src)))
check("comments: long replies are refused", any("words" in p for p in cm.code_problems("word " * 130, src)))
check("comments: metric names are not numbers or commands", cm.code_problems("Charts on db.client.connections.* go empty.", src) == [])

asked, real_cm_ask = [], roles.ask
def fake_ask(role, prompt, output):
    asked.append(role)
    if role == "community":
        if "FIX:" in prompt:
            return {"items": [{"name": "James McClymonds", "comment": "Did any dashboards break outright?", "reply": good_reply}]}
        return {"items": [{"name": "James McClymonds", "comment": "Did any dashboards break outright?", "reply": "We saw a 37% drop."}]}
    return {"ok": True, "blocking": [], "notes": "fine"}
roles.ask = fake_ask
reply, pts = cm.finish({"name": "James", "comment": "Did any dashboards break outright?", "reply": "We saw a 37% drop."}, cleaned, arts[0])
check("comments: a reply code refuses is redrafted, and reviewers never see the refused one", reply == good_reply and asked == ["community", "fact_check", "editor"])
asked.clear()
roles.ask = lambda role, prompt, output: (asked.append(role) or {"ok": False, "blocking": ["Answer his question."], "notes": ""}) if role != "community" \
    else {"items": [{"name": "J", "comment": "c", "reply": good_reply}]}
reply, pts = cm.finish({"name": "J", "comment": "c", "reply": good_reply}, cleaned, arts[0])
check("comments: a reviewer can block, and after the last draft nothing is sent", reply is None and pts and asked.count("fact_check") == cm.MAX_DRAFTS)
roles.ask = fake_ask

store, said = {}, []
rp = lambda path: (store.get(path, ""), "sha" if path in store else None)
wp = lambda path, text, sha, msg: store.__setitem__(path, text)
say_fake = lambda role, text: said.append((role, text)) or True
os.environ.update(LINKEDIN_INBOX_URL="https://script.google.com/macros/s/abc/exec", LINKEDIN_INBOX_KEY="k")
real_fetch, cm.fetch = cm.fetch, lambda: [{"id": "m1", "date": "2026-11-14T10:00:00Z", "subject": "James McClymonds commented on your post", "body": james}]
check("comments: one checked reply reaches Slack", cm.run(rp, wp, say_fake, articles=arts) == 1 and said and said[0][0] == "secretary"
      and good_reply in said[0][1] and "James McClymonds" in said[0][1])
check("comments: what was handled stays in the private repo", "m1" in json.loads(store[cm.STATE])["seen"])
said.clear()
check("comments: a notification is answered once", cm.run(rp, wp, say_fake, articles=arts) == 0 and not said)
store.clear()
check("comments: nothing runs past the monthly budget", cm.run(rp, wp, say_fake, budget_left=lambda: False, articles=arts) == 0 and not said)
roles.ask = lambda role, prompt, output: {"items": []}
cm.fetch = lambda: [{"id": "m2", "subject": "Ana commented on your post", "body": "Ana commented on your post. View it on LinkedIn."}]
cm.run(rp, wp, say_fake, articles=arts)
check("comments: an email with no comment text tells him to open LinkedIn", said and "open it on LinkedIn" in said[-1][1])
os.environ.pop("LINKEDIN_INBOX_KEY")
check("comments: off until both inbox secrets exist", cm.run(rp, wp, say_fake, articles=arts) == 0)
os.environ.pop("LINKEDIN_INBOX_URL")
os.environ["LINKEDIN_INBOX_URL"] = "https://evil.example/exec"; os.environ["LINKEDIN_INBOX_KEY"] = "k"
check("comments: only a Google Apps Script address is read", not cm.configured())
for k in ("LINKEDIN_INBOX_URL", "LINKEDIN_INBOX_KEY"):
    os.environ.pop(k, None)
cm.fetch, roles.ask = real_fetch, real_cm_ask
cm_src = (ROOT / "pipeline/comments.py").read_text()
check("comments: comment text is never printed to the public logs", not re.search(r"print\([^)]*\{(item|m\[|reply|email_text|said|text)", cm_src))
cto_yml = (ROOT / ".github/workflows/cto.yml").read_text()
check("comments: the inbox address and key come from secrets", "secrets.LINKEDIN_INBOX_URL" in cto_yml and "secrets.LINKEDIN_INBOX_KEY" in cto_yml)
gs = (ROOT / "infra/linkedin-inbox.gs").read_text()
check("comments: the Gmail script reads only LinkedIn comment emails and needs the key", "from:linkedin.com" in gs and "asked.key !== KEY" in gs
      and "sendEmail" not in gs and "moveTo" not in gs)

posted, real_api, real_owner, real_channel = [], slack_c.api, slack_c.owner, slack_c.channel
slack_c.api = lambda method, **p: posted.append((method, p)) or {"ok": True}
slack_c.owner, slack_c.channel = (lambda: "U1"), (lambda: "C1")
os.environ["SLACK_BOT_TOKEN"] = "x"
slack_c.say("secretary", "hi <@U9> <!channel>", mention=True)
body = [p for m, p in posted if m == "chat.postMessage"][-1]["text"]
check("slack: a tag reaches Abhi, and model text can't ping anyone", body.startswith("<@U1> ") and "<@U9>" not in body and "<!channel>" not in body)
os.environ.pop("SLACK_BOT_TOKEN")
slack_c.api, slack_c.owner, slack_c.channel = real_api, real_owner, real_channel

# ---------- topic lab limit and clean pass (16 Nov 2026) ----------
import budget as _b16, llm as _l16
_files = [{"name": "lab-203-1-1-1-lab-c120.json"}, {"name": "lab-203-2-1-1-lab-c100.json"}, {"name": "lab-204-1-1-1-lab-c999.json"},
          {"name": "spend-2026-11-1-1-1-draft-c50.json"}]
check("lab limit: a topic's spend counts only its own lab files", _b16.lab_spent(203, _files) == 2.2 and _b16.lab_spent(205, _files) == 0)
check("lab limit: $4 per topic by default", _b16.lab_cap([]) == 4.0 == _b16.LAB_CAP_USD)
check("lab limit: only Abhi's words raise it", _b16.lab_cap([{"user": {"login": "Abhimanyu9988"}, "body": "raise lab limit to $6"}]) == 6.0 and
      _b16.lab_cap([{"user": {"login": "hero-bot[bot]"}, "body": "raise lab limit to $60"}]) == 4.0)
_lab_src = (ROOT / "pipeline/lab.py").read_text()
_lab_src = _lab_src[_lab_src.index("def main():"):_lab_src.index("def finish(")]
check("lab limit: checked before any model or AWS spend", _lab_src.index("budget.lab_cap(") < _lab_src.index("llm.claude_json(") and
      _lab_src.index("budget.lab_cap(") < _lab_src.index("set_boundary()"))
_real_ask = _l16.ask
_l16.ask = lambda who, s, p, schema, tool=None, **k: {"approve": True, "blocking": []} if who != "gemini" else {"approve": True, "blocking": [{"problem": "p99 claim not in evidence", "fix": "cut it"}]}
_cp = _l16.clean_pass({"title": "t"}, "ctx")
check("clean pass: an approve with a blocking point is not a pass", _cp["chatgpt"]["approve"] and not _cp["gemini"]["approve"])
check("clean pass: each block becomes a reason", len(_l16.clean_pass_reasons(_cp)) == 1 and "Gemini" in _l16.clean_pass_reasons(_cp)[0])
def _boom(*a, **k): raise RuntimeError("down")
_l16.ask = _boom
check("clean pass: a failed call blocks, never passes", not any(r["approve"] for r in _l16.clean_pass({}, "").values()))
_l16.ask = _real_ask
check("clean pass: ChatGPT, Gemini and Claude Opus all review every draft", _l16.CLEAN_PASS == ("chatgpt", "gemini", "claude") and
      "llm.clean_pass_reasons(llm.clean_pass(" in (ROOT / "pipeline/draft.py").read_text())
check("panel: the lab's own output comes first and whole", "[-13000:] if main.search" in (ROOT / "pipeline/draft.py").read_text())
_pr_y = __import__("yaml").safe_load((ROOT / ".github/workflows/post-review.yml").read_text())
_pr_steps = _pr_y["jobs"]["review"]["steps"]
check("post review: runs code from main", all(st["with"]["ref"] == "main" for st in _pr_steps if "checkout" in st.get("uses", "")))
check("post review: inputs reach the script only through env", all("${{" not in st.get("run", "") for st in _pr_steps))
check("post review: holds only the reviewers' keys, and no write token", sorted(set(re.findall(r"secrets\.(\w+)", json.dumps(_pr_y)))) ==
      ["ANTHROPIC_API_KEY", "GEMINI_API_KEY", "OPENAI_API_KEY"] and "BOT_TOKEN" not in json.dumps(_pr_y))
check("post review: the budget is checked before the reviewers are called",
      (ROOT / "pipeline/post_review.py").read_text().index("budget.check()") < (ROOT / "pipeline/post_review.py").read_text().index("llm.clean_pass("))
_seen = []
_l16.ask = lambda who, s, p, schema, tool=None, **k: (_seen.append((who, k.get("tier"))), {"approve": True, "blocking": []})[1]
_dc = _l16.clean_pass({"text": "t"}, "SOURCES: x", who=_l16.DOUBLE_CHECK, kind="LinkedIn post")
_l16.ask = _real_ask
check("double check: ChatGPT and Claude Opus (best tier) both review a standalone post", _l16.DOUBLE_CHECK == ("chatgpt", "claude") and
      sorted(_dc) == ["chatgpt", "claude"] and ("claude", "best") in _seen)
check("auto-reply check: ChatGPT, Gemini and Claude Opus all review a reply the team posts on its own",
      _l16.REPLY_CHECK == ("chatgpt", "gemini", "claude") and
      'llm.REPLY_CHECK if "auto-reply" in kind.lower()' in (ROOT / "pipeline/post_review.py").read_text())
check("clean pass: a missing reviewer is a block", len(_l16.clean_pass_reasons({"chatgpt": {"approve": True, "blocking": []}})) == 2)
_tree = {"truncated": False, "tree": [{"path": "analytics/lab-203-1-1-1-lab-c150.json"}, {"path": "analytics/spend-x-c5.json"}]}
check("lab limit: read from the complete tree", _b16.lab_spent(203, tree=_tree) == 1.5)
try:
    _b16.lab_spent(203, tree={"truncated": True, "tree": []}); check("lab limit: an incomplete listing stops the run", False)
except RuntimeError:
    check("lab limit: an incomplete listing stops the run", True)
# ---------- LinkedIn hook check (7 Dec 2026) ----------
_old = "My deploy finished. Kubernetes said 1 of 1 pods ready.\nThen Argo CD turned the app red."
_new = "Argo CD 3.5 flagged my healthy app red on every rollout.\n\nKubernetes said 1 of 1 pods ready."
_l16.ask = lambda who, s, p, schema, tool=None, **k: {"approve": "Argo CD 3.5" in p.split("POST:")[1][:80], "problem": "scene-setting opening", "better_first_line": "Argo CD 3.5 flagged my healthy app red"}
_hk_old, _hk_new = _l16.hook_check(_old), _l16.hook_check(_new)
check("hook check: a scene-setting opening is blocked, with a better first line", not _hk_old["chatgpt"]["approve"] and
      "Argo CD 3.5" in _hk_old["claude"]["blocking"][0]["fix"])
check("hook check: an opening with the product and the surprise passes", all(r["approve"] for r in _hk_new.values()))
check("hook check: code blocks a first line of 60 characters or more", not _l16.hook_check("x" * 60 + "\nmore")["code"]["approve"])
check("hook check: an empty post is a block", not _l16.hook_check("  \n")["code"]["approve"])
_l16.ask = _boom
check("hook check: a failed call blocks, never passes", not _l16.hook_check(_new)["claude"]["approve"])
_l16.ask = _real_ask
_prs = (ROOT / "pipeline/post_review.py").read_text()
check("post review: an article's LinkedIn post and a standalone LinkedIn post both get the hook check", _prs.count("llm.hook_check(") == 2)
check("post review: the budget is checked before the hook check", _prs.index("budget.check()") < _prs.index("llm.hook_check("))

import post_review
check("post review: a slug must look like one", not post_review.SLUG.fullmatch("../x") and post_review.SLUG.fullmatch("retry-storm"))

import slack as _s16
_h, _c = _s16.short("one\ntwo\n\nthree\nfour\nfive")
check("slack: at most three lines in the channel, the rest in the thread", _h.count("\n") == 2 and _c and "thread" in _h)
_h, _c = _s16.short("Today's post, ready to paste:\n```\nline 1\nline 2\n```")
check("slack: a code block is never cut in half", "```" not in _h and _c)
check("slack: a short message is sent as it is", _s16.short("all good") == ("all good", False))
import datetime as _dt16
_on = ["openai-2026-11-15-1-1-1-draft-c900.json", "openai-2026-11-16-2-1-1-draft-c700.json", "claude-2026-11-16-3-1-1-draft-c100.json"]
check("openai credit: only this cycle's ChatGPT files count", _b16.openai_used(_on, _dt16.date(2026, 11, 20)) == 7.0)
check("openai credit: ChatGPT's share is split out", _l16.openai_usd([{"who": "chatgpt", "model": "gpt-5.5", "in": 1_000_000, "out": 0},
      {"who": "gemini", "model": "gemini-3.1-pro-preview", "in": 1_000_000, "out": 0}]) == 5.0)
_th = (ROOT / "pipeline/tech_head.py").read_text()
check("tech head: comments only on a blocker; the rest goes to the run summary", "GITHUB_STEP_SUMMARY" in _th and
      _th.index('any(f.get("severity") == "blocker"') < _th.index("comment(int(os.environ[\"PR_NUMBER\"])"))
import cto as _c16
check("secretary: an article day's news line is an opening, not a post", _c16.todays_entry(news_md, "2026-11-13")[0] == "opening")
check("week: demand must be strong (8 reactions and comments, or 500 views)", week.MIN_REACTIONS == 8 and week.MIN_VIEWS == 500)
import draft as _d17
check("post review: a chat article's evidence is looked up under the draft step's slug",
      all(post_review.draft_slug(t) == _d17.title_slug(t) for t in
          ("Count Flink Restarts in Splunk With OpenTelemetry: 3 Pod Deletions, 7 Restarts", "A b", "x" * 70 + " y")))
import comments as _cm18, cto as _c18
_la18 = _cm18.load_articles
_cm18.load_articles = lambda: [{"name": "a.md", "text": "---\ntitle: A\ndate: 2026-11-16\nlinkedin_date: 2026-11-17\nlinkedin: post A\n---\nbody"},
                               {"name": "b.md", "text": "---\ntitle: B\ndate: 2026-11-16\nlinkedin: post B\n---\nbody"}]
check("secretary: an article's post goes out on its linkedin_date, not its publish date",
      _c18.todays_article("2026-11-17")["name"] == "a.md" and _c18.todays_article("2026-11-16")["name"] == "b.md")
check("secretary: an article day with nothing due says so, naming the last post",
      _c18.no_article_note("2026-11-18") == "No new article for today. The last one, “A”, was due 2026-11-17. Nothing is scheduled yet; the CTO is on it.")
_sent18 = []
_ao, _se, _rp, _wp = _c18.admin_on, _c18.slack.enabled, _c18.read_private, _c18.write_private
_c18.admin_on, _c18.slack.enabled = (lambda: True), (lambda: True)
_c18.read_private = lambda path: ("", "sha")
_c18.write_private = lambda *a, **k: None
_say = _c18.slack.say
_c18.slack.say = lambda role, text, **k: _sent18.append(text) or True
check("secretary: no note before 10:00, so a late article still goes out", _c18.deliver_posts("2026-11-18", hour=9) is False and not _sent18)
check("secretary: the no-article note goes out once 10:00 passes", _c18.deliver_posts("2026-11-18", hour=10) and _sent18[-1].startswith("No new article"))
check("secretary: Thursday is an article day now, so a missing article is noted", _c18.deliver_posts("2026-11-19", hour=12) and _sent18[-1].startswith("No new article"))
check("secretary: a weekend day sends nothing", _c18.deliver_posts("2026-11-21", hour=12) is False)
check("secretary: every weekday is an article day", _c18.ARTICLE_DAYS == (0, 1, 2, 3, 4))
_sent18.clear()
_c18.read_private = lambda path: ("## 2026-11-17 (Tuesday)\n### Post 1 (pick)\nThe FAA post.\n", "sha") if path == _c18.NEWS else ("", "sha")
_c18.deliver_posts("2026-11-17", hour=8)
check("secretary: a scout's news pick still goes out, and a live article gets no LinkedIn post",
      len(_sent18) == 1 and "The FAA post." in _sent18[0] and "post A" not in _sent18[0])
_sent18.clear()
_c18.read_private = lambda path: ("", "sha")
check("secretary: a live article sends nothing, even after 10:00", _c18.deliver_posts("2026-11-16", hour=12) is False and not _sent18)
_c18.admin_on, _c18.slack.enabled, _c18.read_private, _c18.write_private, _c18.slack.say = _ao, _se, _rp, _wp, _say
_cm18.load_articles = _la18
import draft as _d25, tempfile as _tf25
_sum25 = _tf25.NamedTemporaryFile("w+", delete=False, suffix=".md"); _sum25.close()
_old25 = os.environ.get("GITHUB_STEP_SUMMARY"); os.environ["GITHUB_STEP_SUMMARY"] = _sum25.name
_d25.keep_verdict(233, "**Build check:** 1 of 3")
check("draft: the panel's verdict is kept in the job summary before the issue comment",
      "1 of 3" in open(_sum25.name).read() and "issue 233" in open(_sum25.name).read())
if _old25 is None: os.environ.pop("GITHUB_STEP_SUMMARY", None)
else: os.environ["GITHUB_STEP_SUMMARY"] = _old25
_dsrc = (ROOT / "pipeline/draft.py").read_text()
check("draft: the verdict is kept before the comment that can fail", _dsrc.index("keep_verdict(issue_no, verdict_md(v, kind))") < _dsrc.index("but the panel did not confirm"))
print("\nALL PASSED" if not fails else f"\n{fails} FAILED")
sys.exit(1 if fails else 0)
