---
title: "Lambda nodejs24.x: Keep Your Handlers Answering and OpenTelemetry Traces"
description: "On AWS's Lambda base images, callback and context.done handlers that answer on nodejs22.x stop on nodejs24.x and 26.x. An async rewrite answered on all three, and OpenTelemetry's ESM loader hook gave one span per call in Splunk APM."
image: /assets/posts/lambda-nodejs24-x-keep-your-handlers-answering-and/cover.png
image_alt: "Terminal output where a callback handler and a context.done handler fail on Node.js 24 with HTTP 502 or a TypeError, then answer with result=0 after the async rewrite."
tags: ["aws", "lambda", "opentelemetry", "splunk"]
channels: []
lab: labs/lambda-nodejs24-x-keep-your-handlers-answering-and
linkedin: "An unused callback parameter stops Lambda on Node.js 24.\n\nAWS is ending Lambda support for Node.js 22 (deprecation 30 May 2027). So I ran four handler styles on AWS's Lambda base images for Node.js 22, 24 and 26, twice:\n→ async (event): answers on all three.\n→ (event, context, callback): Runtime.CallbackHandlerDeprecated on 24 and 26.\n→ async (event, context, callback), callback unused: the same error, and no warning on 22.\n→ context.done(): \"context.done is not a function\". cfn-response's send() ends this way.\n\nThe rewrite answered on all three runtimes:\nexports.handler = async (event, context) => result;\n\nFor traces: with OpenTelemetry loaded by --require alone, the Node.js 24 and 26 calls had no span in Splunk APM. Adding the ESM loader hook (--import register.mjs) gave every call one span with its runtime version.\n\nTakeaways:\n→ Look for a third handler parameter, not only for callback().\n→ Check generated custom resources that use cfn-response.\n→ Add the loader hook before you switch runtimes, so traces keep arriving.\n\nThe post has every step and the raw output:\n{LINKS}\n\nWhich of your Lambda functions still take a callback?\n\nI work at Splunk, part of Cisco. Views are my own.\n\n#AWS #Lambda #OpenTelemetry #showmerit"
replies: []
---
![Terminal output where a callback handler and a context.done handler fail on Node.js 24 with HTTP 502 or a TypeError, then answer with result=0 after the async rewrite.](https://abhimanyu9988.github.io/assets/posts/lambda-nodejs24-x-keep-your-handlers-answering-and/cover.png)

In early December AWS Health sent "[Action Required] AWS Lambda end of support for Node.js 22" to accounts with `nodejs22.x` functions. Lambda's runtimes page gives the dates: deprecation on 30 May 2027, no new functions from 29 Jul 2027, no updates from 31 Aug 2027. The handler page adds one line: "Callback-based function handlers are only supported up to Node.js 22."

So I ran four common handler styles on AWS's own Lambda base images for Node.js 22, 24 and 26, twice, and traced them with OpenTelemetry into Splunk APM: what answers, what the new runtimes return instead, the async rewrite that answers on all three, and the `NODE_OPTIONS` line that keeps a span per invocation.

**Where this ran.** Every function ran on `public.ecr.aws/lambda/nodejs:22`, `:24` and `:26` (Node.js 22.24.0, 24.24.0 and 26.15.1, the newest images on 30 December 2026). These images carry Lambda's Node.js runtime and the Runtime Interface Emulator. Each function ran as its own pod on a one-node EKS cluster and was invoked once, so every call was a cold start. No Lambda function was deployed in an AWS account.

**TL;DR**
- On `nodejs24.x` and `nodejs26.x`, a callback handler, and even an async handler that only lists an unused `callback` parameter, fail before they run with `Runtime.CallbackHandlerDeprecated`. A `context.done()` handler fails with `TypeError: context.done is not a function`.
- On `nodejs22.x` all four answered, and only the plain callback handler logged a warning first.
- Rewritten as `async (event, context)` handlers that return their answer, all four answered on all three runtimes, with no warning.
- With OpenTelemetry loaded by `--require` alone, the Node.js 22 calls had their span in Splunk APM and the 24 and 26 calls had none. Adding the OpenTelemetry ESM loader hook gave every call on every runtime exactly one span.

## What each handler returned

| Handler | nodejs22.x | nodejs24.x | nodejs26.x |
|---|---|---|---|
| `async (event)` | answered | answered | answered |
| `(event, context, callback)` | answered, 1 warning | `Runtime.CallbackHandlerDeprecated` (HTTP 502) | same |
| `async (event, context, callback)`, callback unused | answered, no warning | `Runtime.CallbackHandlerDeprecated` (HTTP 502) | same |
| `(event, context)` ending in `context.done()` | answered, no warning | `TypeError: context.done is not a function` | same |

Run 2 matched run 1 in every cell. The Node.js 24 runtime refuses the callback styles at start-up, before the handler runs:

```text
nodejs24.x callback, full message: ERROR: AWS Lambda has removed support for callback-based function handlers starting with Node.js 24. You need to modify this function to use a supported handler signature to use Node.js 24 or later. For more information see https://docs.aws
24-async3-r1: HTTP 502 result=1 warnings=0 error=Runtime.CallbackHandlerDeprecated: ERROR: AWS Lambda has removed support for callback-based function handlers starting with Node.js 24. You need to modify
24-done-r1: HTTP 200 result=2 warnings=0 error=TypeError: context.done is not a function
```

Two of the three had no warning on `nodejs22.x`. The async handler with an unused `callback` parameter is refused exactly like the callback handler, so a third parameter is enough. And `context.done()` gets no warning on Node.js 22. That matters for generated functions too: the `cfn-response` module's `send()` ends with `context.done()`, and Amplify's issue 15018 reports CLI-generated functions that use it on `nodejs22.x`.

![callback handler: answered on 22, refused on 24 and 26](https://abhimanyu9988.github.io/assets/posts/lambda-nodejs24-x-keep-your-handlers-answering-and/step-1.png)

## The fix: async, two parameters, return the answer

```js
// before: callback, async with an unused callback, context.done
exports.handler = (event, context, callback) => { callback(null, result); };
// after: the same answer on nodejs22.x, 24.x and 26.x
exports.handler = async (event, context) => result;
```

All 24 rewritten invocations, four handlers on three runtimes in two runs, answered with no warning.

![rewritten handlers on nodejs24.x: all answer, no warnings](https://abhimanyu9988.github.io/assets/posts/lambda-nodejs24-x-keep-your-handlers-answering-and/step-2.png)

## Keeping a span per invocation in Splunk APM

The functions loaded `@opentelemetry/instrumentation-aws-lambda` 0.79.0 with the OpenTelemetry JS SDK 3.2.0 from `NODE_OPTIONS`, sending spans over OTLP to Splunk Observability Cloud. Each call carried its own trace ID, and the lab read that trace back from Splunk APM.

With `NODE_OPTIONS=--require /var/task/otel.js`, the setup loaded on every runtime, but the instrumentation wrapped the handler only on Node.js 22. Read at least 561 seconds after each call:

```text
22-req-r1: answered=1 otel.js loaded=1 handler patched=1 invocation spans=1 process.runtime.version=22.24.0
24-req-r1: answered=1 otel.js loaded=1 handler patched=0 invocation spans=0
26-req-r1: answered=1 otel.js loaded=1 handler patched=0 invocation spans=0
```

The runtimes' own code shows why. Node.js 22 loads a `.js` handler with `require`; Node.js 24 and 26 load it with `import()`:

```text
nodejs22.x /var/runtime/index.mjs: 1075: const loaded2 = _tryRequireFile(lambdaStylePath, ".js");
nodejs24.x /var/runtime/index.mjs: 595: return existsSync(path3) ? await import(path3) : void 0;
```

OpenTelemetry's ESM loader hook covers `import()`. One file and one more flag:

```js
// register.mjs
import { register } from 'node:module';
register('@opentelemetry/instrumentation/hook.mjs', import.meta.url);
```

```bash
NODE_OPTIONS="--import /var/task/register.mjs --require /var/task/otel.js"
```

With that, all six calls (three runtimes, two runs) had exactly one invocation span in Splunk APM, each with its own `process.runtime.version` and `faas.coldstart=true`:

```text
24-hook-r1: answered=1 otel.js loaded=2 handler patched=1 invocation spans=1 process.runtime.version=24.24.0 faas.coldstart=true
26-hook-r1: answered=1 otel.js loaded=2 handler patched=1 invocation spans=1 process.runtime.version=26.15.1 faas.coldstart=true
```

With the hook, otel.js's load line appears twice in each log; the span count stayed at one. On Node.js 22 the instrumented async handler also logged the callback warning, one line per call (none without OpenTelemetry), and still answered. The OpenTelemetry JS contrib repository tracks Node.js 24 Lambda support in issue 3314.

![--require only: no invocation span on Node.js 24 and 26](https://abhimanyu9988.github.io/assets/posts/lambda-nodejs24-x-keep-your-handlers-answering-and/step-3.png)

## Try it yourself

```bash
git clone https://github.com/Abhimanyu9988/Abhimanyu9988.github.io.git
cd Abhimanyu9988.github.io/labs/lambda-nodejs24-x-keep-your-handlers-answering-and
./check.sh       # free: the same images and handlers in Docker
export SPLUNK_REALM=us1 SPLUNK_ACCESS_TOKEN=... SPLUNK_API_TOKEN=...
export LAB_NAME=lambda-node AWS_REGION=eu-central-1
terraform init && terraform apply
./reproduce.sh   # the four handlers, twice, and OpenTelemetry with --require only
./fix.sh         # the async rewrite, twice, and OpenTelemetry with the loader hook
./cleanup.sh && terraform destroy
```

In my run `reproduce.sh` took 697 s, most of it the 300-second wait for Splunk APM, and `fix.sh` 350 s. One handler needs only Docker: after `./check.sh`, run `docker run -p 9000:8080 -v $PWD/c/fn:/var/task public.ecr.aws/lambda/nodejs:24 index.callbackHandler` and `curl -XPOST -d '{}' localhost:9000/2015-03-31/functions/function/invocations`.

## What I didn't test

- Deployed Lambda functions: cold start times, billing, CloudWatch metrics and warm invocations.
- Lambda Managed Instances, the OpenTelemetry Lambda layers and the Splunk Lambda layer.
- Bundled (esbuild) handlers, ES module (`.mjs`) handlers, and runtime images older than 30 December 2026.

## Every file in this lab

Everything above runs from these files. Open any of them to copy it, or clone the repo as shown:

- [`README.md`](https://github.com/Abhimanyu9988/Abhimanyu9988.github.io/blob/main/labs/lambda-nodejs24-x-keep-your-handlers-answering-and/README.md)
- [`check.sh`](https://github.com/Abhimanyu9988/Abhimanyu9988.github.io/blob/main/labs/lambda-nodejs24-x-keep-your-handlers-answering-and/check.sh)
- [`cleanup.sh`](https://github.com/Abhimanyu9988/Abhimanyu9988.github.io/blob/main/labs/lambda-nodejs24-x-keep-your-handlers-answering-and/cleanup.sh)
- [`fix.sh`](https://github.com/Abhimanyu9988/Abhimanyu9988.github.io/blob/main/labs/lambda-nodejs24-x-keep-your-handlers-answering-and/fix.sh)
- [`k8s/10-fn.yaml`](https://github.com/Abhimanyu9988/Abhimanyu9988.github.io/blob/main/labs/lambda-nodejs24-x-keep-your-handlers-answering-and/k8s/10-fn.yaml)
- [`k8s/20-pod.yaml`](https://github.com/Abhimanyu9988/Abhimanyu9988.github.io/blob/main/labs/lambda-nodejs24-x-keep-your-handlers-answering-and/k8s/20-pod.yaml)
- [`lib.sh`](https://github.com/Abhimanyu9988/Abhimanyu9988.github.io/blob/main/labs/lambda-nodejs24-x-keep-your-handlers-answering-and/lib.sh)
- [`main.tf`](https://github.com/Abhimanyu9988/Abhimanyu9988.github.io/blob/main/labs/lambda-nodejs24-x-keep-your-handlers-answering-and/main.tf)
- [`providers.tf`](https://github.com/Abhimanyu9988/Abhimanyu9988.github.io/blob/main/labs/lambda-nodejs24-x-keep-your-handlers-answering-and/providers.tf)
- [`reproduce.sh`](https://github.com/Abhimanyu9988/Abhimanyu9988.github.io/blob/main/labs/lambda-nodejs24-x-keep-your-handlers-answering-and/reproduce.sh)
- [`splunk.sh`](https://github.com/Abhimanyu9988/Abhimanyu9988.github.io/blob/main/labs/lambda-nodejs24-x-keep-your-handlers-answering-and/splunk.sh)
- [`evidence/`](https://github.com/Abhimanyu9988/Abhimanyu9988.github.io/tree/main/labs/lambda-nodejs24-x-keep-your-handlers-answering-and/evidence): the raw output of my run

## Sources

- [Define Lambda function handler in Node.js (AWS)](https://docs.aws.amazon.com/lambda/latest/dg/nodejs-handler.html)
- [Lambda runtimes (AWS)](https://docs.aws.amazon.com/lambda/latest/dg/lambda-runtimes.html)
- [Deploy Node.js Lambda functions with container images (AWS)](https://docs.aws.amazon.com/lambda/latest/dg/nodejs-image.html)
- [@opentelemetry/instrumentation-aws-lambda (npm)](https://www.npmjs.com/package/@opentelemetry/instrumentation-aws-lambda)
- [cfn-response (npm)](https://www.npmjs.com/package/cfn-response)
