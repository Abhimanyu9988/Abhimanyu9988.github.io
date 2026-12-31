# Credential refresh in the AWS SDKs: what an app on an ECS task role sees when the credentials endpoint fails

Working title options (ChatGPT decides the final title after the lab, from what the runs measured):
1. Upgraded boto3 and JS v3 SDKs Ride Out ECS Task Role Credential Failures: Splunk APM Shows Them
2. After the boto3 and JS v3 Upgrade, ECS Credential Failures Show Up in Splunk APM
3. boto3 and AWS SDK for JavaScript v3 Ride Out Container Credential Failures; Splunk APM Sees Them

"Ride out" means the upgraded SDKs only (boto3 1.45.11, JavaScript 3.1200.0), on cached credentials, before they expire;
boto3 1.44.23 fails calls minutes before expiry. The span in Splunk APM comes from a small log hook the reader adds
(`app/otelhook.py`, `app/otelhook.mjs`), not from automatic instrumentation.

On 14 Dec 2026 every AWS SDK changed how it refreshes temporary credentials, with no setting: a recoverable refresh
failure is logged and the SDK keeps signing with its cached credentials until they expire
([AWS SDKs and Tools Reference Guide](https://docs.aws.amazon.com/sdkref/latest/guide/feature-credential-refresh.html)).
This lab measures what that means for an app whose credentials come from the container credentials endpoint
(`AWS_CONTAINER_CREDENTIALS_FULL_URI`), the provider an Amazon ECS task role uses, for boto3 and the AWS SDK for
JavaScript v3, just before and just after the change.

## What runs

- EKS 1.34 with one t3.large node (`main.tf`, as in the S3 request-header lab), namespace `credlab`.
- `k8s/05-moto.yaml`: moto 5.2.7 as the SQS endpoint. moto checks neither signatures nor expiry, so the stand-in shows
  what the SDK does on the client side, not what AWS answers.
- `k8s/20-pod.yaml`: one pod per client. The `cred` sidecar (`credsrv.py`) serves one set of credentials on
  127.0.0.1:8099 that expire 720 s after it starts and answers HTTP 500 from second 60. The `app` container installs its SDK
  (`install.sh`) and sends one SQS message every 10 s (`client.py`, `client.mjs`), printing every call, every warning the
  SDK logs, and the sidecar prints every request it gets.
- Clients: boto3 and botocore 1.44.23 (`py-old`) and 1.45.11 (`py-new`); AWS SDK for JavaScript v3 3.1189.0 with every
  package as published before 11 Dec 2026 (`js-old`, `npm --before`) and 3.1200.0 (`js-new`).

## Steps

1. `reproduce.sh`: the four clients through the outage, runs r1 and r2 at once, calls until second 690 (30 s before the
   credentials expire). Each sidecar starts its clock only once its app has installed and moto answers, and every call
   before the outage must answer. Per client and run: `version_ok` (the VERSION line against the intended versions),
   `first_error_before_expiry_s`, `app_errors` (calls failed for credentials; other failures are counted apart),
   `cred_calls`, `refresh_warn` (every WARNING of the `botocore.credentials` logger; every warn line the JavaScript SDK
   writes to the client logger or `console.warn`), `first_warn_before_expiry_s`, with each distinct warning printed.
   On EKS it also starts the report-only part: the same four clients with real 15-minute credentials from
   `sts:AssumeRole` on the `hero-lab-<lab>-cred` role, endpoint down from second 60 to 960, real STS GetCallerIdentity
   calls until second 1140.
2. `fix.sh`: the two new SDKs again, same outage and window, with `otelhook.py` / `otelhook.mjs`, which turn every SDK
   warning into an OpenTelemetry error span `aws.credentials.refresh_failed` sent straight to Splunk Observability
   Cloud. During the run the first span of each client is looked up in Splunk APM every 10 s (`signal_visible_s`); after
   it every span is read back by trace ID (`fix_app_errors`, `fix_spans`, `fix_match`). Then the real-credentials report.
3. `check.sh` (free, GitHub runner, Docker): the same images and scripts, all runs at once, no Splunk token.

## What a local run printed before the free check (31 Dec 2026, one run, the same scripts)

- boto3 1.44.23: `Refreshing temporary credentials failed during advisory refresh period.` from second 64, then
  `... mandatory refresh period.` and `CredentialRetrievalError: Error when retrieving credentials from container-role:
  Error retrieving metadata: Received non 200 response 500 from container metadata` on every call from second 121.
- boto3 1.45.11: no failed call; `Credential refresh failed: Error when retrieving credentials from container-role: ...
  The SDK will continue using cached credentials. A refresh of these credentials will be attempted again after 87
  seconds.` at second 424, then again after each backoff.
- JavaScript 3.1200.0: no failed call; `Credential refresh failed: Server responded with status: 500. The SDK will
  continue using cached credentials. A refresh of these credentials will be attempted again after 101 seconds.` (to
  `console.warn`, as no logger was passed then) at second 424.
- JavaScript 3.1189.0: no failed call and no warning; it called the endpoint on every request from second 420.

The lab's own runs decide; these lines only show what the counts are made of.

## Try it yourself

```python
import logging
logging.basicConfig(level=logging.WARNING)   # boto3 1.45 and later log the failed refresh on botocore.credentials
```

For the AWS SDK for JavaScript v3, pass a `logger` to the client: its `warn` gets the same message (without one, the
SDK writes it to `console.warn`). The hooks in `app/otelhook.py` and `app/otelhook.mjs` start one span per warning and
set its status to ERROR.

## What isn't tested

The app runs as pods on EKS, not as an ECS task; the endpoint is a stand-in for the ECS agent's. Credentials live 12
minutes (15 in the real part), so the new SDKs' 5-minute refresh window applies; real ECS task credentials live longer,
and the windows of 15 and 60 minutes are not waited for. Java, Go, .NET and the AWS CLI are not run. A refused
connection, as opposed to HTTP 500, is not run.
