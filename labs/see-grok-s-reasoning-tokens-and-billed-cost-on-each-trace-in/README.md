# What each Grok call costs: reasoning tokens and billed cost on OpenTelemetry traces in Splunk APM

grok-4.7 reasons before it answers, and xAI bills those reasoning tokens. This lab calls the Grok API from a small Python
app on EKS, traces every call with the official OpenTelemetry OpenAI instrumentation, and compares, call by call, what
xAI's response reports (prompt, completion and reasoning tokens, and the billed `cost_in_usd_ticks`) with what the trace
carries. Then it adds two attributes to each request's span and reads every trace back from Splunk APM.

## What runs

- EKS 1.34 with one t3.large node (public subnets, no NAT), the Splunk OTel Collector chart 0.163.1 as the agent.
- One Python 3.13 pod with openai 3.60.0 and opentelemetry-instrumentation-openai-v2 2.4b0, exporting traces over
  OTLP/HTTP to the agent on its node. The capped lab key reaches it as a Kubernetes secret and is never printed.
- The same question every time: "A store sold 200 orders today, but its dashboard shows 400. In one short sentence, what
  is the most likely cause?" 6 calls at reasoning effort low and 6 at high, alternating call by call, with no client retries.

| Run | What the trace gets |
| --- | --- |
| plain | the OpenTelemetry instrumentation only |
| fixed | the same, plus a span processor that adds `gen_ai.usage.reasoning.output_tokens` (OpenTelemetry) and `xai.usage.cost_usd` (this app's own) to the instrumentation's chat span, from the response |

Every call prints a `CALL` line (xAI's usage) and every span a `SPAN` line (its token attributes). The figures come from
those lines with jq. The same trace IDs are then read from Splunk APM.

## Files

- `k8s/20-asker.yaml`: the script (ConfigMap) and the pod.
- `lib.sh`: one run, the per-call table and the figures. `splunk.sh`: trace reads from Splunk APM.
- `reproduce.sh`: the plain run. `fix.sh`: the fixed run, then both runs read back from Splunk APM.
- `check.sh`: the free check against a mock server it writes itself, no key and no call to xAI.
- `main.tf`, `cleanup.sh`: the cluster, and removal of what Terraform doesn't track.

## Run it yourself

Set `SPLUNK_REALM`, `SPLUNK_ACCESS_TOKEN`, `SPLUNK_API_TOKEN`, `XAI_API_KEY` (a key with a spend cap) and `LAB_NAME`,
apply `main.tf`, then run `reproduce.sh` and `fix.sh`. The lab's log prints what the 24 Grok calls were billed.
