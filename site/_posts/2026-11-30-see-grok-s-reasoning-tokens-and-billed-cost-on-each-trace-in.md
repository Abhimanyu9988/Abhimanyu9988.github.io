---
title: "See Grok's Reasoning Tokens and Billed Cost on Each Trace in Splunk APM"
description: "grok-4.7 on EKS, traced with OpenTelemetry into Splunk APM: xAI reports reasoning tokens apart from completion tokens. A span processor puts them and xAI's billed cost on each chat span; all 12 enriched traces matched xAI's numbers."
image: /assets/posts/see-grok-s-reasoning-tokens-and-billed-cost-on-each-trace-in/cover.png
image_alt: "Cover: See Grok's Reasoning Tokens and Billed Cost on Each Trace in Splunk APM"
tags: ["opentelemetry", "observability", "splunk", "kubernetes"]
channels: []
lab: labs/see-grok-s-reasoning-tokens-and-billed-cost-on-each-trace-in
linkedin: "A 20-token answer. 186 output tokens billed.\n\nI asked Grok one line: a store sold 200 orders, the dashboard says 400, what's the cause?\nOne sentence came back. In one call it was 20 tokens. xAI billed 186 output tokens: the other 166 were Grok reasoning before it answered.\n\nReasoning tokens are billed like any output, and xAI reports them apart from completion tokens. The OpenTelemetry chat span's output_tokens is the completion count as the API reports it, so I added two attributes from each response:\n→ gen_ai.usage.reasoning.output_tokens (the OpenTelemetry attribute)\n→ xai.usage.cost_usd (xAI's billed cost)\n\n24 calls to grok-4.7 on EKS, traced into Splunk APM:\n→ 91 to 96% of billed output was reasoning\n→ every call sent 1,242 input tokens for a 21-word question, 1,152 of them cached\n→ after the fix, all 12 fixed traces in Splunk APM carried reasoning tokens and cost matching xAI's numbers\n\nWhat I took away:\n→ Put xAI's billed cost on the span. It includes the cache discount no token count shows.\n→ Add reasoning tokens from the response to see what each answer really cost.\n\nEvery config, the span processor and the raw counts:\n\n{LINKS}\n\nDo you track the cost of each AI call in your traces?\n\nI work at Splunk, part of Cisco. Views are my own.\n\n#OpenTelemetry #Grok #Observability #showmerit"
replies: [{"url": "https://github.com/vercel/ai/issues/9921", "text": "A data point on providers counting tokens differently: with grok-4.7 through xAI's OpenAI-compatible API, 24 calls on 30 Nov 2026, total_tokens was always prompt + completion + reasoning, so reasoning tokens sit outside completion_tokens (OpenAI counts them inside). For a one-line question, reasoning was 91 to 96% of the billed output. xAI also returns usage.cost_in_usd_ticks, which already includes the cached-input discount. Write-up with the raw counts: {POST_URL}"}, {"url": "https://github.com/langchain-ai/langchain/issues/29779", "text": "For xAI's grok-4.7 the reasoning tokens arrive in completion_tokens_details.reasoning_tokens and are not part of completion_tokens (24 calls on 30 Nov 2026: total = prompt + completion + reasoning every time), so a cost calculation needs to add them. The billed cost in usage.cost_in_usd_ticks matched list prices once cached prompt tokens were priced at $0.50 per million, the same in all 24 calls. Details: {POST_URL}"}]
---
![Cover: See Grok's Reasoning Tokens and Billed Cost on Each Trace in Splunk APM](https://abhimanyu9988.github.io/assets/posts/see-grok-s-reasoning-tokens-and-billed-cost-on-each-trace-in/cover.png)

I asked Grok a one-line question: a store sold 200 orders, but its dashboard says 400, so what's the most likely cause? It answered in one sentence, most often: "The dashboard is most likely double-counting each order." In one call the answer was 20 tokens, and the trace Splunk APM read back for it showed 166 reasoning tokens on top: Grok thinking before it answered, billed as output.

Those thinking tokens are called reasoning tokens, and you pay for them like any other output. This post puts them, and the exact cost of each call, on the OpenTelemetry trace in Splunk APM, next to the answer they paid for.

![Splunk APM trace of one Grok call: the chat span shows gen_ai.usage.input_tokens 1242, gen_ai.usage.output_tokens 20 and gen_ai.usage.reasoning.output_tokens 166](https://abhimanyu9988.github.io/assets/posts/see-grok-s-reasoning-tokens-and-billed-cost-on-each-trace-in/splunk-trace-fixed.png)

_One call in Splunk APM (30 Nov 2026, AWS run 46418189309): 20 output tokens, 166 reasoning tokens._

## In plain words

- **A token** is a small piece of text. AI providers count and bill in tokens: input tokens for what you send, output tokens for what comes back.
- **Reasoning tokens** are output the model writes for itself and never shows you. grok-4.7 always reasons; you choose how hard with `reasoning_effort` (low, medium, high or xhigh, per [xAI's reasoning docs](https://docs.x.ai/docs/guides/reasoning)).
- **A trace** is the record of one request in your app. Each step inside it is a **span**. The official OpenTelemetry instrumentation for the OpenAI client ([`opentelemetry-instrumentation-openai-v2`](https://pypi.org/project/opentelemetry-instrumentation-openai-v2/)) gives every Grok call a `chat` span with its token counts, because the app calls xAI through the OpenAI client at `https://api.x.ai/v1`.
- **Splunk APM** is where those traces land, so you can open any call and see what it did.

## What I tested

A small Python app on EKS asked grok-4.7 the same 21-word question 24 times: 6 times at reasoning effort low and 6 at high, alternating, then the same 12 again with the fix. The OpenTelemetry instrumentation traced every call and sent it through the Splunk OTel Collector to Splunk APM. For each call the app printed xAI's own usage, including the billed cost in `cost_in_usd_ticks` (10,000,000,000 ticks to the dollar, per xAI's docs), next to what the trace carried. Then the lab read every trace back from Splunk APM by its ID.

This is one model, one short prompt and 6 calls per effort. Your prompts will reason more or less.

## What the chat span records

xAI reports reasoning tokens apart from completion tokens: in every call, total tokens = prompt + completion + reasoning. The instrumentation's `gen_ai.usage.output_tokens` is the completion tokens as the API reports them, so the reasoning sits outside it. Across the four groups of 6 calls, 91.2 to 95.9% of the output xAI billed was reasoning that `output_tokens` doesn't include.

![Splunk APM trace of a call before the fix: the chat span has gen_ai.usage.input_tokens 1242 and gen_ai.usage.output_tokens 27, and no reasoning attribute](https://abhimanyu9988.github.io/assets/posts/see-grok-s-reasoning-tokens-and-billed-cost-on-each-trace-in/splunk-trace-plain.png)

_Before enrichment: 27 output tokens on the span. xAI's usage for this call reported 246 reasoning tokens._

| Group (6 calls) | Completion tokens, avg | Reasoning tokens, avg (min to max) | Billed, USD per 1,000 calls |
| --- | --- | --- | --- |
| plain, low effort | 18.7 | 199 (120 to 261) | 2.062 |
| plain, high effort | 14.2 | 331 (248 to 435) | 2.827 |
| fixed, low effort | 15.2 | 189 (166 to 215) | 1.981 |
| fixed, high effort | 16 | 264.8 (192 to 455) | 2.441 |

The low and high ranges overlapped in both runs, so these 12 calls per run don't show that high effort costs more. A bigger sample would.

## Two surprises in the bill

**Your one-line question is 1,242 input tokens.** Every call reported 1,242 prompt tokens for a 21-word question, and 1,152 of them were served from xAI's prompt cache.

**Cached tokens are cheaper, and that changes any estimate.** The lab priced each call's usage at grok-4.7's list prices from [xAI's models page](https://docs.x.ai/developers/models): $2 per million input tokens and $6 per million output, with reasoning priced as output. Priced that way, 0 of 24 calls matched the bill within 1%, because every call had 1,152 cached prompt tokens and that page gives no cached-input price. So the lab worked the cached price out from each bill: (billed cost minus uncached input and output at list prices) divided by the cached tokens. It printed "12 calls, avg 0.5, min 0.5, max 0.5" for each run: $0.50 per million cached tokens, the same in all 24 calls.

So an estimate built from the span alone is wrong twice: it prices all 1,242 input tokens at full price, and it leaves out the reasoning. Here the two errors pull in opposite directions. The span-only estimate came out at $2.569 to $2.596 per 1,000 calls in every group, while the bill ran from $1.981 to $2.827. Change the prompt or the effort and the gap moves.

## Enrich the chat span with xAI's numbers

OpenTelemetry already has an attribute for this: `gen_ai.usage.reasoning.output_tokens`. xAI already returns the billed cost. A small span processor holds each `chat` span until the response is back, then adds both (trimmed from the lab's script, where the plain run lets every span pass straight through):

```python
class AddUsage(SpanProcessor):
    """Holds each chat span until the app has xAI's response, then exports it with
    the response's reasoning tokens and billed cost added."""
    def __init__(self, delegate):
        self.delegate, self.held = delegate, {}
    def on_start(self, span, parent_context=None):
        self.delegate.on_start(span, parent_context=parent_context)
    def on_end(self, span):
        if span.name.startswith("chat"):
            self.held[span.context.trace_id] = span
            return
        self.delegate.on_end(span)
    def add(self, trace_id, extra):
        s = self.held.pop(trace_id, None)
        if s is None:
            return
        self.delegate.on_end(ReadableSpan(name=s.name, context=s.context, parent=s.parent,
            resource=s.resource, attributes={**(s.attributes or {}), **extra}, events=s.events,
            links=s.links, kind=s.kind, status=s.status, start_time=s.start_time,
            end_time=s.end_time, instrumentation_scope=s.instrumentation_scope))
```

After each call, the app passes in what the response said:

```python
usage.add(trace_id, {"gen_ai.usage.reasoning.output_tokens": reasoning,
                     "xai.usage.cost_usd": ticks / 10_000_000_000})
```

`gen_ai.usage.reasoning.output_tokens` is the OpenTelemetry attribute, and it's what makes this possible. `xai.usage.cost_usd` is my own name for xAI's billed cost, in dollars. It isn't an OpenTelemetry attribute.

Before you use this in production: the lab makes one call per trace and one call at a time. Key the held spans by the chat span's own span ID (or put it in a context variable) if a trace makes several calls, guard the dictionary with a lock if calls run concurrently, and export any held span that never gets its response after a timeout, so nothing piles up in memory.

## What Splunk APM shows now

The lab read all 24 traces back from Splunk APM. In the 12 fixed calls, every chat span carried both attributes, each equal to what xAI's response said for that call. None of the 12 plain chat spans had either one.

![Splunk APM span tags for the same call: span.kind client and xai.usage.cost_usd 0.001872](https://abhimanyu9988.github.io/assets/posts/see-grok-s-reasoning-tokens-and-billed-cost-on-each-trace-in/splunk-cost.png)

_The same call's billed cost on its span: $0.001872._

The chat span also carries `gen_ai.response.id`. For the call above it's 83dd8ac1-5bb6-4ab0-b5ae-b118b0e4a8f7, and xAI's request log shows the same ID at 13:35:29 (both screenshots), so you can go from an expensive trace to the request in xAI's console. The lab didn't compare the IDs for the other 23 calls.

![xAI console request log listing the lab's grok-4.7 calls by time and request ID, including 13:35:29 with request ID 83dd8ac1…e4a8f7](https://abhimanyu9988.github.io/assets/posts/see-grok-s-reasoning-tokens-and-billed-cost-on-each-trace-in/xai-logs.png)

_xAI's request log for the lab key. The 13:35:29 call is the trace above: same ID, 83dd8ac1…e4a8f7._

## Try it yourself

What runs: EKS 1.34 with one t3.large node, the Splunk OTel Collector chart 0.163.1, and one Python 3.13 pod with openai 3.60.0, opentelemetry-instrumentation-openai-v2 2.4b0 and opentelemetry-util-genai 1.1b0, sending traces over OTLP/HTTP to the Splunk agent on its node.

```bash
git clone https://github.com/Abhimanyu9988/Abhimanyu9988.github.io
cd Abhimanyu9988.github.io/labs/see-grok-s-reasoning-tokens-and-billed-cost-on-each-trace-in
export SPLUNK_REALM=us1 SPLUNK_ACCESS_TOKEN=... SPLUNK_API_TOKEN=... LAB_NAME=grok-lab
export XAI_API_KEY=...   # a key with a spend cap
terraform init && terraform apply
./reproduce.sh   # plain: the instrumentation only
./fix.sh         # the span processor, then every trace read back from Splunk APM
```

Use a separate xAI key with a spending limit, and pass it to the pod as a Kubernetes secret, the way `reproduce.sh` does. Everything here ran in a throwaway AWS account that was destroyed after the run.

## What to take away

- For grok-4.7, xAI counts reasoning tokens apart from completion tokens. To see them on a trace, add `gen_ai.usage.reasoning.output_tokens` from the response.
- Put xAI's `cost_in_usd_ticks` on the span too. It already includes the cached-input discount, which no token count shows.
- Expect a one-line question to send far more than its words: here, 1,242 input tokens per call, most of them cached.

## Every file in this lab

Everything above runs from these files. Open any of them to copy it, or clone the repo as shown:

- [`README.md`](https://github.com/Abhimanyu9988/Abhimanyu9988.github.io/blob/main/labs/see-grok-s-reasoning-tokens-and-billed-cost-on-each-trace-in/README.md)
- [`check.sh`](https://github.com/Abhimanyu9988/Abhimanyu9988.github.io/blob/main/labs/see-grok-s-reasoning-tokens-and-billed-cost-on-each-trace-in/check.sh)
- [`cleanup.sh`](https://github.com/Abhimanyu9988/Abhimanyu9988.github.io/blob/main/labs/see-grok-s-reasoning-tokens-and-billed-cost-on-each-trace-in/cleanup.sh)
- [`fix.sh`](https://github.com/Abhimanyu9988/Abhimanyu9988.github.io/blob/main/labs/see-grok-s-reasoning-tokens-and-billed-cost-on-each-trace-in/fix.sh)
- [`k8s/20-asker.yaml`](https://github.com/Abhimanyu9988/Abhimanyu9988.github.io/blob/main/labs/see-grok-s-reasoning-tokens-and-billed-cost-on-each-trace-in/k8s/20-asker.yaml)
- [`lib.sh`](https://github.com/Abhimanyu9988/Abhimanyu9988.github.io/blob/main/labs/see-grok-s-reasoning-tokens-and-billed-cost-on-each-trace-in/lib.sh)
- [`main.tf`](https://github.com/Abhimanyu9988/Abhimanyu9988.github.io/blob/main/labs/see-grok-s-reasoning-tokens-and-billed-cost-on-each-trace-in/main.tf)
- [`providers.tf`](https://github.com/Abhimanyu9988/Abhimanyu9988.github.io/blob/main/labs/see-grok-s-reasoning-tokens-and-billed-cost-on-each-trace-in/providers.tf)
- [`reproduce.sh`](https://github.com/Abhimanyu9988/Abhimanyu9988.github.io/blob/main/labs/see-grok-s-reasoning-tokens-and-billed-cost-on-each-trace-in/reproduce.sh)
- [`splunk.sh`](https://github.com/Abhimanyu9988/Abhimanyu9988.github.io/blob/main/labs/see-grok-s-reasoning-tokens-and-billed-cost-on-each-trace-in/splunk.sh)
- [`evidence/`](https://github.com/Abhimanyu9988/Abhimanyu9988.github.io/tree/main/labs/see-grok-s-reasoning-tokens-and-billed-cost-on-each-trace-in/evidence): the raw output of my run

## Sources

- [Cost tracking (xAI docs)](https://docs.x.ai/developers/cost-tracking)
- [Models and pricing (xAI docs)](https://docs.x.ai/developers/models)
- [Reasoning (xAI docs)](https://docs.x.ai/docs/guides/reasoning)
- [opentelemetry-instrumentation-openai-v2 (PyPI)](https://pypi.org/project/opentelemetry-instrumentation-openai-v2/)
- [GenAI attributes registry (OpenTelemetry)](https://opentelemetry.io/docs/specs/semconv/attributes-registry/gen-ai/)
- [Grok 3 API: reasoning tokens are counted differently (DEV)](https://dev.to/maximsaplin/grok-3-api-reasoning-tokens-are-counted-differently-197)

I work at Splunk, part of Cisco. Views are my own.
