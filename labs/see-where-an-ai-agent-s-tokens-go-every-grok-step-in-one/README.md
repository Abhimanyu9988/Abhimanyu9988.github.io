# Why AI agents burn tokens: every step of a Grok agent and the task's total cost in Splunk APM

An AI agent answers a question by calling the model, running the tools it asks for, and calling the model again with everything so
far, until it can answer. This lab runs a small agent on EKS that answers one on-call question with grok-4.7 and three tools, traces
every model call with the official OpenTelemetry OpenAI instrumentation, and prints, call by call, the tokens and billed cost xAI
reports. Then it adds the OpenTelemetry GenAI agent spans (`invoke_agent` and `execute_tool`) and reads every trace back from
Splunk APM.

## What runs

- EKS 1.34 with one t3.large node (public subnets, no NAT), the Splunk OTel Collector chart 0.163.1 as the agent.
- One Python 3.13 pod with openai 3.60.0 and opentelemetry-instrumentation-openai-v2 2.4b0, exporting traces and metrics over
  OTLP/HTTP to the agent on its node. The capped lab key reaches it as a Kubernetes secret and is never printed.
- The agent `order-checker`: "We sold 200 orders today, but the sales dashboard shows 400. Find out why." Three local tools with
  fixed data: `get_order_count` (database 200, dashboard 400), `list_recent_deploys` (six deploys, one of them a checkout webhook
  retry change at 09:12) and `get_webhook_log` (each order event delivered twice with the same event ID). Reasoning effort low, at
  most 8 model calls per task, no client retries. 4 tasks per run. Each task's instructions start with its own ticket ID, so
  its messages can't match another task's cached prompt.

| Run | What the trace gets |
| --- | --- |
| plain | the OpenTelemetry OpenAI instrumentation only: one chat span per model call |
| fixed | the same, plus an `invoke_agent order-checker` span around each task, with the task's total input tokens, output tokens (answer + reasoning) and billed cost set on it, and an `execute_tool {name}` span around each tool call |

Every model call prints a `STEP` line (xAI's usage and its chat span's trace ID), every tool call a `TOOL` line, every task a `TASK`
line and every span a `SPAN` line. The figures come from those lines with jq. The same trace IDs are then read from Splunk APM.

Both runs also send the app's own usage metrics over OTLP every 5 s, as delta counters, for a Splunk dashboard:
`agent.usage.tokens` by `token_type`, `agent.step.prompt_tokens` by `step`, `agent.usage.cost_usd`, `agent.model_calls` and
`agent.tool_calls`, each with the dimension `mode`. The lab checks they add up to the `STEP` and `TOOL` lines.

## Files

- `k8s/10-app.yaml`: the agent loop. `k8s/11-telemetry.yaml`: tracing and metrics, including the agent and tool spans. `k8s/12-tools.yaml`: the three tools. `k8s/20-agent.yaml`: the pod.
- `lib.sh`: one run, the per-call table and the figures. `metrics.sh`: the app's metric totals against its lines. `splunk.sh`: trace reads from Splunk APM.
- `reproduce.sh`: the plain run. `fix.sh`: the fixed run, then both runs read back from Splunk APM.
- `check.sh`: the free check against a mock server it writes itself, no key and no call to xAI.
- `main.tf`, `cleanup.sh`: the cluster, and removal of what Terraform doesn't track.

## Run it yourself

Set `SPLUNK_REALM`, `SPLUNK_ACCESS_TOKEN`, `SPLUNK_API_TOKEN`, `XAI_API_KEY` (a key with a spend cap) and `LAB_NAME`, apply
`main.tf`, then run `reproduce.sh` and `fix.sh`. The log prints what every model call was billed.
