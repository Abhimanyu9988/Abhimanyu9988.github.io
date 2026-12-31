---
title: "AWS SDK Credential Refresh Warnings in Splunk APM: boto3 and JavaScript v3"
description: "In the same credentials endpoint outage, boto3 1.44.23 failed calls from 598 s before expiry, while boto3 1.45.11 and the JavaScript SDK v3 3.1200.0 kept working and logged a warning. A logging hook turns that warning into a span in Splunk APM."
image: /assets/posts/aws-sdk-credential-refresh-warnings-in-splunk-apm-boto3-and/cover.png
image_alt: "Terminal output comparing the same credential outage: old boto3 1.44.23 fails 57 of 63 calls, while boto3 1.45.11 fails none."
tags: ["aws", "ecs", "opentelemetry", "splunk"]
channels: []
lab: labs/aws-sdk-credential-refresh-warnings-in-splunk-apm-boto3-and
linkedin: "boto3 1.45 kept every call working in a credential outage.\nboto3 1.44.23 failed them from 598 s before expiry.\n\nSince 14 Dec 2026 the AWS SDKs keep signing with cached credentials when a refresh fails, and log a warning instead of failing your call.\n\nI tested the container credentials endpoint an ECS task role uses, with a stand-in returning HTTP 500 from second 60 and credentials expiring at second 720. Two runs, an SQS call every 10 s:\n→ boto3 1.44.23: 57 of 63 calls failed with CredentialRetrievalError.\n→ boto3 1.45.11 and AWS SDK for JavaScript v3 3.1200.0: 0 failed, one \"Credential refresh failed ... The SDK will continue using cached credentials.\" warning per retry.\n→ With real STS credentials, the new SDKs' first error was ExpiredToken, right after expiry.\n\nSo if your alarms count application errors, the early signal is now that log line.\n\nThe fix I used: a logging handler on botocore.credentials that turns each warning into an OpenTelemetry error span, aws.credentials.refresh_failed. Splunk APM had a span for every warning, the first readable about two minutes after it was made.\n\nTakeaways:\n→ Watch the SDK's refresh warning, not only exceptions.\n→ For JavaScript, pass a logger to the client to catch the warning.\n\nI reproduced it in a throwaway AWS account, and the post has every step:\n{LINKS}\n\nWhere does your team look first when AWS credentials go wrong?\n\nI work at Splunk, part of Cisco. Views are my own.\n\n#AWS #OpenTelemetry #Splunk #showmerit"
replies: []
---
![Terminal output comparing the same credential outage: old boto3 1.44.23 fails 57 of 63 calls, while boto3 1.45.11 fails none.](https://abhimanyu9988.github.io/assets/posts/aws-sdk-credential-refresh-warnings-in-splunk-apm-boto3-and/cover.png)

Since 14 December 2026, the AWS SDKs keep your calls working when their credential source has a bad moment. If the container credentials endpoint (the one an Amazon ECS task role uses) stops answering, boto3 1.45 and the AWS SDK for JavaScript v3 from 3.1190.0 keep signing with the credentials they already cached and write a warning to the log. AWS calls this static stability.

Good news for your app, and a small to-do for your alarms: if they watch application errors, the early signal is now that warning. I put old and new SDKs through the same outage and turned the warning into an error span in Splunk APM with a few lines of OpenTelemetry.

How I ran it: the apps ran as pods on EKS, not as ECS tasks. A sidecar on 127.0.0.1 stood in for the ECS credentials endpoint, reached the same way (`AWS_CONTAINER_CREDENTIALS_FULL_URI`), and moto, an AWS stand-in, played SQS. moto doesn't check expiry, so a report-only run used real 15-minute credentials from `sts:AssumeRole` and real STS calls.

**TL;DR**
- Same outage, four SDKs: boto3 1.44.23 failed calls from 598 s before the credentials expired. boto3 1.45.11 and JavaScript 3.1200.0 failed none and logged "Credential refresh failed ... The SDK will continue using cached credentials."
- With real credentials, the new SDKs' first error was `ExpiredToken` from STS, right after expiry.
- A logging hook turned every warning into an `aws.credentials.refresh_failed` span, and Splunk APM returned it about two minutes later.

## What you'll see: old boto3 throws, the new SDKs warn

Each sidecar served one set of credentials that expired at second 720 and answered HTTP 500 from second 60. The app sent one SQS message every 10 seconds, so call times are accurate to about 10 s. Run 1:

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

## Why the new SDKs keep going

Old boto3's log names its two phases: "advisory refresh period" from second 65, then "mandatory refresh period", with a `CredentialRetrievalError` on almost every call from 598 s before expiry. botocore 1.44's mandatory window is 10 minutes, and a failed refresh inside it fails your call.

AWS's page describes the new behaviour: after a recoverable failure the SDK keeps the cached credentials, logs the error and waits a randomized backoff. For credentials that live 20 minutes or less, refresh starts 5 minutes before expiry. The lab matches: both new SDKs warned first 295 s before expiry, then once per backoff, and called the endpoint 9 to 12 times instead of 189.

The old JavaScript SDK surprised me: no failed call before expiry either, but no warning, and the endpoint called on every request from second 421, 135 times. For JavaScript, the upgrade adds the warning and far fewer endpoint calls.

The report-only run with real credentials shows the other end. They expired at second 899. boto3 1.44.23 failed from second 304; boto3 1.45.11 and JavaScript 3.1200.0 worked until second 901 or 902, then got `ExpiredToken` from STS; JavaScript 3.1189.0 got `CredentialsProviderError: Could not load credentials from any providers` at second 901.

![Real credentials: new SDKs work until expiry, then ExpiredToken](https://abhimanyu9988.github.io/assets/posts/aws-sdk-credential-refresh-warnings-in-splunk-apm-boto3-and/step-2.png)

## The fix: make the warning a span

boto3 logs the warning on the `botocore.credentials` logger, so a logging handler can turn each one into an error span. From the lab's `otelhook.py`, after your usual tracer provider and OTLP exporter:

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

For the JavaScript SDK, pass a `logger` to the client (`new SQSClient({ region: "eu-central-1", maxAttempts: 1, logger })`); the warning arrives on its `warn` (without one, on `console.warn`), and the lab's `otelhook.mjs` makes the same span.

With the hook, both new SDKs again failed no call, and Splunk APM held one error span for every warning, in both runs:

```text
  py-new-fix-r1: first span 45d0dfe708f91faca8a9c092760152e0 readable in Splunk APM 123s after it was made
  js-new-fix-r1: first span 1e887e574bae0f690194b03ee34e2b26 readable in Splunk APM 121s after it was made
...
js-new-fix-r1: ... 4 warnings logged, 4 spans made, 4 found in Splunk APM
  trace 1e887e574bae0f690194b03ee34e2b26 (second 424): 1 error spans named aws.credentials.refresh_failed, otel.status_code ERROR
```

The first span was readable 121 to 127 s after it was made (read every 10 s): an error on one operation name you can filter on in Splunk APM, minutes before the credentials run out.

![fix.sh: every warning found as an error span in Splunk APM](https://abhimanyu9988.github.io/assets/posts/aws-sdk-credential-refresh-warnings-in-splunk-apm-boto3-and/step-3.png)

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

In my run, `reproduce.sh` took 880 s and `fix.sh` 867 s; with the one-node EKS cluster created and destroyed, the whole run took about 40 minutes. Every command is in those short scripts, and the raw output of my run is in the lab's evidence folder.

## What I didn't test

- A real ECS task and the ECS agent's endpoint, or credentials living longer than 15 minutes, where AWS's page gives earlier refresh windows.
- Recovery after the endpoint came back: my sidecar then served the same, already expired, credentials.
- Java, Go, .NET and the AWS CLI, a refused connection instead of HTTP 500, and a Splunk detector on the span.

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
