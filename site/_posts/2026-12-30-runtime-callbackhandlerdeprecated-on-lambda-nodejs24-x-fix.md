---
title: "Runtime.CallbackHandlerDeprecated on Lambda nodejs24.x: Fix and OTel Spans"
description: "On AWS's Lambda base images for Node.js 22, 24 and 26: callback, unused-callback and context.done handlers that answer on nodejs22.x return errors on nodejs24.x and 26.x. An async rewrite answered on all three, and OpenTelemetry's ESM loader hook gave every call one span in Splunk APM."
image: /assets/posts/runtime-callbackhandlerdeprecated-on-lambda-nodejs24-x-fix/cover.png
image_alt: "Terminal output showing a nodejs24.x context.done() handler failing with TypeError, then answering with result 0 and no warnings after the async rewrite."
tags: ["aws", "lambda", "opentelemetry", "splunk"]
channels: []
lab: labs/runtime-callbackhandlerdeprecated-on-lambda-nodejs24-x-fix
linkedin: "An unused callback parameter stops Lambda on Node.js 24.\n\nAWS is ending Lambda support for Node.js 22 (deprecation 30 May 2027). So I ran four handler styles on AWS's Lambda base images for Node.js 22, 24 and 26, twice:\n→ async (event): answers on all three.\n→ (event, context, callback): Runtime.CallbackHandlerDeprecated on 24 and 26.\n→ async (event, context, callback), callback unused: the same error, and no warning on 22.\n→ context.done(): answers on 22, \"context.done is not a function\" on 24 and 26. cfn-response's send() calls it.\n\nThe rewrite answered on all three runtimes:\nexports.handler = async (event, context) => result;\n\nFor traces, add OpenTelemetry's ESM loader hook (--import register.mjs): every call on all three runtimes then had one span in Splunk APM with its runtime version. With --require alone, the 24 and 26 calls had none.\n\nTakeaways:\n→ Look for a third handler parameter, not only for callback().\n→ Check generated custom resources that use cfn-response.\n→ Add the loader hook before you switch runtimes, so traces keep arriving.\n\nThe post has every step and the raw output:\n{LINKS}\n\nWhich of your Lambda functions still take a callback?\n\nI work at Splunk, part of Cisco. Views are my own.\n\n#AWS #Lambda #OpenTelemetry #showmerit"
replies: []
---
![Terminal output showing a nodejs24.x context.done() handler failing with TypeError, then answering with result 0 and no warnings after the async rewrite.](https://abhimanyu9988.github.io/assets/posts/runtime-callbackhandlerdeprecated-on-lambda-nodejs24-x-fix/cover.png)

In early December AWS Health sent "[Action Required] AWS Lambda end of support for Node.js 22" to accounts with `nodejs22.x` functions; public repositories quote it, for example [aws/agentcore-cli issue 2995](https://github.com/aws/agentcore-cli/issues/2995). Lambda's [runtimes page](https://docs.aws.amazon.com/lambda/latest/dg/lambda-runtimes.html) gives the dates: deprecation on 30 May 2027, no new functions from 29 Jul 2027, no updates from 31 Aug 2027. The [handler page](https://docs.aws.amazon.com/lambda/latest/dg/nodejs-handler.html) adds one line: "Callback-based function handlers are only supported up to Node.js 22."

So I ran four common handler styles on AWS's own Lambda base images for Node.js 22, 24 and 26, twice. Separately, I traced an async handler on each runtime with OpenTelemetry into Splunk APM. You get the async rewrite that answered on all three runtimes, and the `NODE_OPTIONS` line that gave every call one span.

**Where this ran.** Every function ran on `public.ecr.aws/lambda/nodejs:22`, `:24` and `:26` (Node.js 22.24.0, 24.24.0 and 26.15.1, the newest images on 30 December 2026). These images carry Lambda's Node.js runtime and the Runtime Interface Emulator. Each function ran as its own pod on a one-node EKS cluster and was invoked once, so every call was a cold start. No Lambda function was deployed in an AWS account. As a check on the emulator, a 5-second handler with a 3-second timeout on nodejs24.x returned `Task timed out after 3.00 seconds` in both runs.

**TL;DR**
- On `nodejs24.x` and `nodejs26.x`, a callback handler, and an async handler that only lists an unused `callback` parameter, returned `Runtime.CallbackHandlerDeprecated` instead of their answer. A `context.done()` handler returned `TypeError: context.done is not a function`.
- On `nodejs22.x` all four answered. Only the plain callback handler logged a warning.
- Rewritten as `async (event, context)` handlers that return their answer, all four answered on all three runtimes with no warning.
- For traces, add OpenTelemetry's ESM loader hook: with it, every call on every runtime had exactly one span in Splunk APM.

## What each handler returned

| Handler | nodejs22.x | nodejs24.x | nodejs26.x |
|---|---|---|---|
| `async (event)` | answered | answered | answered |
| `(event, context, callback)` | answered, 1 warning | `Runtime.CallbackHandlerDeprecated`, HTTP 502 | same |
| `async (event, context, callback)`, callback unused | answered, no warning | `Runtime.CallbackHandlerDeprecated`, HTTP 502 | same |
| `(event, context)` ending in `context.done()` | answered, no warning | `TypeError: context.done is not a function`, HTTP 200 from the emulator with the error in the body | same |

Run 2 matched run 1 in every cell. The raw lines:

```text
nodejs24.x callback, full message: ERROR: AWS Lambda has removed support for callback-based function handlers starting with Node.js 24. You need to modify this function to use a supported handler signature to use Node.js 24 or later. For more information see https://docs.aws
24-async3-r1: HTTP 502 result=1 warnings=0 error=Runtime.CallbackHandlerDeprecated: ERROR: AWS Lambda has removed support for callback-based function handlers starting with Node.js 24. You need to modify
24-done-r1: HTTP 200 result=2 warnings=0 error=TypeError: context.done is not a function
```

Two of the three had no warning on `nodejs22.x`. The async handler with an unused `callback` parameter got the same error as the callback handler, so a third parameter is enough. `context.done()` got no warning on Node.js 22, and on 24 the emulator returned its error with HTTP 200 (and the callback errors with HTTP 502). Those codes are the emulator's; on deployed Lambda, check `errorType` in the response body or the `X-Amz-Function-Error` header that the [Invoke API](https://docs.aws.amazon.com/lambda/latest/api/API_Invoke.html) sets on function errors, not the status code alone. Generated functions use it too: the [cfn-response](https://www.npmjs.com/package/cfn-response) module's `send()` calls `context.done()`, and Amplify's [issue 15018](https://github.com/aws-amplify/amplify-cli/issues/15018) reports CLI-generated functions built on it.

![reproduce.sh: callback handlers on nodejs24.x and 26.x vs nodejs22.x](https://abhimanyu9988.github.io/assets/posts/runtime-callbackhandlerdeprecated-on-lambda-nodejs24-x-fix/step-1.png)

## The fix: async, two parameters, return the answer

```js
// before: (event, context, callback) => { callback(null, result); }
// after, the same answer on nodejs22.x, 24.x and 26.x:
exports.handler = async (event, context) => result;
```

For the async handler with an unused `callback`, removing the third parameter is the whole change. All 24 rewritten invocations, four handlers on three runtimes in two runs, answered with no warning.

To find handlers to change, list exported functions with three or more parameters and search for `context.done` and `cfn-response`:

```bash
node -e 'const m = require("./index.js"); for (const [k, f] of Object.entries(m)) if (typeof f === "function" && f.length >= 3) console.log(k, f.length)'
grep -rnE "context\.done|cfn-response" --include=*.js .
```

![fix.sh: rewritten handlers now answer on nodejs24.x and 26.x (before: error codes)](https://abhimanyu9988.github.io/assets/posts/runtime-callbackhandlerdeprecated-on-lambda-nodejs24-x-fix/step-2.png)

## One span per invocation in Splunk APM: add the ESM loader hook

Node.js 24 and 26 load the handler file with `import()`, and OpenTelemetry's ESM loader hook is what lets `@opentelemetry/instrumentation-aws-lambda` wrap a handler loaded that way. One file and one more flag:

```js
// register.mjs
import { register } from 'node:module';
register('@opentelemetry/instrumentation/hook.mjs', import.meta.url);
```

```bash
NODE_OPTIONS="--import /var/task/register.mjs --require /var/task/otel.js"
```

`otel.js` sets up the OpenTelemetry JS SDK 3.2.0 with `@opentelemetry/instrumentation-aws-lambda` 0.79.0 and sends spans over OTLP to Splunk Observability Cloud. Each call carried its own trace ID, and the lab read that trace back from Splunk APM, 254 to 315 seconds after the call. All six calls had exactly one invocation span with their own `process.runtime.version`:

```text
22-hook-r1: answered=1 handler patched=1 invocation spans=1 process.runtime.version=22.24.0 faas.coldstart=true read 315s after the call
24-hook-r1: answered=1 handler patched=1 invocation spans=1 process.runtime.version=24.24.0 faas.coldstart=true read 306s after the call
26-hook-r1: answered=1 handler patched=1 invocation spans=1 process.runtime.version=26.15.1 faas.coldstart=true read 296s after the call
22-hook-r2: answered=1 handler patched=1 invocation spans=1 process.runtime.version=22.24.0 faas.coldstart=true read 272s after the call
24-hook-r2: answered=1 handler patched=1 invocation spans=1 process.runtime.version=24.24.0 faas.coldstart=true read 263s after the call
26-hook-r2: answered=1 handler patched=1 invocation spans=1 process.runtime.version=26.15.1 faas.coldstart=true read 254s after the call
```

The before state: with `NODE_OPTIONS=--require /var/task/otel.js` alone, `otel.js` loaded on every runtime and the instrumentation wrapped the handler on Node.js 22 only. Read 561 to 626 seconds after each call, the 22 calls had one span each and the 24 and 26 calls none:

```text
22-req-r1: answered=1 otel.js loaded=1 handler patched=1 invocation spans=1 process.runtime.version=22.24.0 read 626s after the call
24-req-r1: answered=1 otel.js loaded=1 handler patched=0 invocation spans=0 read 616s after the call
26-req-r1: answered=1 otel.js loaded=1 handler patched=0 invocation spans=0 read 607s after the call
```

The runtimes' own code shows the difference: Node.js 22 loads a `.js` handler with `require`, Node.js 24 and 26 with `import()`:

```text
nodejs22.x /var/runtime/index.mjs: 1075: const loaded2 = _tryRequireFile(lambdaStylePath, ".js");
nodejs24.x /var/runtime/index.mjs: 595: return existsSync(path3) ? await import(path3) : void 0;
```

Two more things from the log. With the hook, `otel.js`'s load line appears twice in each log, and the span count stayed at one. On Node.js 22 the instrumented async handler logged the callback warning once per call, while the same handler without OpenTelemetry logged none, so the warning comes from the instrumentation's wrapper around the handler, not the handler itself; the call still answered. OpenTelemetry's JS contrib repository has Node.js 24 Lambda support open in [issue 3314](https://github.com/open-telemetry/opentelemetry-js-contrib/issues/3314).

![reproduce.sh with --require only: no spans on nodejs24.x and 26.x](https://abhimanyu9988.github.io/assets/posts/runtime-callbackhandlerdeprecated-on-lambda-nodejs24-x-fix/step-3.png)

## Try it yourself

```bash
git clone https://github.com/Abhimanyu9988/Abhimanyu9988.github.io.git
cd Abhimanyu9988.github.io/labs/runtime-callbackhandlerdeprecated-on-lambda-nodejs24-x-fix
./check.sh       # free: the same images and handlers in Docker, spans printed to the log
export SPLUNK_REALM=us1 SPLUNK_ACCESS_TOKEN=... SPLUNK_API_TOKEN=...
export LAB_NAME=lambda-node AWS_REGION=eu-central-1
terraform init && terraform apply
./reproduce.sh   # the four handlers, twice, and OpenTelemetry with --require only
./fix.sh         # the async rewrite, twice, and OpenTelemetry with the loader hook
./cleanup.sh && terraform destroy
```

The Terraform reads three variables, `region`, `lab_name` and `permissions_boundary`, and the `aws` provider. If the lab folder has no `providers.tf` that declares them, add one:

```hcl
variable "region" { default = "eu-central-1" }
variable "lab_name" { default = "lambda-node" }
variable "permissions_boundary" { default = null }
provider "aws" { region = var.region }
```

In my run `reproduce.sh` took 697 s, including a 299-second wait for Splunk APM, and `fix.sh` 350 s. One handler needs only Docker: after `./check.sh`, run `docker run -p 9000:8080 -v $PWD/c/fn:/var/task public.ecr.aws/lambda/nodejs:24 index.callbackHandler`, then `curl -XPOST -d '{}' localhost:9000/2015-03-31/functions/function/invocations`.

## What I didn't test

- Deployed Lambda functions: cold start times, billing, CloudWatch metrics and warm invocations.
- Lambda Managed Instances, the OpenTelemetry Lambda layers and the Splunk Lambda layer.
- Bundled (esbuild) handlers, ES module (`.mjs`) handlers, and runtime images older than 30 December 2026.

## Every file in this lab

Everything above runs from these files. Open any of them to copy it, or clone the repo as shown:

- [`README.md`](https://github.com/Abhimanyu9988/Abhimanyu9988.github.io/blob/main/labs/runtime-callbackhandlerdeprecated-on-lambda-nodejs24-x-fix/README.md)
- [`check.sh`](https://github.com/Abhimanyu9988/Abhimanyu9988.github.io/blob/main/labs/runtime-callbackhandlerdeprecated-on-lambda-nodejs24-x-fix/check.sh)
- [`cleanup.sh`](https://github.com/Abhimanyu9988/Abhimanyu9988.github.io/blob/main/labs/runtime-callbackhandlerdeprecated-on-lambda-nodejs24-x-fix/cleanup.sh)
- [`fix.sh`](https://github.com/Abhimanyu9988/Abhimanyu9988.github.io/blob/main/labs/runtime-callbackhandlerdeprecated-on-lambda-nodejs24-x-fix/fix.sh)
- [`k8s/10-fn.yaml`](https://github.com/Abhimanyu9988/Abhimanyu9988.github.io/blob/main/labs/runtime-callbackhandlerdeprecated-on-lambda-nodejs24-x-fix/k8s/10-fn.yaml)
- [`k8s/20-pod.yaml`](https://github.com/Abhimanyu9988/Abhimanyu9988.github.io/blob/main/labs/runtime-callbackhandlerdeprecated-on-lambda-nodejs24-x-fix/k8s/20-pod.yaml)
- [`lib.sh`](https://github.com/Abhimanyu9988/Abhimanyu9988.github.io/blob/main/labs/runtime-callbackhandlerdeprecated-on-lambda-nodejs24-x-fix/lib.sh)
- [`main.tf`](https://github.com/Abhimanyu9988/Abhimanyu9988.github.io/blob/main/labs/runtime-callbackhandlerdeprecated-on-lambda-nodejs24-x-fix/main.tf)
- [`providers.tf`](https://github.com/Abhimanyu9988/Abhimanyu9988.github.io/blob/main/labs/runtime-callbackhandlerdeprecated-on-lambda-nodejs24-x-fix/providers.tf)
- [`reproduce.sh`](https://github.com/Abhimanyu9988/Abhimanyu9988.github.io/blob/main/labs/runtime-callbackhandlerdeprecated-on-lambda-nodejs24-x-fix/reproduce.sh)
- [`splunk.sh`](https://github.com/Abhimanyu9988/Abhimanyu9988.github.io/blob/main/labs/runtime-callbackhandlerdeprecated-on-lambda-nodejs24-x-fix/splunk.sh)
- [`evidence/`](https://github.com/Abhimanyu9988/Abhimanyu9988.github.io/tree/main/labs/runtime-callbackhandlerdeprecated-on-lambda-nodejs24-x-fix/evidence): the raw output of my run

## Sources

- [Define Lambda function handler in Node.js (AWS)](https://docs.aws.amazon.com/lambda/latest/dg/nodejs-handler.html)
- [Lambda runtimes (AWS)](https://docs.aws.amazon.com/lambda/latest/dg/lambda-runtimes.html)
- [Deploy Node.js Lambda functions with container images (AWS)](https://docs.aws.amazon.com/lambda/latest/dg/nodejs-image.html)
- [@opentelemetry/instrumentation-aws-lambda (npm)](https://www.npmjs.com/package/@opentelemetry/instrumentation-aws-lambda)
- [cfn-response (npm)](https://www.npmjs.com/package/cfn-response)
- [Invoke (AWS Lambda API Reference)](https://docs.aws.amazon.com/lambda/latest/api/API_Invoke.html)
- [aws/agentcore-cli issue 2995](https://github.com/aws/agentcore-cli/issues/2995)
- [aws-amplify/amplify-cli issue 15018](https://github.com/aws-amplify/amplify-cli/issues/15018)
- [open-telemetry/opentelemetry-js-contrib issue 3314](https://github.com/open-telemetry/opentelemetry-js-contrib/issues/3314)
