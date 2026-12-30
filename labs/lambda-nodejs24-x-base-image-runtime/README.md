# How to move Lambda from Node.js 22 to nodejs24.x and keep handlers answering and OpenTelemetry traces in Splunk APM

Node.js 22 end of support: one async rewrite that answers on nodejs22.x, 24.x and 26.x, and one NODE_OPTIONS line
(`--import register.mjs`, the OpenTelemetry ESM loader hook) that gives one span per invocation in Splunk APM on every runtime.

In early December 2026 AWS Health sent "[Action Required] AWS Lambda end of support for Node.js 22" to accounts with `nodejs22.x`
functions (quoted in public issues such as [aws/agentcore-cli 2995](https://github.com/aws/agentcore-cli/issues/2995)). The runtime is deprecated on 30 May 2027,
new functions are blocked from 29 Jul 2027 and updates from 31 Aug 2027
([Lambda runtimes](https://docs.aws.amazon.com/lambda/latest/dg/lambda-runtimes.html)). Lambda's handler page says
"Callback-based function handlers are only supported up to Node.js 22"
([Node.js handler](https://docs.aws.amazon.com/lambda/latest/dg/nodejs-handler.html)). This lab shows what four handler
styles actually return on `nodejs24.x` and `nodejs26.x`, what `nodejs22.x` warns about first, the rewrite that answers on
all three, and what happens to an OpenTelemetry span per invocation in Splunk Observability Cloud.

**Where the functions run.** Every function runs on AWS's own Lambda base image for its runtime,
`public.ecr.aws/lambda/nodejs:22`, `:24` and `:26` (newest on 30 Dec 2026: Node.js 22.24.0, 24.24.0, 26.15.1), which
carries the Lambda Node.js runtime and the Runtime Interface Emulator
([testing images](https://docs.aws.amazon.com/lambda/latest/dg/nodejs-image.html)). One function per pod, invoked once on
port 8080, so each call is a cold start. No Lambda function is created in an AWS account, so cold start times, billing and
CloudWatch metrics are not measured here.

## The handlers (`k8s/10-fn.yaml`)

| Handler | Code |
|---|---|
| async (control) | `exports.handler = async (event) => ({ statusCode: 200, ... })` |
| callback | `(event, context, callback) => { callback(null, {...}) }` |
| async3 | `async (event, context, callback) => ({...})`: async, with an unused callback parameter |
| done | `(event, context) => { context.done(null, {...}) }`: `cfn-response` 1.0.1's `send()` ends with `context.done()` ([npm](https://www.npmjs.com/package/cfn-response)) |

`fixed.js` has the same four as `async (event, context) => ({...})`.

## What runs

- EKS 1.34 with one t3.large node (public subnets, no NAT), as in the S3 request-header lab this one is built from.
- `reproduce.sh`: the four handlers on each runtime, runs 1 and 2 (fresh functions each run): the answer, coded 0 the
  handler's own 200 answer, 1 `Runtime.CallbackHandlerDeprecated`, 2 `context.done is not a function`, 3 other, and the
  callback deprecation warnings in the function's log. A 5-second handler with a 3-second timeout on `nodejs24.x` for
  Lambda's `Task timed out after 3.00 seconds`. Then the async handler with OpenTelemetry loaded the usual way,
  `NODE_OPTIONS=--require /var/task/otel.js` (`@opentelemetry/instrumentation-aws-lambda` 0.79.0, OpenTelemetry JS SDK
  3.2.0), on each runtime, twice; each call carries its own trace ID in `event.headers.traceparent`, and the function's
  span is read back from Splunk APM by that trace ID.
- `fix.sh`: the rewritten handlers on all three runtimes, twice. Then OpenTelemetry with the ESM loader hook added,
  `NODE_OPTIONS=--import /var/task/register.mjs --require /var/task/otel.js`, where `register.mjs` is

  ```js
  import { register } from 'node:module';
  register('@opentelemetry/instrumentation/hook.mjs', import.meta.url);
  ```

  and each invocation's span is read back from Splunk APM with its `process.runtime.version` and `faas.coldstart`.
- `check.sh` runs the same images, handlers and install step as Docker containers on a GitHub runner, for free, before AWS.

## Run it yourself

Free, on any machine with Docker: `bash check.sh` runs the same base images, handlers and install step as containers,
both runs, and prints what each handler answers on each runtime (spans go to the function's log there, not to Splunk).

On AWS: the lab runner adds the variables `region`, `lab_name` and `permissions_boundary`; declare them yourself (`permissions_boundary = null` in your own account).
`terraform init && terraform apply`, export `AWS_REGION`, `LAB_NAME`, `SPLUNK_REALM`, `SPLUNK_ACCESS_TOKEN` (ingest)
and `SPLUNK_API_TOKEN` (API read), then `bash reproduce.sh`, `bash fix.sh`, `bash cleanup.sh` and `terraform destroy`.

One handler by hand, after `bash check.sh` has written the function code to `c/fn`: `docker run -p 9000:8080 -v $PWD/c/fn:/var/task public.ecr.aws/lambda/nodejs:24 index.callbackHandler`,
then `curl -XPOST -d '{}' localhost:9000/2015-03-31/functions/function/invocations`.

## Not tested

Real Lambda functions in an account, warm invocations, Lambda Managed Instances, the OpenTelemetry Lambda layers and the
Splunk Lambda layer, bundled (esbuild) handlers, ES module (`.mjs`) handlers, and runtime builds older than 30 Dec 2026.
