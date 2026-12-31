---
title: "AWS SDK Credential Refresh Warnings in Splunk APM: boto3 and JavaScript v3"
description: "In the same credentials endpoint outage (HTTP 500), boto3 1.44.23 failed calls from 598 s before expiry, while boto3 1.45.11 and the JavaScript SDK v3 3.1200.0 kept working and logged a warning. A logging hook turns that warning into a span in Splunk APM."
image: /assets/posts/aws-sdk-credential-refresh-warnings-in-splunk-apm-boto3-and/cover.png
image_alt: "Terminal output: during a credentials endpoint outage, old boto3 fails 57 calls, while the new SDK fails none, logs a refresh warning, and an error span appears in Splunk APM."
tags: ["aws", "ecs", "opentelemetry", "splunk"]
channels: []
lab: labs/aws-sdk-credential-refresh-warnings-in-splunk-apm-boto3-and
linkedin: "boto3 1.45.11 kept every call going in a credential outage.\nboto3 1.44.23 failed them from 598 s before expiry.\n\nAWS's credential refresh page says that from boto3 1.45.0 and the JavaScript SDK v3 3.1190.0, a failed refresh keeps the cached credentials and logs a warning instead of failing your call.\n\nI tested the container credentials endpoint an ECS task role uses, with a stand-in returning HTTP 500 from second 60 and credentials expiring at second 720. Two runs, an SQS call every 10 s:\n→ boto3 1.44.23: 57 of 63 calls failed with CredentialRetrievalError.\n→ boto3 1.45.11 and JavaScript v3 3.1200.0: 0 failed, one \"Credential refresh failed ... The SDK will continue using cached credentials.\" warning per retry.\n→ With real STS credentials, the new SDKs' first error was ExpiredToken, right after expiry.\n\nIf your alarms count app errors, the early signal is now that log line.\n\nThe fix I used: a logging handler on botocore.credentials that turns each warning into an OpenTelemetry error span, aws.credentials.refresh_failed. Splunk APM had a span for every warning, the first readable 121 to 127 s after it was made.\n\nTakeaways:\n→ Watch the SDK's refresh warning, not only exceptions.\n→ For JavaScript, pass a logger to the client to catch the warning.\n\nI reproduced it in a throwaway AWS account, and the post has every step:\n{LINKS}\n\nWhere does your team look first when AWS credentials go wrong?\n\nI work at Splunk, part of Cisco. Views are my own.\n\n#AWS #OpenTelemetry #Splunk #showmerit"
replies: []
---
![Terminal output: during a credentials endpoint outage, old boto3 fails 57 calls, while the new SDK fails none, logs a refresh warning, and an error span appears in Splunk APM.](https://abhimanyu9988.github.io/assets/posts/aws-sdk-credential-refresh-warnings-in-splunk-apm-boto3-and/cover.png)

In my lab, when the container credentials endpoint (the one an Amazon ECS task role uses) started failing, boto3 1.45.11 and the AWS SDK for JavaScript v3 3.1200.0 kept signing with the credentials they had cached and wrote a warning to the log. [AWS's credential refresh page](https://docs.aws.amazon.com/sdkref/latest/guide/feature-credential-refresh.html) calls this static stability and lists the first releases with it: boto3 1.45.0 and JavaScript v3 3.1190.0.

Good news for your app, and a small to-do for alarms that watch application errors: the early signal is now that warning. I turned it into an error span in Splunk APM with a few lines of OpenTelemetry.

How I ran it: pods on EKS, not ECS tasks. A sidecar on 127.0.0.1 stood in for the ECS credentials endpoint, reached the same way (`AWS_CONTAINER_CREDENTIALS_FULL_URI`), and moto played SQS. moto doesn't check expiry, so a report-only run used real 15-minute `sts:AssumeRole` credentials against real STS.

**TL;DR**
- Same outage (HTTP 500), two SDKs, old and new versions: boto3 1.44.23 failed calls from 598 s before the credentials expired. boto3 1.45.11 and JavaScript 3.1200.0 failed none and logged "Credential refresh failed ... The SDK will continue using cached credentials."
- With real credentials, the new SDKs' first error was `ExpiredToken` from STS, right after expiry.
- A logging hook turns each warning into an `aws.credentials.refresh_failed` span in Splunk APM.

## What you'll see: old boto3 throws, the new SDKs warn

Each sidecar served credentials expiring at second 720 and answered HTTP 500 from second 60. The app sent an SQS message every 10 s, so call times are accurate to about 10 s. Run 1:

```text
py-old-r1: boto3=1.44.23 botocore=1.44.23 ... 63 calls, 6 ok, 57 failed for credentials (first at second 122, 598s before expiry)
  first failed call: CALL t=122 err=CredentialRetrievalError code=- msg=Error when retrieving credentials from container-role: ...
py-new-r1: boto3=1.45.11 botocore=1.45.11 ... 63 calls, 63 ok, 0 failed for credentials
  first warning, raw: LOG t=425 WARNING botocore.credentials: Credential refresh failed: Error when retrieving credentials from container-role: ...
js-old-r1: client-sqs=3.1189.0 core=3.981.4 ... 63 calls, 63 ok, 0 failed for credentials
  0 warnings in the outage
js-new-r1: client-sqs=3.1200.0 core=3.982.5 ... 63 calls, 63 ok, 0 failed for credentials
  first warning, raw: LOG t=425 WARN client-logger: Credential refresh failed: Server responded with status: 500. The SDK will continue using cached credentials. ...
```

Run 2 gave the same picture:

| SDK | Calls failed in the outage | First failure | Warnings (runs 1, 2) | Endpoint requests (runs 1, 2) |
|---|---|---|---|---|
| boto3 1.44.23 | 57 of 63 | 598 s before expiry | 63, 63 | 189, 189 |
| boto3 1.45.11 | 0 | none | 4, 3 | 12, 9 |
| JavaScript v3 3.1189.0 | 0 | none | 0, 0 | 135, 135 |
| JavaScript v3 3.1200.0 | 0 | none | 3, 3 | 12, 12 |

![Run 1: old boto3 fails 57 calls, new boto3 fails none](https://abhimanyu9988.github.io/assets/posts/aws-sdk-credential-refresh-warnings-in-splunk-apm-boto3-and/step-1.png)

![JavaScript 3.1200.0 keeps going and logs the warning](https://abhimanyu9988.github.io/assets/posts/aws-sdk-credential-refresh-warnings-in-splunk-apm-boto3-and/step-2.png)

## Why the new SDKs keep going

Old boto3's log names its two phases: "advisory refresh period" from second 65, then "mandatory refresh period", with a `CredentialRetrievalError` on almost every call from 598 s before expiry. That matches the 10-minute mandatory window in [botocore 1.44.23's credentials.py](https://github.com/boto/botocore/blob/1.44.23/botocore/credentials.py).

[AWS's page](https://docs.aws.amazon.com/sdkref/latest/guide/feature-credential-refresh.html) describes the new behaviour: keep the cached credentials, log the error, wait a randomized backoff, and start refreshing 5 minutes before expiry for credentials that live 20 minutes or less. Both new SDKs warned first 295 s before expiry, then once per backoff, calling the endpoint 9 to 12 times instead of 189.

The old JavaScript SDK surprised me: no failed call before expiry either, but no warning, and an endpoint request on every call from second 421, 135 in all. For JavaScript, the upgrade adds the warning and far fewer requests.

With real credentials (report only, expiry at second 899), boto3 1.44.23 failed from second 304; boto3 1.45.11 and JavaScript 3.1200.0 worked until second 901 or 902, then got `ExpiredToken` from STS; JavaScript 3.1189.0 got `CredentialsProviderError: Could not load credentials from any providers` at second 901.

One trade-off to plan for: the warning comes only when a refresh is due. Here the endpoint failed at second 60 and the first warning came at second 425. With longer-lived credentials, AWS's page puts the refresh window 15 or 60 minutes before expiry, so the gap can be longer.

## The fix: make the warning a span

boto3 logs the warning on the `botocore.credentials` logger, so a logging handler can turn it into an error span. From the lab's `otelhook.py`, after your usual tracer provider and OTLP exporter:

```python
class Spans(logging.Handler):
    def emit(self, r):
        msg = r.getMessage()
        if r.levelno < logging.WARNING:
            return
        with tracer.start_as_current_span("aws.credentials.refresh_failed") as s:
            s.set_attribute("aws.credentials.message", msg[:300])
            s.set_status(Status(StatusCode.ERROR, "credential refresh failed"))

logging.getLogger("botocore.credentials").addHandler(Spans())
```

This hook spans every warning on that logger; in these runs all of them were refresh failures. If other warnings show up in your service, also check that the message starts with "Credential refresh failed".

For JavaScript, pass a `logger` to the client; its `warn` gets the message (without one, `console.warn` does), and the lab's `otelhook.mjs` makes the span:

```javascript
const client = new SQSClient({ region: "eu-central-1", maxAttempts: 1, logger });
// in otelhook.mjs, for each warning msg:
const s = tracer.startSpan("aws.credentials.refresh_failed");
s.setAttribute("aws.credentials.message", msg.slice(0, 300));
s.setStatus({ code: SpanStatusCode.ERROR, message: "credential refresh failed" });
s.end();
```

With the hooks, both new SDKs again failed no call, and Splunk APM held one error span per warning, in both runs:

```text
  py-new-fix-r1: first span 45d0dfe708f91faca8a9c092760152e0 readable in Splunk APM 123s after it was made
  js-new-fix-r1: first span 1e887e574bae0f690194b03ee34e2b26 readable in Splunk APM 121s after it was made
...
js-new-fix-r1: ... 4 warnings logged, 4 spans made, 4 found in Splunk APM
  trace 1e887e574bae0f690194b03ee34e2b26 (second 424): 1 error spans named aws.credentials.refresh_failed, otel.status_code ERROR
```

The first span was readable 121 to 127 s after it was made (read every 10 s): one error operation to filter on in Splunk APM, minutes before expiry.

![Warnings found as error spans in Splunk APM](https://abhimanyu9988.github.io/assets/posts/aws-sdk-credential-refresh-warnings-in-splunk-apm-boto3-and/step-3.png)

## Try it yourself

```bash
git clone https://github.com/Abhimanyu9988/Abhimanyu9988.github.io.git
cd Abhimanyu9988.github.io/labs/aws-sdk-credential-refresh-warnings-in-splunk-apm-boto3-and
./check.sh       # free first: the same images and scripts in Docker, no Splunk token
export SPLUNK_REALM=us1 SPLUNK_ACCESS_TOKEN=... SPLUNK_API_TOKEN=...
export LAB_NAME=cred-refresh AWS_REGION=eu-central-1
terraform init && terraform apply -var lab_name=$LAB_NAME
./reproduce.sh   # four SDKs through the outage, runs 1 and 2 at once
./fix.sh         # the new SDKs with the hook, spans read back from Splunk APM
./cleanup.sh && terraform destroy -var lab_name=$LAB_NAME
```

`reproduce.sh` took 880 s and `fix.sh` 867 s; with the one-node EKS cluster built and destroyed, about 40 minutes. Every command is in those short scripts, and my run's raw output is in the lab's evidence folder.

## What I didn't test

- A real ECS task and agent endpoint, or credentials living longer than 15 minutes.
- Recovery: once back, my sidecar served the same expired credentials.
- Other boto3 and JavaScript versions; Java, Go, .NET and the AWS CLI; a refused connection instead of HTTP 500; a Splunk detector on the span.

## Every file in this lab

Everything above runs from these files. Open any of them to copy it, or clone the repo as shown:

- [`README.md`](https://github.com/Abhimanyu9988/Abhimanyu9988.github.io/blob/main/labs/aws-sdk-credential-refresh-warnings-in-splunk-apm-boto3-and/README.md)
- [`check.sh`](https://github.com/Abhimanyu9988/Abhimanyu9988.github.io/blob/main/labs/aws-sdk-credential-refresh-warnings-in-splunk-apm-boto3-and/check.sh)
- [`cleanup.sh`](https://github.com/Abhimanyu9988/Abhimanyu9988.github.io/blob/main/labs/aws-sdk-credential-refresh-warnings-in-splunk-apm-boto3-and/cleanup.sh)
- [`fix.sh`](https://github.com/Abhimanyu9988/Abhimanyu9988.github.io/blob/main/labs/aws-sdk-credential-refresh-warnings-in-splunk-apm-boto3-and/fix.sh)
- [`k8s/05-moto.yaml`](https://github.com/Abhimanyu9988/Abhimanyu9988.github.io/blob/main/labs/aws-sdk-credential-refresh-warnings-in-splunk-apm-boto3-and/k8s/05-moto.yaml)
- [`k8s/10-app.yaml`](https://github.com/Abhimanyu9988/Abhimanyu9988.github.io/blob/main/labs/aws-sdk-credential-refresh-warnings-in-splunk-apm-boto3-and/k8s/10-app.yaml)
- [`k8s/11-sidecar.yaml`](https://github.com/Abhimanyu9988/Abhimanyu9988.github.io/blob/main/labs/aws-sdk-credential-refresh-warnings-in-splunk-apm-boto3-and/k8s/11-sidecar.yaml)
- [`k8s/12-hook.yaml`](https://github.com/Abhimanyu9988/Abhimanyu9988.github.io/blob/main/labs/aws-sdk-credential-refresh-warnings-in-splunk-apm-boto3-and/k8s/12-hook.yaml)
- [`k8s/20-pod.yaml`](https://github.com/Abhimanyu9988/Abhimanyu9988.github.io/blob/main/labs/aws-sdk-credential-refresh-warnings-in-splunk-apm-boto3-and/k8s/20-pod.yaml)
- [`lib.sh`](https://github.com/Abhimanyu9988/Abhimanyu9988.github.io/blob/main/labs/aws-sdk-credential-refresh-warnings-in-splunk-apm-boto3-and/lib.sh)
- [`main.tf`](https://github.com/Abhimanyu9988/Abhimanyu9988.github.io/blob/main/labs/aws-sdk-credential-refresh-warnings-in-splunk-apm-boto3-and/main.tf)
- [`providers.tf`](https://github.com/Abhimanyu9988/Abhimanyu9988.github.io/blob/main/labs/aws-sdk-credential-refresh-warnings-in-splunk-apm-boto3-and/providers.tf)
- [`reproduce.sh`](https://github.com/Abhimanyu9988/Abhimanyu9988.github.io/blob/main/labs/aws-sdk-credential-refresh-warnings-in-splunk-apm-boto3-and/reproduce.sh)
- [`splunk.sh`](https://github.com/Abhimanyu9988/Abhimanyu9988.github.io/blob/main/labs/aws-sdk-credential-refresh-warnings-in-splunk-apm-boto3-and/splunk.sh)
- [`evidence/`](https://github.com/Abhimanyu9988/Abhimanyu9988.github.io/tree/main/labs/aws-sdk-credential-refresh-warnings-in-splunk-apm-boto3-and/evidence): the raw output of my run

## Sources

- [Credential refresh behavior (AWS SDKs and Tools Reference Guide)](https://docs.aws.amazon.com/sdkref/latest/guide/feature-credential-refresh.html)
- [Container credential provider (AWS SDKs and Tools Reference Guide)](https://docs.aws.amazon.com/sdkref/latest/guide/feature-container-credentials.html)
- [IAM roles for Amazon ECS tasks (Amazon ECS Developer Guide)](https://docs.aws.amazon.com/AmazonECS/latest/developerguide/task-iam-roles.html)
- [Improving credential refresh resilience in AWS SDKs and tools (AWS Developer Tools Blog)](https://aws.amazon.com/blogs/developer/improving-credential-refresh-resilience-in-aws-sdks-and-tools/)
- [botocore 1.44.23 credentials.py](https://github.com/boto/botocore/blob/1.44.23/botocore/credentials.py)

Disclosure: I work at Splunk, part of Cisco. This is my personal blog; the post isn't sponsored or reviewed by my employer.

---
_I reproduced this in a disposable AWS lab. The lab code and raw output are in the repo. Drafted with AI assistance and reviewed by me._
