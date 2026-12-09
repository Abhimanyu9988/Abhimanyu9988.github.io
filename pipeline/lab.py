#!/usr/bin/env python3
"""Replicate one topic issue on the AWS lab account.

  1. Read the topic issue and re-fetch its sources (issue threads, Stack Overflow answers).
  2. Claude writes the lab (Terraform + reproduce.sh + fix.sh + cleanup.sh, optional fix.tf), ChatGPT
     reviews it, Gemini rules on disagreements (llm.refine).
  3. plan -> check_plan -> apply -> reproduce.sh -> [fix.tf: plan -> check -> apply] -> fix.sh.
     On failure Claude gets the error and revises, up to MAX_ATTEMPTS or the work deadline.
  4. ALWAYS cleanup.sh + terraform destroy, from the last config that planned cleanly (so a broken
     revision can't block destroy). That config and an `active` marker live in S3, so the next run (or the
     safety-net step) can destroy anything a crashed run left. A janitor then removes stragglers.

Isolation: Terraform and every AI-written script run in a throwaway container (lab.Dockerfile) that gets
only the AWS credentials and lab variables, as the runner's uid, with no access to the runner's processes,
files or GitHub tokens. The model keys stay in this orchestrator process.
Everything the draft job needs is written to out/.  `lab.py --destroy-only` is the safety-net step.
`lab.py --recheck lab.json` reruns a published lab once, with no model, for recheck-aws.yml.
"""
import base64, html, io, json, os, pathlib, re, shutil, signal, subprocess, sys, tarfile, time, urllib.error, urllib.request
from radar import HOME_REPO, LAB_LIMITS, call, gh, used_sources
import check_plan, llm

OUT, WORK, GOOD = pathlib.Path("out"), pathlib.Path("work/lab"), pathlib.Path("work/good")
TFCACHE = pathlib.Path("work/.tfcache")
IMAGE = os.environ.get("LAB_IMAGE", "hero-lab:local")
RUN_ID = os.environ.get("RUN_ID", "local")
DRY = os.environ.get("DRY_RUN", "").lower() == "true"
REGION = os.environ.get("AWS_REGION", "eu-central-1")
BUCKET = os.environ.get("TF_STATE_BUCKET", "")
START = time.time()
WORK_END = START + 60 * 60      # no new attempt or step starts after this
HARD_END = START + 106 * 60     # nothing runs past this (the workflow step is killed at 112 minutes)
MAX_PINNED_CPU_M = 100                                        # a pod pinned with nodeName can't wait for room
MAX_SCRIPT_S, MAX_PREFLIGHT = 14 * 60, 2       # the longest a script may wait, and rewrites allowed before touching AWS
MAX_ATTEMPTS, MAX_SWEEP = 4, 2      # the work deadline still stops attempts in time for cleanup
HIDE = ("ANTHROPIC_API_KEY", "OPENAI_API_KEY", "GEMINI_API_KEY", "GH_READ_TOKEN", "BOT_TOKEN", "GITHUB_TOKEN",
        "ACTIONS_RUNTIME_TOKEN", "ACTIONS_ID_TOKEN_REQUEST_TOKEN", "ACTIONS_ID_TOKEN_REQUEST_URL")
SPLUNK_VARS = ("SPLUNK_REALM", "SPLUNK_ACCESS_TOKEN", "SPLUNK_API_TOKEN")    # passed into the sandbox by name
GALILEO_VARS = ("GALILEO_API_KEY",)              # passed into the sandbox by name, when saved
# A dedicated xAI key with a hard spend cap set in the xAI console, for labs that test Grok Build and the Grok API.
# It is the one model key lab code may see (AGENTS.md rule 6), so it must never be the team's own model key.
XAI_VARS = ("XAI_API_KEY",)                      # passed into the sandbox by name, when saved
# The same for Claude: a dedicated Anthropic key in its own Console workspace with a hard monthly spend limit, for labs
# that test Claude models. It has its own name, so the team's ANTHROPIC_API_KEY (hidden above) can never reach a lab.
CLAUDE_LAB_VARS = ("CLAUDE_LAB_API_KEY",)        # passed into the sandbox by name, when saved
SECRET_VARS = HIDE + ("AWS_ACCESS_KEY_ID", "AWS_SECRET_ACCESS_KEY", "AWS_SESSION_TOKEN",
                      "SPLUNK_ACCESS_TOKEN", "SPLUNK_API_TOKEN") + GALILEO_VARS + XAI_VARS + CLAUDE_LAB_VARS
AWS_VARS = ("AWS_ACCESS_KEY_ID", "AWS_SECRET_ACCESS_KEY", "AWS_SESSION_TOKEN")
MAINTAINERS = {"OWNER", "MEMBER", "COLLABORATOR"}
EVIDENCE = []

LAB_RULES = f"""{LAB_LIMITS}

Files you write (flat directory; Kubernetes manifests may go in k8s/):
- main.tf (plus any other *.tf). The runner adds _runner.tf, which declares the S3 backend, the default
  `provider "aws"` (region = var.region, default tags) and the variables `region`, `lab_name` and
  `permissions_boundary`. Do NOT declare a backend, an unaliased aws provider, or those variables. Prefix every
  resource name with var.lab_name. IAM roles must be named "hero-lab-${{var.lab_name}}-<purpose>" (max 64
  characters) and set permissions_boundary = var.permissions_boundary (readers' copies set it to null).
  IAM instance profiles need the same "hero-lab-" prefix, or AWS refuses them.
  Pin provider versions in required_providers. Expose what the scripts need as outputs.
  For EKS set access_config {{ authentication_mode = "API", bootstrap_cluster_creator_admin_permissions = true }}
  so kubectl in the scripts works, and give self-managed nodes an aws_eks_access_entry of type EC2_LINUX.
- fix.tf (optional): only if the fix is a Terraform change. The runner holds it back, and applies it (with the
  same plan checks) after reproduce.sh has shown the problem.
- reproduce.sh: bash, run from the lab directory right after apply. Read Terraform outputs with
  `terraform output -raw NAME`. Scripts must never run terraform apply/destroy/import/state or init.
  Every script that uses kubectl starts with `aws eks update-kubeconfig --name "$(terraform output -raw cluster_name)"`.
  Wait with explicit timeouts (kubectl wait --timeout=...); never wait forever. Print the evidence that shows the
  problem: the exact error, event, log line or status. End by printing exactly one line:
  `HERO_RESULT: reproduced` or `HERO_RESULT: not_reproduced`. Exit non-zero only if the script itself broke.
- fix.sh: apply the fix with kubectl, helm or the aws CLI (Terraform changes go in fix.tf, already applied when
  fix.sh runs), verify it, and end with `HERO_RESULT: fixed` or `HERO_RESULT: not_fixed`.
- cleanup.sh: runs before terraform destroy, even after failures and even if the cluster never came up. Delete
  everything the scripts or Kubernetes created that makes AWS resources Terraform does not know about (Services of
  type LoadBalancer, Ingresses, PVCs, ECS tasks you started), wait until they are gone, and never fail hard.
- README.md: what the lab shows and how a reader runs it in their own account.
Allowed file types are .tf, .sh, .yaml, .yml, .json, .tpl and .md. A helper program, such as a Python script, goes inside a script as a
heredoc, or in Terraform as a local value. It can't be its own file.
Each script runs in a fresh container, so /tmp is gone when it ends. Anything fix.sh needs from reproduce.sh must be saved in the lab
directory, which is the current directory.
Every HERO_MEASURE value must be a number. Print a word, such as an HPA target type, in the raw output and record a count or 1 or 0 as its measure.
Plan the clock before you write. reproduce.sh and fix.sh must each finish within 14 minutes, waits included. If the topic
needs more, shorten each wait or use fewer steps, and say so in README.md. Never leave a value out to fit the time.
Every loop has a fixed maximum, and every curl sets --max-time. Every download retries, because one 504 would otherwise fail a paid run.
A pod with nodeName skips the scheduler, so the node refuses it when CPU requests don't fit. Keep such a pod's CPU request at 100m or less.
Splunk's series API lags by minutes and adds new series in batches, so a count taken right after a step can read zero. Wait once
after the last step, then count everything from creation times. Never decide HERO_RESULT from a count that lag can change.
AWS_REGION and LAB_NAME are set in the environment. Never print
credentials. Use the cheapest design that genuinely reproduces the problem: a single EC2 instance with k3s, or ECS,
beats EKS when the problem is not EKS-specific. EKS control plane creation takes about 10 minutes."""

BUILD_RULES = """THIS IS A BUILD TOPIC: the lab builds something useful and proves it works; it is not a bug hunt.
- reproduce.sh is the BEFORE: deploy the starting point (for example the sample app with no telemetry, a worker
  that doesn't scale, a secret hard-coded in a task definition) and print evidence of the gap the build closes.
  End with `HERO_RESULT: reproduced` once the before-state is shown.
- fix.sh is the BUILD: install and configure the thing, then PROVE it works end to end with real output a reader
  would want to see (traces or metrics arriving with real names, pods or tasks scaling from N to M with timings, a
  rollout finishing, a request succeeding). "Installed successfully" is not proof. End with `HERO_RESULT: fixed`
  only when the proof is printed.
- Keep it copy-paste friendly: pinned chart and image versions, a small sample app, readable script steps.
- When the topic monitors with Splunk Observability Cloud (see LAB LIMITS): install the Splunk Distribution of the
  OpenTelemetry Collector with its Helm chart, passing the realm and the ingest token from the environment
  (--set splunkObservability.realm="$SPLUNK_REALM" --set splunkObservability.accessToken="$SPLUNK_ACCESS_TOKEN"
  --set clusterName="$LAB_NAME"), never writing a token to a file or printing it. The proof must include the Splunk
  API showing the lab's data (metric time series for k8s.cluster.name=$LAB_NAME, and for apps the service's
  metrics or traces), retried for up to 8 minutes while data arrives, printed as a short readable summary (names
  and counts, a few values). cleanup.sh uninstalls the Helm releases. A reader runs the same scripts with their own
  realm and tokens exported, so the README says which ones to set."""

# Newest release of the charts labs use most, looked up live: models remember older versions, and a lab that
# installs KEDA 2.16 can't use a scaler added in 2.18 ("no scaler found for type ...").
CHART_SOURCES = [   # (how a reader installs it, GitHub repo with its releases, tag prefix)
    ("KEDA (helm chart kedacore/keda; the chart version equals the KEDA version)", "kedacore/keda", "v"),
    ("Splunk OTel Collector (helm chart splunk-otel-collector-chart/splunk-otel-collector)",
     "signalfx/splunk-otel-collector-chart", "splunk-otel-collector-"),
    ("Argo CD (helm chart argo/argo-cd)", "argoproj/argo-helm", "argo-cd-"),
    ("OpenTelemetry Operator (helm chart open-telemetry/opentelemetry-operator)",
     "open-telemetry/opentelemetry-helm-charts", "opentelemetry-operator-"),
    ("OpenTelemetry Collector (helm chart open-telemetry/opentelemetry-collector)",
     "open-telemetry/opentelemetry-helm-charts", "opentelemetry-collector-")]

def current_versions():
    """'- name: 1.2.3' lines for the newest stable release of each chart; anything that can't be looked up is left out."""
    tok = os.environ.get("GH_READ_TOKEN") or os.environ.get("GITHUB_TOKEN")
    hdr = {"Authorization": f"Bearer {tok}"} if tok else {}
    out, seen = [], {}
    for name, repo, prefix in CHART_SOURCES:
        try:
            if repo not in seen:
                seen[repo] = call("GET", f"https://api.github.com/repos/{repo}/releases?per_page=100", headers=hdr) or []
            tag = next((r["tag_name"] for r in seen[repo] if not r.get("prerelease") and not r.get("draft")
                        and str(r.get("tag_name", "")).startswith(prefix)
                        and re.fullmatch(r"\d+\.\d+\.\d+", r["tag_name"][len(prefix):])), None)
            if tag:
                out.append(f"- {name}: {tag[len(prefix):]}")
        except Exception as e:
            print(f"::warning title=versions::{repo}: {str(e)[:150]}")
    return out

def last_failure(issue_no):
    """The failure our bot reported for the previous run of this topic (empty if none), so a re-run starts from it."""
    try:
        cs = gh("GET", f"/repos/{HOME_REPO}/issues/{issue_no}/comments?per_page=100") or []
    except Exception:
        return ""
    for c in reversed(cs if isinstance(cs, list) else []):
        if not isinstance(c, dict):
            continue
        body = c.get("body") or ""
        if not re.match(r"[^\n]*attempt\(s\), \S+ min, workflow run \d+\.", body):
            continue                               # only the lab failure report: other comments carry model text
        if (c.get("user") or {}).get("login", "").startswith("hero-bot") and "**Last failure:**" in body:
            m = re.search(r"\*\*Last failure:\*\*(.*?)```\n(.*?)```", body, re.S)
            fix = re.search(r"\*\*Lab:\*\*(.*?)\n\n", body, re.S)
            if m:
                return (f"step: {m[1].strip()}\n{m[2].strip()[-1500:]}"
                        + (f"\nLab at that point: {fix[1].strip()[:800]}" if fix else ""))
    return ""

VERSIONS_RULE = """CURRENT VERSIONS (looked up live today): pin these versions (or newer), never an older one from memory.
A feature the SOURCES mark as "Availability: vX+" (or "added in vX") needs at least vX; check it before you pin.
When a doc's example and its parameter reference disagree, follow the reference (required parameters by name).
fix.sh prints the installed version of each chart it installs (for example with helm list) so the post can say it."""

LAB_RUBRIC = """Blocking problems: the lab would fail to apply (breaks a LAB LIMIT or a file rule, IAM naming or
boundary missing, invalid Terraform or provider usage), would not actually reproduce the problem described in the
topic and sources, a script could hang or never print its HERO_RESULT line, its steps can't finish within the time limit,
its result depends on a count that API lag can change, or cleanup.sh would leave AWS
resources that block terraform destroy or keep costing money. Minor: clarity, cost trims, README wording."""

LAB_SCHEMA = {"type": "object", "required": ["summary", "expected", "files"], "properties": {
    "summary": {"type": "string", "description": "2-3 sentences: what the lab builds and what it demonstrates"},
    "expected": {"type": "string", "description": "what reproduce.sh prints when the problem reproduces"},
    "files": {"type": "array", "items": {"type": "object", "required": ["path", "content"], "properties": {
        "path": {"type": "string"}, "content": {"type": "string"}}}},
    "delete": {"type": "array", "items": {"type": "string"}, "description": "repairs only: paths of files to remove from the lab"}}}

FILE_RX = re.compile(r"(?:k8s/)?[a-z0-9][a-z0-9_.-]{0,60}\.(?:tf|sh|ya?ml|json|tpl|md)", re.I)
REQUIRED = ("main.tf", "reproduce.sh", "fix.sh", "cleanup.sh", "README.md")
SKIP_COPY = {".terraform", ".home", "tfplan", ".terraform.tfstate.lock.info"}
SECRET_RX = [r"sk-ant-[\w-]{20,}", r"\bsk-(?:proj-)?[\w-]{20,}", r"\bAIza[\w-]{30,}", r"\bgh[pousr]_[A-Za-z0-9]{30,}",
             r"\bgithub_pat_\w{30,}", r"\beyJ[\w-]{10,}\.[\w-]{10,}\.[\w-]{10,}",
             r"-----BEGIN [A-Z ]*PRIVATE KEY-----[\s\S]*?-----END [A-Z ]*PRIVATE KEY-----"]

# ---------- helpers ----------
def redact(s):
    s = str(s or "")
    for k in SECRET_VARS:
        v = os.environ.get(k, "")
        if len(v) >= 8:
            s = s.replace(v, f"<{k.lower()}>")
    for rx in SECRET_RX:
        s = re.sub(rx, "<secret>", s)
    s = re.sub(r"\b(?!0{12}\b)\d{12}\b", "<account-id>", s)      # all zeros is a local stand-in, and changing it breaks the lab
    s = re.sub(r"\b(?:AKIA|ASIA)[A-Z0-9]{16}\b", "<access-key>", s)
    return re.sub(r"(?i)\b(aws_secret_access_key|aws_session_token|secretaccesskey|sessiontoken|password)"
                  r"(\"?\s*[:=]\s*\"?)(?!standin\b)[^\s\",]+", r"\1\2<redacted>", s)

def tail(s, n=12000):
    return s if len(s) <= n else "[... earlier output cut ...]\n" + s[-n:]

def remaining(end=None):
    return (end or HARD_END) - time.time()

def run(step, cmd, timeout, cwd=None, env=None, record=True, sandbox=False):
    """Run a command (in the lab sandbox if sandbox=True). A timeout kills it and everything it started.
    Never runs past HARD_END. Returns (exit code, output)."""
    cwd = pathlib.Path(cwd or WORK)
    timeout = int(max(30, min(timeout, remaining())))
    host_env = {k: v for k, v in os.environ.items() if k not in HIDE}
    name = None
    if sandbox:
        (cwd / ".home").mkdir(parents=True, exist_ok=True)
        TFCACHE.mkdir(parents=True, exist_ok=True)
        name = f"hero-lab-{os.getpid()}-{len(EVIDENCE)}-{int(time.time() * 1000) % 10**8}"
        full = ["docker", "run", "--rm", "--name", name, "--user", f"{os.getuid()}:{os.getgid()}",
                "-v", f"{cwd.resolve()}:/lab", "-v", f"{TFCACHE.resolve()}:/tfcache", "-w", "/lab",
                "-e", "HOME=/lab/.home", "-e", "TF_IN_AUTOMATION=1", "-e", "TF_PLUGIN_CACHE_DIR=/tfcache",
                "-e", f"AWS_REGION={REGION}", "-e", f"AWS_DEFAULT_REGION={REGION}"]
        full += [x for k in AWS_VARS + SPLUNK_VARS + GALILEO_VARS + XAI_VARS + CLAUDE_LAB_VARS if os.environ.get(k) for x in ("-e", k)]   # inherited, not on argv
        full += [x for k, v in (env or {}).items() for x in ("-e", f"{k}={v}")]
        full += [IMAGE, *cmd]
    else:
        full = cmd
        host_env.update({"AWS_REGION": REGION, "AWS_DEFAULT_REGION": REGION, **(env or {})})
    t0 = time.time()
    p = subprocess.Popen(full, cwd=cwd, env=host_env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                         start_new_session=True)
    try:
        out, _ = p.communicate(timeout=timeout)
        code = p.returncode
    except subprocess.TimeoutExpired:
        if name:
            subprocess.run(["docker", "kill", name], capture_output=True, timeout=60)
        os.killpg(p.pid, signal.SIGKILL)
        out, _ = p.communicate()
        code, out = 124, (out or "") + f"\n[timed out after {timeout}s]"
    if not record:
        return code, out
    out = redact(out)
    EVIDENCE.append({"step": step, "cmd": redact(" ".join(cmd)), "code": code, "seconds": int(time.time() - t0),
                     "output": tail(out)})
    print(f"::group::[{step}] exit {code} after {int(time.time() - t0)}s\n{tail(out, 6000)}\n::endgroup::", flush=True)
    return code, out

def hero_result(out):
    got = re.findall(r"^HERO_RESULT:\s*([a-z_]+)\s*$", out or "", re.M)
    return got[-1] if got else None

def slugify(s):
    return re.sub(r"-+", "-", re.sub(r"[^a-z0-9]+", "-", s.lower())).strip("-")[:40].strip("-") or "lab"

def runner_tf():
    return """# Added by the runner. Readers: see providers.tf in the published lab instead.
terraform {
  backend "s3" {}
}
variable "region" { type = string }
variable "lab_name" { type = string }
variable "permissions_boundary" { type = string }
provider "aws" {
  region = var.region
  default_tags { tags = { "hero-lab" = var.lab_name } }
}
"""

def _strip_comments(hcl):
    hcl = re.sub(r"/\*.*?\*/", "", hcl, flags=re.S)
    return re.sub(r'(?m)^((?:[^"#\n]|"(?:[^"\\\n]|\\.)*")*?)\s*(?:#|//).*$', r"\1", hcl)

def _blocks(hcl, header):
    """Bodies of every `header { ... }` block, matched by brace counting."""
    out = []
    for m in re.finditer(header + r"\s*\{", hcl):
        depth, i = 1, m.end()
        while i < len(hcl) and depth:
            depth += {"{": 1, "}": -1}.get(hcl[i], 0); i += 1
        out.append(hcl[m.end():i - 1])
    return out

def validate(lab):
    errs, seen, size = [], set(), 0
    for f in lab.get("files") or []:
        path, body = str(f.get("path", "")), str(f.get("content", ""))
        size += len(body)
        if not FILE_RX.fullmatch(path) or path.startswith("_runner") or path.endswith("override.tf") \
                or path == "providers.tf":
            errs.append(f"file name not allowed: {path!r}")
        if path in seen:
            errs.append(f"duplicate file {path}")
        seen.add(path)
        if path.endswith(".tf"):
            code = _strip_comments(body)
            if re.search(r'\bbackend\s+"', code):
                errs.append(f"{path}: declares a backend (the runner does that)")
            if any(not re.search(r"(?m)^\s*alias\s*=", b) for b in _blocks(code, r'\bprovider\s+"aws"')):
                errs.append(f"{path}: declares the default aws provider (the runner does that; aliases are fine)")
            if re.search(r'variable\s+"(region|lab_name|permissions_boundary)"', code):
                errs.append(f"{path}: declares variable region/lab_name/permissions_boundary (the runner does that)")
            if re.search(r'data\s+"external"|provisioner\s+"(local-exec|remote-exec)"', code):
                errs.append(f"{path}: external data sources and exec provisioners are not allowed; use the scripts")
        if path.endswith(".sh") and re.search(r"\bterraform\s+(apply|destroy|import|state|taint|untaint|init|"
                                              r"workspace|force-unlock|console|plan)\b", body):
            errs.append(f"{path}: scripts may only run `terraform output`")
    errs += [f"missing required file {r}" for r in REQUIRED if r not in seen]
    if size > 200_000:
        errs.append("lab is over 200 KB")
    return errs

def preflight(lab, body=""):
    """Problems that would fail a lab for certain, found before AWS is touched. Each came from a real failed run.
    Passing this doesn't promise success, because some failures only show up on real infrastructure."""
    import editor
    errs = validate(lab)
    brief = editor.parse_brief(body)
    errs += [f"the contract can't be measured inside a lab run: {m}" for m in editor.slow_measures(brief or {})]
    for f in lab.get("files") or []:
        path, text = str(f.get("path", "")), str(f.get("content", ""))
        if path.endswith(".tf"):
            for block in _blocks(_strip_comments(text), r'resource\s+"aws_iam_instance_profile"\s+"[^"]+"'):
                if not re.search(r'(?m)^\s*name(_prefix)?\s*=\s*"hero-lab-', block):
                    errs.append(f'{path}: instance profile names must start with "hero-lab-", or AWS refuses them')
        if path.endswith(".sh"):
            if re.search(r"(?m)^\s*while\s+(true|:)\b", text):
                errs.append(f"{path}: `while true` can run forever. Use a loop with a fixed maximum")
            if re.search(r"(?m)^[^#\n]*\bcurl\b", text) and not re.search(r"--max-time|(?<=\s)-m\s*\d", text):
                errs.append(f"{path}: curl needs --max-time, or one stalled call uses up the whole run")
            waited = sum(int(n) for n in re.findall(r"(?m)^[^#\n]*\bsleep\s+(\d+)\b", text))
            if path in ("reproduce.sh", "fix.sh") and waited > MAX_SCRIPT_S:
                errs.append(f"{path}: its sleeps add up to {waited}s, over the {MAX_SCRIPT_S}s limit")
        if path.endswith((".yaml", ".yml")) and re.search(r"(?m)^\s*nodeName:", text):
            big = [int(c) for c in re.findall(r"\bcpu:\s*[\"']?(\d+)m\b", text) if int(c) > MAX_PINNED_CPU_M]
            if big:
                errs.append(f"{path}: nodeName skips the scheduler, so a CPU request of {big[0]}m can make the node refuse the pod forever. Use {MAX_PINNED_CPU_M}m or less")
    texts = {str(f.get("path")): str(f.get("content", "")) for f in lab.get("files") or []}
    shared = set(re.findall(r"/tmp/[\w./-]+", texts.get("reproduce.sh", ""))) & set(re.findall(r"/tmp/[\w./-]+", texts.get("fix.sh", "")))
    errs += [f"fix.sh reads {p} from reproduce.sh, but /tmp is gone when a script ends. Save it in the lab directory" for p in sorted(shared)]
    return errs

def chat_lab(issue_no):
    """The lab a Claude chat wrote, from its branch. No model is called, and anything wrong goes back to the chat."""
    got = gh("GET", f"/repos/{HOME_REPO}/contents/chat-work/{int(issue_no)}/lab.json?ref=chat/{int(issue_no)}")
    return as_lab(json.loads(base64.b64decode(got["content"])))

def merge_lab(old, new):
    """A repair returns only the files it changed. Rewriting a whole lab was the biggest cost of a failed attempt."""
    changed = {str(f.get("path")): f for f in new.get("files") or []}
    gone = {str(p) for p in new.get("delete") or []} - set(changed)    # a repair can move a file's content elsewhere
    kept = [f for f in old.get("files") or [] if str(f.get("path")) not in changed and str(f.get("path")) not in gone]
    return {**{k: v for k, v in {**old, **new}.items() if k != "delete"}, "files": kept + list(changed.values())}

def ready_check(needs_splunk):
    """Free API calls before any model call. If the lab can't start, stopping here costs nothing.
    Returns what's wrong, or "". Only a clear refusal stops a lab, so a slow network doesn't cost a run."""
    if not os.environ.get("AWS_ACCESS_KEY_ID") and not os.environ.get("AWS_ROLE_ARN") and not DRY:
        return "the lab has no AWS credentials"
    if needs_splunk and os.environ.get("SPLUNK_API_TOKEN"):
        url = f"https://api.{os.environ.get('SPLUNK_REALM')}.signalfx.com/v2/metric?limit=1"
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers={"X-SF-Token": os.environ["SPLUNK_API_TOKEN"]}), timeout=20):
                pass
        except urllib.error.HTTPError as e:
            if e.code in (401, 403):
                return f"Splunk refused the API token (HTTP {e.code})"
        except OSError as e:
            print(f"::warning title=lab::Splunk check skipped: {' '.join(str(e).split())[:200]}")
    return ""

def _clear(where, keep=(".terraform", ".home")):
    if where.exists():
        for p in where.iterdir():
            if p.name not in keep:
                shutil.rmtree(p) if p.is_dir() else p.unlink()
    where.mkdir(parents=True, exist_ok=True)

def write_lab(lab, where, with_fix=False):
    _clear(where)
    for f in lab["files"]:
        if f["path"] == "fix.tf" and not with_fix:
            continue
        dst = where / f["path"]
        dst.parent.mkdir(parents=True, exist_ok=True)
        dst.write_text(f["content"])
        if dst.suffix == ".sh":
            dst.chmod(0o755)
    (where / "_runner.tf").write_text(runner_tf())

def add_fix(lab, where):
    fix = next((f for f in lab["files"] if f["path"] == "fix.tf"), None)
    if fix:
        (where / "fix.tf").write_text(fix["content"])
    return bool(fix)

def s3(*args):
    return run("s3", ["aws", "s3", *args], 300, cwd=".", record=False)

def snapshot_good(lab_id):
    """Keep the config that just planned cleanly as the one to destroy from, locally and in S3."""
    _clear(GOOD)
    for p in WORK.iterdir():
        if p.name not in SKIP_COPY:
            shutil.copytree(p, GOOD / p.name) if p.is_dir() else shutil.copy2(p, GOOD / p.name)
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as t:
        for p in GOOD.rglob("*"):
            if p.is_file() and not set(p.relative_to(GOOD).parts) & SKIP_COPY:
                t.add(p, arcname=str(p.relative_to(GOOD)))
    tmp = pathlib.Path("work") / f"{lab_id}.tgz"
    tmp.write_bytes(buf.getvalue())
    (pathlib.Path("work") / "active").write_text(RUN_ID)
    c1, o1 = s3("cp", str(tmp), f"s3://{BUCKET}/labs/{lab_id}/code.tgz")
    c2, o2 = s3("cp", "work/active", f"s3://{BUCKET}/labs/{lab_id}/active")
    if c1 or c2:
        raise RuntimeError(f"could not save lab code to S3: {redact(o1 + o2)[-500:]}")

def tf_env(lab_id):
    return {"LAB_NAME": lab_id, "TF_VAR_region": REGION, "TF_VAR_lab_name": lab_id,
            "TF_VAR_permissions_boundary": os.environ.get("BOUNDARY_ARN", "")}

def tf_init(lab_id, where):
    return run("init", ["terraform", "init", "-input=false", "-no-color", "-reconfigure",
                        f"-backend-config=bucket={BUCKET}", f"-backend-config=key=labs/{lab_id}/terraform.tfstate",
                        f"-backend-config=region={REGION}", "-backend-config=use_lockfile=true"],
               600, cwd=where, env=tf_env(lab_id), sandbox=True)

def plan_and_check(lab_id):
    """init + plan + check_plan in WORK. Returns (failed_step or None, output)."""
    env = tf_env(lab_id)
    code, out = tf_init(lab_id, WORK)
    if code:
        return "init", out
    code, out = run("plan", ["terraform", "plan", "-input=false", "-no-color", "-out=tfplan"], 900, env=env, sandbox=True)
    if code:
        return "plan", out
    code, raw = run("show", ["terraform", "show", "-json", "tfplan"], 300, env=env, record=False, sandbox=True)
    try:
        errs = check_plan.problems(json.loads(raw)) if code == 0 else [f"terraform show failed: {redact(raw)[-300:]}"]
    except ValueError:
        errs = ["terraform show did not return JSON"]
    if errs:
        out = "\n".join(errs)
        EVIDENCE.append({"step": "plan-check", "cmd": "check_plan.py", "code": 1, "seconds": 0, "output": out})
        return "plan-check", out
    snapshot_good(lab_id)
    return None, ""

def apply(lab_id):
    return run("apply", ["terraform", "apply", "-input=false", "-no-color", "-auto-approve", "tfplan"],
               40 * 60, env=tf_env(lab_id), sandbox=True)

def free_network():
    """A network interface or security group left in a VPC stops terraform destroy. An available interface is attached to nothing, a group
    still in use refuses to go, and this account runs one lab at a time, so neither call can touch a working lab."""
    found = _aws_json("ec2", "describe-network-interfaces", "--filters", "Name=status,Values=available") or {}
    ids = [n["NetworkInterfaceId"] for n in found.get("NetworkInterfaces", [])]
    freed = [i for i in ids if _aws("ec2", "delete-network-interface", "--network-interface-id", i)]
    groups = (_aws_json("ec2", "describe-security-groups") or {}).get("SecurityGroups", [])
    extra = [g["GroupId"] for g in groups if g.get("GroupName") != "default"]
    freed += [g for g in extra if _aws("ec2", "delete-security-group", "--group-id", g)]
    if freed:
        print(f"deleted {len(freed)} leftover network item(s)")
    return freed

def destroy(lab_id, cleanup_dir, tf_dir, tries=2):
    """cleanup.sh from cleanup_dir (the newest scripts), then terraform destroy from tf_dir (the last good config)."""
    env = tf_env(lab_id)
    if (cleanup_dir / "cleanup.sh").exists():
        run("cleanup", ["bash", "cleanup.sh"], 10 * 60, cwd=cleanup_dir, env=env, sandbox=True)
    if tf_init(lab_id, tf_dir)[0]:
        return False
    for _ in range(tries):
        free_network()
        code, _ = run("destroy", ["terraform", "destroy", "-input=false", "-no-color", "-auto-approve"],
                      35 * 60, cwd=tf_dir, env=env, sandbox=True)
        if code == 0:
            s3("rm", f"s3://{BUCKET}/labs/{lab_id}/active")
            return True
        if remaining() < 120:
            break
    return False

def fetch_code(lab_id, where):
    _clear(where, keep=())
    if s3("cp", f"s3://{BUCKET}/labs/{lab_id}/code.tgz", str(where / "code.tgz"))[0]:
        return False
    with tarfile.open(where / "code.tgz") as t:
        t.extractall(where, filter="data")
    (where / "code.tgz").unlink()
    return True

def sweep():
    """Destroy labs that an earlier run left behind (they still have an `active` marker in S3)."""
    code, out = run("sweep-list", ["aws", "s3api", "list-objects-v2", "--bucket", BUCKET, "--prefix", "labs/",
                                   "--query", "Contents[?ends_with(Key, '/active')].Key", "--output", "json"],
                    120, cwd=".", record=False)
    try:
        keys = (json.loads(out) or []) if code == 0 else []
    except ValueError:
        keys = []
    swept = []
    for k in keys[:MAX_SWEEP]:
        lab_id = k.split("/")[1]
        where = pathlib.Path("work/sweep") / lab_id
        ok = fetch_code(lab_id, where) and destroy(lab_id, where, where, tries=1)     # a stuck old lab must not use up the new lab's time
        swept.append({"lab": lab_id, "destroyed": bool(ok)})
        print(f"sweep: {lab_id} destroyed={ok}")
    if len(keys) > MAX_SWEEP:
        swept.append({"lab": f"{len(keys) - MAX_SWEEP} more", "destroyed": False})
    return swept

def _aws_json(*args):
    code, out = run("janitor", ["aws", *args, "--output", "json"], 120, cwd=".", record=False)
    try:
        return json.loads(out) if code == 0 and out.strip() else None
    except ValueError:
        return None

def _aws(*args):
    return run("janitor", ["aws", *args], 180, cwd=".")[0] == 0

def janitor():
    """The lab account runs one lab at a time, so between labs nothing billable should exist. Remove it."""
    done = []
    r = _aws_json("ec2", "describe-instances", "--filters",
                  "Name=instance-state-name,Values=pending,running,stopping,stopped")
    ids = [i["InstanceId"] for x in (r or {}).get("Reservations", []) for i in x.get("Instances", [])]
    if ids and _aws("ec2", "terminate-instances", "--instance-ids", *ids):
        done.append(f"terminated {len(ids)} EC2 instance(s)")
    for lb in (_aws_json("elbv2", "describe-load-balancers") or {}).get("LoadBalancers", []):
        if _aws("elbv2", "delete-load-balancer", "--load-balancer-arn", lb["LoadBalancerArn"]):
            done.append(f"deleted load balancer {lb.get('LoadBalancerName')}")
    for lb in (_aws_json("elb", "describe-load-balancers") or {}).get("LoadBalancerDescriptions", []):
        if _aws("elb", "delete-load-balancer", "--load-balancer-name", lb["LoadBalancerName"]):
            done.append(f"deleted classic load balancer {lb['LoadBalancerName']}")
    for v in (_aws_json("ec2", "describe-volumes", "--filters", "Name=status,Values=available") or {}).get("Volumes", []):
        if _aws("ec2", "delete-volume", "--volume-id", v["VolumeId"]):
            done.append(f"deleted volume {v['VolumeId']}")
    for a in (_aws_json("ec2", "describe-addresses") or {}).get("Addresses", []):
        if not a.get("AssociationId") and _aws("ec2", "release-address", "--allocation-id", a["AllocationId"]):
            done.append(f"released Elastic IP {a.get('PublicIp')}")
    for c in (_aws_json("ecs", "list-clusters") or {}).get("clusterArns", []):
        for s in (_aws_json("ecs", "list-services", "--cluster", c) or {}).get("serviceArns", []):
            _aws("ecs", "delete-service", "--cluster", c, "--service", s, "--force")
        if _aws("ecs", "delete-cluster", "--cluster", c):
            done.append(f"deleted ECS cluster {c.split('/')[-1]}")
    for c in (_aws_json("eks", "list-clusters") or {}).get("clusters", []):
        for fp in (_aws_json("eks", "list-fargate-profiles", "--cluster-name", c) or {}).get("fargateProfileNames", []):
            _aws("eks", "delete-fargate-profile", "--cluster-name", c, "--fargate-profile-name", fp)
        if _aws("eks", "delete-cluster", "--name", c):
            done.append(f"deleting EKS cluster {c} (if it had Fargate profiles, the next run finishes the job)")
    roles = _aws_json("iam", "list-roles", "--query", "Roles[?starts_with(RoleName, 'hero-lab-')].RoleName") or []
    for role in roles:
        for p in (_aws_json("iam", "list-attached-role-policies", "--role-name", role) or {}).get("AttachedPolicies", []):
            _aws("iam", "detach-role-policy", "--role-name", role, "--policy-arn", p["PolicyArn"])
        for p in (_aws_json("iam", "list-role-policies", "--role-name", role) or {}).get("PolicyNames", []):
            _aws("iam", "delete-role-policy", "--role-name", role, "--policy-name", p)
        for ip in (_aws_json("iam", "list-instance-profiles-for-role", "--role-name", role) or {}).get("InstanceProfiles", []):
            _aws("iam", "remove-role-from-instance-profile", "--role-name", role,
                 "--instance-profile-name", ip["InstanceProfileName"])
            _aws("iam", "delete-instance-profile", "--instance-profile-name", ip["InstanceProfileName"])
        if _aws("iam", "delete-role", "--role-name", role):
            done.append(f"deleted IAM role {role}")
    print("janitor: " + ("; ".join(done) or "nothing left over"))
    return done

def set_boundary():
    code, acct = run("whoami", ["aws", "sts", "get-caller-identity", "--query", "Account", "--output", "text"],
                     60, cwd=".", record=False)
    if code or not re.fullmatch(r"\d{12}", acct.strip()):
        raise SystemExit("could not read the lab account id")
    os.environ["BOUNDARY_ARN"] = f"arn:aws:iam::{acct.strip()}:policy/hero-pipeline-boundary"

# ---------- sources ----------
def so_get(path):
    import problems
    return problems.so_get("https://api.stackexchange.com/2.3" + path)

def strip_html(s):
    return " ".join(html.unescape(re.sub(r"<[^>]+>", " ", s or "")).split())

def fetch_sources(urls):
    out = []
    for u in list(urls)[:6]:
        try:
            m = re.match(r"https://github\.com/([\w.-]+/[\w.-]+)/issues/(\d+)", u)
            q = re.search(r"stackoverflow\.com/questions/(\d+)", u)
            if m:
                i = gh("GET", f"/repos/{m[1]}/issues/{m[2]}")
                cs = gh("GET", f"/repos/{m[1]}/issues/{m[2]}/comments?per_page=100")
                out.append({"url": u, "title": i["title"], "body": (i.get("body") or "")[:5000], "comments": [
                    {"by": "maintainer" if c.get("author_association") in MAINTAINERS else "other",
                     "text": (c.get("body") or "")[:2000]}
                    for c in cs if (c.get("user") or {}).get("type") != "Bot"][:40]})
            elif q:
                qq = so_get(f"/questions/{q[1]}?site=stackoverflow&filter=withbody")["items"][0]
                ans = so_get(f"/questions/{q[1]}/answers?site=stackoverflow&sort=votes&order=desc&filter=withbody")
                out.append({"url": u, "title": html.unescape(qq["title"]), "body": strip_html(qq.get("body"))[:5000],
                            "answers": [{"accepted": a.get("is_accepted", False), "score": a.get("score", 0),
                                         "text": strip_html(a.get("body"))[:2500]} for a in ans.get("items", [])[:4]]})
            else:
                out.append({"url": u})
        except Exception as e:
            print(f"warn: source {u}: {e}")
            out.append({"url": u, "error": str(e)[:200]})
    return out

def as_lab(got):
    """A model sometimes returns the lab as JSON text. Anything else stops the lab before AWS is touched."""
    if isinstance(got, str):
        try:
            got = json.loads(got)
        except ValueError:
            pass
    if not isinstance(got, dict):
        raise ValueError(f"the lab came back as {type(got).__name__}, not an object")
    return got

# ---------- main ----------
def save(result, lab=None):
    OUT.mkdir(exist_ok=True)
    if isinstance(lab, dict):                      # the result must always be written, or the spend and failure are lost
        d = OUT / "lab"
        shutil.rmtree(d, ignore_errors=True)
        for f in lab.get("files") or []:
            if FILE_RX.fullmatch(str(f.get("path", ""))):
                (d / f["path"]).parent.mkdir(parents=True, exist_ok=True)
                (d / f["path"]).write_text(redact(str(f.get("content", ""))))
    ev = OUT / "evidence"
    shutil.rmtree(ev, ignore_errors=True)
    ev.mkdir()
    for n, e in enumerate(EVIDENCE, 1):
        (ev / f"{n:02d}-{e['step']}.log").write_text(f"$ {e['cmd']}\n# exit {e['code']} after {e['seconds']}s\n\n{e['output']}\n")
    result["steps"] = [{k: e[k] for k in ("step", "code", "seconds")} for e in EVIDENCE]
    result["usage"] = llm.usage_summary()
    result["usd"] = llm.cost_usd()[0]
    result["claude_usd"] = llm.cost_split()[0]      # paid from the Max plan's Claude credit; the rest is per use
    result["aws_used"] = bool(result.get("applied"))   # a lab stopped by pre-flight built nothing, so it adds no AWS estimate
    result["minutes"] = round((time.time() - START) / 60, 1)
    (OUT / "result.json").write_text(json.dumps(result, indent=1))

def attempt_once(lab, lab_id, result):
    """One full try. Returns (failed_step or None, output). Sets result['status'] as it learns things."""
    env = tf_env(lab_id)
    errs = validate(lab)
    if errs:
        return "validate", "\n".join(errs)
    write_lab(lab, WORK)
    failed, out = plan_and_check(lab_id)
    if failed:
        return failed, out
    result["applied"] = True
    code, out = apply(lab_id)
    if code:
        return "apply", out
    if remaining(WORK_END) < 0:
        return "deadline", "work deadline reached after apply"
    code, out = run("reproduce", ["bash", "reproduce.sh"], 16 * 60, env=env, sandbox=True)
    res = hero_result(out)
    if code or res not in ("reproduced", "not_reproduced"):
        return "reproduce", out
    if res == "not_reproduced":
        result["status"] = "not_reproduced"
        return "reproduce (problem did not appear)", out
    result["status"] = "reproduced_fix_failed"
    if add_fix(lab, WORK):
        failed, out = plan_and_check(lab_id)
        if failed:
            return f"fix.tf {failed}", out
        code, out = apply(lab_id)
        if code:
            return "fix.tf apply", out
    code, out = run("fix", ["bash", "fix.sh"], 16 * 60, env=env, sandbox=True)
    res = hero_result(out)
    if code or res not in ("fixed", "not_fixed"):
        return "fix", out
    if res == "not_fixed":
        return "fix (the fix did not work)", out
    result["status"] = "reproduced_and_fixed"
    return None, out

def main():
    issue_no = int(os.environ["ISSUE"])
    OUT.mkdir(exist_ok=True)
    result = {"issue": issue_no, "run_id": RUN_ID, "status": "failed", "destroyed": None, "attempts": 0}
    lab, lab_id = None, None
    try:
        issue = gh("GET", f"/repos/{HOME_REPO}/issues/{issue_no}")
        labels = {l["name"] for l in issue.get("labels", [])}
        if "pull_request" in issue or not labels & {"radar", "problem"}:
            raise RuntimeError("that issue is not a radar/problem topic")
        slug = slugify(issue["title"])
        kind = "build" if "build" in labels else "problem"
        if re.search(r"(?i)splunk", f"{issue['title']} {issue.get('body')}") and not all(
                os.environ.get(k) for k in SPLUNK_VARS):
            raise RuntimeError("this topic monitors with Splunk Observability Cloud, but SPLUNK_REALM, "
                               "SPLUNK_ACCESS_TOKEN and SPLUNK_API_TOKEN are not all saved for the aws-lab environment")
        not_ready = ready_check(bool(re.search(r"(?i)splunk", f"{issue['title']} {issue.get('body')}")))
        if not_ready:                               # free checks first, so a lab that can't start costs nothing
            result["last_failure"] = {"step": "ready check (no models or AWS used)", "output": not_ready}
            raise RuntimeError(not_ready)
        import editor
        refused = editor.lab_refusal(issue.get("body"))
        if refused:                                 # before any model or AWS money is spent
            raise RuntimeError(refused)
        if not DRY:                                 # before any model or AWS money is spent on this topic again
            import budget
            try:
                comments = []
                for page in range(1, 11):              # Abhi's "raise lab limit" can be on any page
                    got = gh("GET", f"/repos/{HOME_REPO}/issues/{issue_no}/comments?per_page=100&page={page}") or []
                    comments += got if isinstance(got, list) else []
                    if not isinstance(got, list) or len(got) < 100:
                        break
                used, cap = budget.lab_spent(issue_no), budget.lab_cap(comments)
            except Exception as e:                      # a limit that can't be read stops the run, like the monthly budget
                raise RuntimeError(f"the topic's lab spend could not be read, so AWS was not touched: {str(e)[:200]}")
            if used + budget.AWS_LAB_USD > cap:
                result["last_failure"] = {"step": "topic lab limit (AWS was not touched)",
                                          "output": f"this topic has used ${used:.2f} of its ${cap:.2f} limit for paid lab runs"}
                raise RuntimeError(f"this topic has used ${used:.2f} of its ${cap:.2f} lab limit, so AWS was not touched. "
                                   "Abhi can comment \"raise lab limit to $N\" on the issue")
        rules = LAB_RULES + ("\n\n" + BUILD_RULES if kind == "build" else "") + editor.lab_rules(issue.get("body"))
        goal = ("build something useful on AWS and prove it works with real output" if kind == "build" else
                "reproduce a real problem on AWS and then fix it")
        lab_id = f"{slug[:24].strip('-')}-{RUN_ID[-6:]}"
        result.update(title=issue["title"], slug=slug, lab_id=lab_id, kind=kind)
        sources = fetch_sources(used_sources(issue.get("body") or ""))
        (OUT / "topic.json").write_text(json.dumps({"title": issue["title"], "body": issue.get("body"), "sources": sources,
                                                     "kind": kind}))
        context = (f"TOPIC ISSUE TITLE: {issue['title']}\n\nTOPIC ISSUE BODY:\n{issue.get('body')}\n\n"
                   f"SOURCES:\n{json.dumps(sources)}")
        prev = last_failure(issue_no)
        if prev:
            context += ("\n\nTHE PREVIOUS RUN OF THIS TOPIC FAILED LIKE THIS (fix the cause up front; don't repeat it):\n"
                        + prev)
        versions = current_versions()
        if versions:
            context += f"\n\n{VERSIONS_RULE}\n" + "\n".join(versions)
        chat = os.environ.get("CHAT_WORK") == "true"
        if chat:
            lab, review = chat_lab(issue_no), {"writer": "Claude chat"}
        else:
            lab = llm.claude_json("You are an AWS container engineer. You write small, reliable, disposable labs that "
                                  f"{goal}.",
                                  f"Write the lab for this topic.\n\nLAB RULES:\n{rules}\n\n{context}",
                                  LAB_SCHEMA, tool="submit_lab")
            rubric = LAB_RUBRIC + (" For a BUILD topic, blocking also: fix.sh doesn't print real proof that the build "
                                   "works end to end." if kind == "build" else "")
            lab, review = llm.refine("AWS lab", as_lab(lab), rubric, f"LAB RULES:\n{rules}\n\n{context}", LAB_SCHEMA)
            lab = as_lab(lab)
        for _ in range(0 if chat else MAX_PREFLIGHT):
            problems = preflight(lab, issue.get("body") or "")
            if not problems:
                break
            lab = merge_lab(lab, as_lab(llm.claude_json("You are an AWS container engineer fixing your lab before it runs.",
                                         "Pre-flight found these problems. Fix each one. Return summary, expected, only the files you changed, and in delete any file to remove.\n\n"
                                         + "\n".join(problems) + f"\n\nLAB RULES:\n{rules}\n\nYOUR LAB:\n{json.dumps(lab)}\n\n{context}",
                                         LAB_SCHEMA, tool="submit_lab")))
        problems = preflight(lab, issue.get("body") or "")
        result.update(review=review, summary=lab.get("summary", ""), expected=lab.get("expected", ""))
        save(result, lab)
        if problems:
            result["last_failure"] = {"step": "pre-flight (AWS was not touched)", "output": "\n".join(problems)[:3000]}
            raise RuntimeError("pre-flight failed, so AWS was not touched")
        if DRY:
            result["status"] = "dry_run"
            print(f"dry run: lab written and reviewed, AWS not touched. {llm.usage_summary()}")
            return
        if not BUCKET:
            raise RuntimeError("TF_STATE_BUCKET is not set")
        set_boundary()
        result["swept"] = sweep()
        result["janitor_before"] = janitor()
        (OUT / "state.json").write_text(json.dumps({"lab_id": lab_id, "destroyed": False}))
        for attempt in range(1, MAX_ATTEMPTS + 1):
            if result.get("applied") and (WORK / "cleanup.sh").exists():
                run("cleanup", ["bash", "cleanup.sh"], 10 * 60, env=tf_env(lab_id), sandbox=True)  # last try's leftovers
            result["attempts"], result["status"] = attempt, "failed"
            result["attempt_log_from"] = len(EVIDENCE) + 1      # evidence checks read only the final attempt
            failed, out = attempt_once(lab, lab_id, result)
            if not failed:
                result.pop("last_failure", None)
                break
            print(f"attempt {attempt}: failed at {failed}")
            result["last_failure"] = {"step": failed, "output": tail(redact(out), 3000)}
            if chat or attempt == MAX_ATTEMPTS or remaining(WORK_END) < 10 * 60 or failed == "deadline":
                break                              # a chat repairs its own lab, so no repair goes to the API
            previous = lab
            lab = llm.claude_json(
                "You are an AWS container engineer fixing your own lab after a failed run.",
                f"Attempt {attempt} of {MAX_ATTEMPTS} failed at step: {failed}.\n\nEVIDENCE (output tail):\n"
                f"{tail(redact(out), 8000)}\n\nFix the lab so it runs and genuinely does what the topic needs (reproduce "
                f"the problem, or for a build topic, show the before-state and prove the build works). Return summary, "
                f"expected, only the files you changed, and in delete any file to remove. Every other file stays as it is.\n\nLAB RULES:\n{rules}\n\n"
                f"YOUR LAB:\n{json.dumps(lab)}\n\n{context}", LAB_SCHEMA, tool="submit_lab")
            lab = merge_lab(previous, as_lab(lab))
            result.update(summary=lab.get("summary", ""), expected=lab.get("expected", ""))
    except Exception as e:
        print(f"error: {type(e).__name__}: {e}")
        result["error"] = redact(f"{type(e).__name__}: {e}")[:800]
    finally:
        finish(result, lab, lab_id)

def finish(result, lab, lab_id):
    """Always: destroy what was built, from the last config that planned cleanly, then save the result."""
    if lab_id and not DRY and BUCKET:
        if (GOOD / "_runner.tf").exists():
            result["destroyed"] = destroy(lab_id, WORK if WORK.exists() else GOOD, GOOD)
        else:
            result["destroyed"] = True        # nothing ever planned cleanly, so nothing was created
        if result["destroyed"]:
            result["janitor_after"] = janitor()
        (OUT / "state.json").write_text(json.dumps({"lab_id": lab_id, "destroyed": result["destroyed"]}))
    save(result, lab)
    print(f"status={result['status']} destroyed={result['destroyed']} {llm.usage_summary()}")

def recheck(path):
    """A paid recheck of a published lab (recheck-aws.yml). The lab comes from the showmerit repo with the newest
    versions already applied by recheck.py. One attempt, no model, no issue, and no repair: a failure is the result.
    The usual sweep, janitor, destroy and safety net all apply."""
    OUT.mkdir(exist_ok=True)
    lab = as_lab(json.loads(pathlib.Path(path).read_text()))
    slug = slugify(str(lab.get("slug") or "lab"))
    lab_id = f"rc-{slug[:21].strip('-')}-{RUN_ID[-6:]}"      # as long as a replicate lab id, so IAM names still fit
    result = {"recheck": slug, "run_id": RUN_ID, "status": "failed", "destroyed": None, "attempts": 0,
              "lab_id": lab_id, "summary": lab.get("summary", ""), "expected": lab.get("expected", "")}
    built = None
    try:
        errs = validate(lab)
        if errs:
            result["last_failure"] = {"step": "validate (AWS was not touched)", "output": "\n".join(errs)[:3000]}
            raise RuntimeError("the published lab does not pass the runner's file rules")
        not_ready = ready_check(any("SPLUNK_" in str(f.get("content", "")) for f in lab["files"]))
        if not_ready:
            result["last_failure"] = {"step": "ready check (AWS was not touched)", "output": not_ready}
            raise RuntimeError(not_ready)
        if DRY:
            result["status"] = "dry_run"
            return
        if not BUCKET:
            raise RuntimeError("TF_STATE_BUCKET is not set")
        built = lab_id
        set_boundary()
        result["swept"] = sweep()
        result["janitor_before"] = janitor()
        (OUT / "state.json").write_text(json.dumps({"lab_id": lab_id, "destroyed": False}))
        result["attempts"], result["attempt_log_from"] = 1, len(EVIDENCE) + 1
        failed, out = attempt_once(lab, lab_id, result)
        if failed:
            result["last_failure"] = {"step": failed, "output": tail(redact(out), 3000)}
    except Exception as e:
        print(f"error: {type(e).__name__}: {e}")
        result["error"] = redact(f"{type(e).__name__}: {e}")[:800]
    finally:
        finish(result, lab, built)

def destroy_only():
    """Safety net (fresh credentials): kill leftover sandboxes, then destroy from the saved good config."""
    ids = subprocess.run(["docker", "ps", "-q", "--filter", "name=hero-lab-"], capture_output=True, text=True).stdout.split()
    if ids:
        subprocess.run(["docker", "kill", *ids], capture_output=True)
    st = OUT / "state.json"
    if not st.exists():
        print("nothing to clean up"); return
    s = json.loads(st.read_text())
    if s.get("destroyed"):
        print("already destroyed"); return
    set_boundary()
    where = pathlib.Path("work/safety")
    ok = fetch_code(s["lab_id"], where) and destroy(s["lab_id"], WORK if (WORK / "cleanup.sh").exists() else where, where)
    jan = janitor() if ok else []
    s["destroyed"] = bool(ok)
    st.write_text(json.dumps(s))
    r = OUT / "result.json"
    if r.exists():
        res = json.loads(r.read_text()); res["destroyed"] = bool(ok); res["janitor_after"] = jan
        r.write_text(json.dumps(res, indent=1))
    ev = OUT / "evidence"
    ev.mkdir(parents=True, exist_ok=True)
    for n, e in enumerate(EVIDENCE, 1):
        (ev / f"90-safety-{n:02d}-{e['step']}.log").write_text(f"$ {e['cmd']}\n# exit {e['code']}\n\n{e['output']}\n")
    print(f"safety-net destroy: {ok}")
    if not ok:
        sys.exit(1)

if __name__ == "__main__":
    if "--destroy-only" in sys.argv:
        destroy_only()
    elif "--recheck" in sys.argv:
        recheck(sys.argv[sys.argv.index("--recheck") + 1])
    else:
        main()
