---
title: "Why AI Agents Burn Tokens: Up to 5 Grok Calls per Question, Traced in Splunk APM"
description: "A grok-4.7 agent on EKS, traced with OpenTelemetry into Splunk APM: 4 or 5 model calls per question, the prompt grew 2.91x by the last call, and invoke_agent and execute_tool spans made each question one trace with its total tokens and cost."
image: /assets/posts/why-ai-agents-burn-tokens-up-to-5-grok-calls-per-question/cover.png
image_alt: "Cover: Why AI Agents Burn Tokens: Up to 5 Grok Calls per Question, Traced in Splunk APM"
tags: ["opentelemetry", "observability", "splunk", "ai"]
channels: []
lab: labs/why-ai-agents-burn-tokens-up-to-5-grok-calls-per-question
linkedin: "One question to an AI agent. 5 calls to Grok.\nThe last call cost more than the other four together.\n\nI gave a small agent one question: we sold 200 orders, the dashboard says 400, why?\nIt found the cause every time: a 09:12 deploy made the order webhook retry, so each order counted twice.\n\nHow it got there:\n→ 4 or 5 model calls per question, one tool per call\n→ every call resends the whole conversation, so the prompt grew from 1,471 to 4,284 tokens\n→ 58.3% of all prompt tokens had been sent before\n→ xAI's cache covered most of that, but a 40-row log from one tool added about 2,600 new tokens to the final call\n\nTo see a whole task in one place, I added two OpenTelemetry spans:\n→ invoke_agent around the task, carrying its total tokens and billed cost\n→ execute_tool around each tool call\nIn Splunk APM, one trace per model call (19 for 4 questions) became one trace per question.\n\nWhat I took away:\n→ Big tool results are where an agent's bill grows. Trim them.\n→ Put the task's totals on one span, and sum only that span type.\n\nI reproduced it on EKS in a throwaway AWS account. Every step and the raw numbers are in the post:\n\n{LINKS}\n\nWhere does your agent spend its tokens?\n\nI work at Splunk, part of Cisco. Views are my own.\n\n#OpenTelemetry #AIAgents #Observability #showmerit"
replies: [{"url": "https://github.com/langfuse/langfuse/issues/16077", "text": "A data point from an OpenTelemetry setup, not Langfuse: I put a tool-calling Grok agent's task totals on its root span using the GenAI invoke_agent span (gen_ai.usage.input_tokens, gen_ai.usage.output_tokens, plus my own xai.usage.cost_usd), with the instrumentation's chat spans and execute_tool spans under it. In Splunk APM all 4 tasks' root spans matched xAI's summed usage. One caveat: the same tokens then sit on two span types, so sum only one. Full replication: {POST_URL}"}, {"url": "https://github.com/openai/codex/issues/14750", "text": "Your point about new uncached prompt growth matched what I measured with a small Grok agent (not Codex): every call resends the conversation, 58.3% of prompt tokens were context sent before, and the provider's cache covered 93.4% of what was resent from the previous call. The expensive call was the one after a tool returned a 40-row log, about 2,600 new uncached tokens. I wrote up the full replication here: {POST_URL}"}]
---
![Cover: Why AI Agents Burn Tokens: Up to 5 Grok Calls per Question, Traced in Splunk APM](https://abhimanyu9988.github.io/assets/posts/why-ai-agents-burn-tokens-up-to-5-grok-calls-per-question/cover.png)

I gave a small AI agent one question: "We sold 200 orders today, but the sales dashboard shows 400. Find out why." It found the right answer every time: the 09:12 checkout deploy made the order webhook retry every delivery, so each order was counted twice.

Getting there took 4 or 5 calls to Grok. In my first task, the last call alone cost more than the four calls before it put together.

That is the "burning tokens" people describe with AI agents. Here is where the tokens go, and how two OpenTelemetry spans put a whole agent task, with its total cost, into one trace in Splunk APM.

**TL;DR**
- One agent question became 4 or 5 model calls, and every call resends the conversation so far.
- From a task's first call to its last, the prompt grew 2.91×. 58.3% of all prompt tokens had already been sent once.
- With the instrumentation alone, every model call was its own trace (19 for 4 questions). An `invoke_agent` span around the task and an `execute_tool` span around each tool made it one trace per question, with the task's totals on the root.

## In plain words

- **An AI agent** lets a model call tools in a loop: the model asks for a tool, the app runs it and sends back the result, until the model can answer.
- **Tokens** are small pieces of text that providers bill by. **Cached tokens** are input the provider saw recently and bills for less.
- **A trace** records one request; each step in it is a **span**. Splunk APM is where they land.

## What I tested

A Python pod on EKS ran the agent with grok-4.7 (reasoning effort low) and three tools with fixed data: an order count, today's deploys, and the order webhook's log. The official [OpenTelemetry OpenAI instrumentation](https://pypi.org/project/opentelemetry-instrumentation-openai-v2/) traced every model call into Splunk APM through the Splunk OTel Collector. Each task started with its own ticket ID, so no task could reuse another's cached prompt. Two runs of 4 tasks: the instrumentation only, then with the agent spans.

## What you'll see: every call bigger than the last

Here is the first run's first task, call by call, as xAI reported it:

| Call | Prompt tokens | Cached | New | Tool it asked for | Billed (ticks) |
| --- | --- | --- | --- | --- | --- |
| 1 | 1,471 | 1,152 | 319 | get_order_count | 14,840,000 |
| 2 | 1,542 | 1,152 | 390 | get_order_count | 15,000,000 |
| 3 | 1,592 | 1,152 | 440 | list_recent_deploys | 16,120,000 |
| 4 | 1,779 | 1,536 | 243 | get_webhook_log | 15,780,000 |
| 5 | 4,284 | 1,664 | 2,620 | (answer) | 66,780,000 |

xAI bills in ticks: 10,000,000,000 to the dollar, so this task cost $0.012852, and call 5 was $0.006678 of it.

All 8 tasks looked alike: 4 or 5 calls, 4 tool calls, $0.011 to $0.0129 each, about $11.90 per 1,000 tasks.

## Why agents burn tokens

**The model keeps no memory between calls.** Each call sends the whole conversation again: instructions, question, earlier answers and tool results. 58.3% of all prompt tokens had already been sent in an earlier call of the same task.

**The prompt cache softens it.** xAI billed 65.7% of prompt tokens as cached. On each task's later calls, the cached tokens covered 93.4% of the context resent from the call before. Even each task's first call had 1,152 cached tokens, though every task started with a fresh ticket ID, so that part must come from before my messages.

**New tokens are what cost.** The webhook log came back as 40 rows, and in the first run the next call carried 2,611 to 2,623 new, uncached tokens. The last call cost 4.42× to 4.45× the first on average. The tools took microseconds; the bill grows where a tool drops a big result into the conversation.

xAI also counts reasoning apart from completion tokens: call 1 had 13 completion and 32 reasoning, and its chat span's `output_tokens` shows the 13.

## What the instrumentation shows on its own

The instrumentation gives every model call a `chat` span with its tokens: the per-call view you need. With nothing around the calls, each is its own trace. The first run's 4 tasks made 19 traces.

![Splunk APM Trace Analyzer for the order-agent service: four invoke_agent order-checker traces with 9 or 10 spans each at 12:48 AM, then single-span chat grok-4.7 traces from the first run](https://abhimanyu9988.github.io/assets/posts/why-ai-agents-burn-tokens-up-to-5-grok-calls-per-question/splunk-trace-list.png)

_Splunk APM, 1 Dec 2026: the second run's 4 tasks on top, the first run's single-call traces below._

## The fix: two span types from the OpenTelemetry GenAI conventions

The [GenAI agent conventions](https://opentelemetry.io/docs/specs/semconv/gen-ai/gen-ai-agent-spans/) define an `invoke_agent` span for the task and an `execute_tool` span per tool call. The instrumentation's chat spans then sit under the task:

```python
def agent_span():
    return tracer.start_as_current_span(f"invoke_agent {AGENT}", kind=SpanKind.INTERNAL, attributes={
        "gen_ai.operation.name": "invoke_agent", "gen_ai.agent.name": AGENT, "gen_ai.provider.name": "x_ai",
        "gen_ai.request.model": MODEL})

def tool_span(name, call_id, step):
    return tracer.start_as_current_span(f"execute_tool {name}", kind=SpanKind.INTERNAL, attributes={
        "gen_ai.operation.name": "execute_tool", "gen_ai.tool.name": name, "gen_ai.tool.call.id": call_id,
        "gen_ai.tool.type": "function", "lab.step": step})
```

When the task ends, its totals go on the task's span:

```python
aspan.set_attribute("gen_ai.usage.input_tokens", tot["prompt"])
aspan.set_attribute("gen_ai.usage.output_tokens", tot["billed_out"])
aspan.set_attribute("gen_ai.usage.cache_read.input_tokens", tot["cached"])
aspan.set_attribute("xai.usage.cost_usd", tot["ticks"] / TICKS_PER_USD)
```

`xai.usage.cost_usd` is my own name for xAI's billed cost; the `gen_ai.*` names are OpenTelemetry's.

Read back from Splunk APM: 4 tasks, 4 traces, all 16 tool calls as `execute_tool` spans, and every root span's tokens and cost equal to xAI's sums for that task.

![Splunk APM span tags on the invoke_agent order-checker span: gen_ai.usage.cache_read.input_tokens 7040, gen_ai.usage.input_tokens 10668, gen_ai.usage.output_tokens 257, lab.steps 5](https://abhimanyu9988.github.io/assets/posts/why-ai-agents-burn-tokens-up-to-5-grok-calls-per-question/splunk-agent-span-tokens.png)

_One task's totals on its root span._

![Splunk APM span tags further down the same span: xai.usage.cost_usd 0.012318](https://abhimanyu9988.github.io/assets/posts/why-ai-agents-burn-tokens-up-to-5-grok-calls-per-question/splunk-agent-span-cost.png)

_The same task's billed cost._

Open the last chat span in that trace and you see the jump: 4,284 input tokens, where the run's first calls averaged 1,470.3.

![Splunk APM span tags on the task's last chat grok-4.7 span: gen_ai.usage.input_tokens 4284, gen_ai.usage.output_tokens 43](https://abhimanyu9988.github.io/assets/posts/why-ai-agents-burn-tokens-up-to-5-grok-calls-per-question/splunk-last-chat-span.png)

_The answer call, after the webhook log joined the conversation._

Before you build a dashboard on this: the root span's `output_tokens` includes reasoning (257 here), as the convention defines it for `invoke_agent`, and the chat spans' doesn't. The same tokens sit on both span types, so sum one type, never all spans. xAI's console lists the same calls, if you want to check a trace against the provider's log.

![xAI console Logs page listing the lab key's grok-4.7 requests on Dec 1 from 00:48:38 to 00:48:51](https://abhimanyu9988.github.io/assets/posts/why-ai-agents-burn-tokens-up-to-5-grok-calls-per-question/xai-logs.png)

_xAI's log for the lab key, second run._

## Try it yourself

EKS 1.34 on one t3.large node, Splunk OTel Collector chart 0.163.1, Python 3.13 with openai 3.60.0 and opentelemetry-instrumentation-openai-v2 2.4b0:

```bash
git clone https://github.com/Abhimanyu9988/Abhimanyu9988.github.io
cd Abhimanyu9988.github.io/labs/why-ai-agents-burn-tokens-up-to-5-grok-calls-per-question
export SPLUNK_REALM=us1 SPLUNK_ACCESS_TOKEN=... SPLUNK_API_TOKEN=... LAB_NAME=agent-lab
export XAI_API_KEY=...   # a key with a spend cap
terraform init && terraform apply
./reproduce.sh   # the instrumentation only
./fix.sh         # the agent and tool spans, then every trace read back from Splunk APM
./cleanup.sh && terraform destroy
```

My run's 38 Grok calls were billed under ten cents. The raw output is in the lab's evidence folder.

## What I didn't test

- A bigger agent: mine has three tools and fixed data.
- Trimming the webhook log, the obvious next step.
- Other models or reasoning efforts.

## Every file in this lab

Everything above runs from these files. Open any of them to copy it, or clone the repo as shown:

- [`README.md`](https://github.com/Abhimanyu9988/Abhimanyu9988.github.io/blob/main/labs/why-ai-agents-burn-tokens-up-to-5-grok-calls-per-question/README.md)
- [`check.sh`](https://github.com/Abhimanyu9988/Abhimanyu9988.github.io/blob/main/labs/why-ai-agents-burn-tokens-up-to-5-grok-calls-per-question/check.sh)
- [`cleanup.sh`](https://github.com/Abhimanyu9988/Abhimanyu9988.github.io/blob/main/labs/why-ai-agents-burn-tokens-up-to-5-grok-calls-per-question/cleanup.sh)
- [`fix.sh`](https://github.com/Abhimanyu9988/Abhimanyu9988.github.io/blob/main/labs/why-ai-agents-burn-tokens-up-to-5-grok-calls-per-question/fix.sh)
- [`k8s/10-app.yaml`](https://github.com/Abhimanyu9988/Abhimanyu9988.github.io/blob/main/labs/why-ai-agents-burn-tokens-up-to-5-grok-calls-per-question/k8s/10-app.yaml)
- [`k8s/11-telemetry.yaml`](https://github.com/Abhimanyu9988/Abhimanyu9988.github.io/blob/main/labs/why-ai-agents-burn-tokens-up-to-5-grok-calls-per-question/k8s/11-telemetry.yaml)
- [`k8s/12-tools.yaml`](https://github.com/Abhimanyu9988/Abhimanyu9988.github.io/blob/main/labs/why-ai-agents-burn-tokens-up-to-5-grok-calls-per-question/k8s/12-tools.yaml)
- [`k8s/20-agent.yaml`](https://github.com/Abhimanyu9988/Abhimanyu9988.github.io/blob/main/labs/why-ai-agents-burn-tokens-up-to-5-grok-calls-per-question/k8s/20-agent.yaml)
- [`lib.sh`](https://github.com/Abhimanyu9988/Abhimanyu9988.github.io/blob/main/labs/why-ai-agents-burn-tokens-up-to-5-grok-calls-per-question/lib.sh)
- [`main.tf`](https://github.com/Abhimanyu9988/Abhimanyu9988.github.io/blob/main/labs/why-ai-agents-burn-tokens-up-to-5-grok-calls-per-question/main.tf)
- [`metrics.sh`](https://github.com/Abhimanyu9988/Abhimanyu9988.github.io/blob/main/labs/why-ai-agents-burn-tokens-up-to-5-grok-calls-per-question/metrics.sh)
- [`providers.tf`](https://github.com/Abhimanyu9988/Abhimanyu9988.github.io/blob/main/labs/why-ai-agents-burn-tokens-up-to-5-grok-calls-per-question/providers.tf)
- [`reproduce.sh`](https://github.com/Abhimanyu9988/Abhimanyu9988.github.io/blob/main/labs/why-ai-agents-burn-tokens-up-to-5-grok-calls-per-question/reproduce.sh)
- [`splunk.sh`](https://github.com/Abhimanyu9988/Abhimanyu9988.github.io/blob/main/labs/why-ai-agents-burn-tokens-up-to-5-grok-calls-per-question/splunk.sh)
- [`evidence/`](https://github.com/Abhimanyu9988/Abhimanyu9988.github.io/tree/main/labs/why-ai-agents-burn-tokens-up-to-5-grok-calls-per-question/evidence): the raw output of my run

## Sources

- [Semantic conventions for GenAI agent and framework spans (OpenTelemetry)](https://opentelemetry.io/docs/specs/semconv/gen-ai/gen-ai-agent-spans/)
- [Function calling (xAI docs)](https://docs.x.ai/docs/guides/function-calling)
- [Cost tracking (xAI docs)](https://docs.x.ai/developers/cost-tracking)
- [opentelemetry-instrumentation-openai-v2 (PyPI)](https://pypi.org/project/opentelemetry-instrumentation-openai-v2/)
- [Monitor LLM and agent performance with AI Agent Monitoring in Splunk Observability Cloud (Splunk blog)](https://www.splunk.com/en_us/blog/observability/monitor-llm-and-agent-performance-with-ai-agent-monitoring-in-splunk-observability-cloud.html)

Disclosure: I work at Splunk, part of Cisco. This is my personal blog; the post isn't sponsored or reviewed by my employer.

---
_I reproduced this in a disposable AWS lab. The lab code and raw output are in the repo. Drafted with AI assistance and reviewed by me._
