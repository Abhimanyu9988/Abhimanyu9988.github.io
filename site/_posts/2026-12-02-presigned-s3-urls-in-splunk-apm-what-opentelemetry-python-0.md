---
title: "Presigned S3 URLs in Splunk APM: What OpenTelemetry Python 0.66b3 Redacts"
description: "On EKS, a zero-code Flask service under gunicorn on OpenTelemetry Python 0.66b3 sent REDACTED for X-Amz-Signature, X-Amz-Credential and X-Amz-Security-Token in every URL attribute Splunk APM held, where 0.66b2 sent them in clear; a request that fails to connect still records the signed URL in its ex"
image: /assets/posts/presigned-s3-urls-in-splunk-apm-what-opentelemetry-python-0/cover.png
image_alt: "Cover: Presigned S3 URLs in Splunk APM: What OpenTelemetry Python 0.66b3 Redacts"
tags: ["opentelemetry", "splunk", "python", "aws"]
channels: []
lab: labs/presigned-s3-urls-in-splunk-apm-what-opentelemetry-python-0
linkedin: "My traces held a presigned S3 URL.\nSignature, key ID and session token, in clear.\n\nOpenTelemetry Python contrib 0.66b3 redacts X-Amz-Signature, X-Amz-Credential and X-Amz-Security-Token in client URLs and in gunicorn's request target.\n\nI ran the same downloads through a zero-code Flask service under gunicorn on EKS, on 0.66b2 and on 0.66b3, and read every trace back from Splunk APM by trace ID.\n\nWhat I saw:\n→ 0.66b2: all three values in url.full on the requests span, and in url.query and http.target on the server span, in all 10 download traces.\n→ 0.66b3: REDACTED in all four attributes of all 10 traces, and no field of any span held a value.\n→ The bucket, object key, X-Amz-Date and X-Amz-Expires stayed readable for debugging.\n\nThe fix is a pin, every OpenTelemetry package on one release:\nopentelemetry-api==1.45.3\nopentelemetry-sdk==1.45.3\nopentelemetry-util-http==0.66b3\nopentelemetry-instrumentation-requests==0.66b3\nopentelemetry-instrumentation-wsgi==0.66b3\nThen check pip inside the running pod, not the requirements file.\n\nPlan for two things:\n→ Spans stored before the upgrade keep their values.\n→ A request that fails to connect still records the signed URL in its exception event.\n\nI reproduced it in a throwaway AWS account. The post has every step:\n{LINKS}\n\nDo you scan your traces for signed URLs?\n\nI work at Splunk, part of Cisco. Views are my own.\n\n#OpenTelemetry #Splunk #Python #showmerit"
replies: []
---
![Cover: Presigned S3 URLs in Splunk APM: What OpenTelemetry Python 0.66b3 Redacts](https://abhimanyu9988.github.io/assets/posts/presigned-s3-urls-in-splunk-apm-what-opentelemetry-python-0/cover.png)

OpenTelemetry Python contrib 0.66b3 keeps the secret parts of an S3 presigned URL out of the URL attributes Splunk APM stores. I ran the same downloads through a zero-code Flask service on 0.66b2 and on 0.66b3 and read every trace back from Splunk APM: on 0.66b3, `X-Amz-Signature`, `X-Amz-Credential` and `X-Amz-Security-Token` read `REDACTED` in all four URL attributes of every download, while the bucket, the object key, `X-Amz-Date` and `X-Amz-Expires` stayed readable for debugging.

A presigned URL carries its authorization in the query string. Fetched with `requests` under `opentelemetry-instrument`, it becomes the client span's `url.full`; served by gunicorn, it becomes the server span's `url.query` and `http.target`.

**TL;DR**
- 0.66b2: in all 10 download traces, the client span's `url.full` held all three in clear, and the server span's `url.query` and `http.target` held them too.
- 0.66b3: all 10 download traces read `REDACTED` for all three, and no field of any span held one.
- Plan for two things: spans stored before the upgrade keep their values, and a request that fails to connect still records the signed URL in its exception event.

## What Splunk APM stores on 0.66b2: the signature in url.full and url.query

The lab runs on EKS 1.34 with the Splunk OTel Collector chart 0.163.1. One Flask 3.1.3 service runs under gunicorn 23.0.0, started by `opentelemetry-instrument` with the instrumentations `opentelemetry-bootstrap` lists for it. boto3 1.44.17 signs an S3 GET, and a download proxy fetches it with requests 2.34.2, so each download is one trace: the gunicorn server span and the requests client span under it. `OTEL_SEMCONV_STABILITY_OPT_IN=http/dup` writes both the old names (`http.url`, `http.target`) and the stable ones (`url.full`, `url.query`).

No real secret was used: boto3 signed with AWS's documented example key and a made-up session token, so S3 answered 403 to every download in both versions. The evidence masks the example key ID as `<access-key>`.

The first 0.66b2 run, read from Splunk APM by trace ID:

```text
b2-1 in Splunk APM: 5 of 5 download traces, 2.0 spans each; client spans 5, server spans 5; url.full shows signature 5, credential 5, token 5; a value in http.url 5, url.query 5, http.target 5; spans with a value anywhere 10
  url.full    = https://showmerit-presign-lab-receipts.s3.eu-central-1.amazonaws.com/receipts/101.json?X-Amz-Algorithm=AWS4-HMAC-SHA256&X-Amz-Credential=<access-key>%2F20261202%2Feu-central-1%2Fs3%2Faws4_request&X-Amz-Date=20261202T133828Z&X-Amz-Expires=300&X-Amz-SignedHeaders=host&X-Amz-Security-Token=IQoJb3JpZ2luX2VjEXAMPLELABTOKEN&X-Amz-Signature=83c0250bb4fcc66431f79df6f527ed49ce730df86cd8bfb0fb8ff5858dd9
```

The second 0.66b2 run gave the same counts: 10 of 10 spans with a value.

## What 0.66b3 changes: REDACTED on both spans

The only change between runs was the virtualenv. The lab built two from the same pinned lists; the 26 packages that differ are all OpenTelemetry (0.66b2 and 1.45.2 against 0.66b3 and 1.45.3). Each run started a fresh pod and read its versions from pip inside it.

```text
b3-1 in Splunk APM: 5 of 5 download traces, 2.0 spans each; client spans 5, server spans 5; url.full shows signature 0, credential 0, token 0; a value in http.url 0, url.query 0, http.target 0; spans with a value anywhere 0
  url.full    = https://showmerit-presign-lab-receipts.s3.eu-central-1.amazonaws.com/receipts/302.json?X-Amz-Algorithm=AWS4-HMAC-SHA256&X-Amz-Credential=REDACTED&X-Amz-Date=20261202T134233Z&X-Amz-Expires=300&X-Amz-SignedHeaders=host&X-Amz-Security-Token=REDACTED&X-Amz-Signature=REDACTED
  url.query   = X-Amz-Algorithm=AWS4-HMAC-SHA256&X-Amz-Credential=REDACTED&X-Amz-Date=20261202T134233Z&X-Amz-Expires=300&X-Amz-SignedHeaders=host&X-Amz-Security-Token=REDACTED&X-Amz-Signature=REDACTED
```

"Spans with a value anywhere" is a scan of every string Splunk returned for each span: tags, events, logs and status. It read 0 in both 0.66b3 runs, and both 0.66b2 runs read 10. All 5 client and all 5 server spans per 0.66b3 run kept the bucket, key, date and expiry.

Why, from the release notes: `opentelemetry-util-http` 0.66b3 adds the three `X-Amz-*` names to the parameters it redacts from `url.full` and `http.url` (PR 5280), and the WSGI instrumentation now redacts `http.target` and `url.query` (PR 4944). PR 4944 says the old redaction branch was never reached under gunicorn, which sets `RAW_URI`; I ran gunicorn only, so that cause is the PR's explanation, not my test.

## The fix: pin every OpenTelemetry package to one release

These are the lines from the lab's 0.66b3 list that matter here. Keep the API, SDK and exporter on 1.45.3 and every instrumentation on 0.66b3:

```text
opentelemetry-api==1.45.3
opentelemetry-sdk==1.45.3
opentelemetry-exporter-otlp-proto-http==1.45.3
opentelemetry-distro==0.66b3
opentelemetry-util-http==0.66b3
opentelemetry-instrumentation-wsgi==0.66b3
opentelemetry-instrumentation-requests==0.66b3
```

Then check the running container, not the requirements file. The lab printed this for each 0.66b3 pod:

```text
b3-1 packages: opentelemetry-instrumentation-flask==0.66b3 opentelemetry-instrumentation-requests==0.66b3 opentelemetry-instrumentation-wsgi==0.66b3 opentelemetry-sdk==1.45.3 opentelemetry-util-http==0.66b3
```

## Two things to plan for after the upgrade

Spans already stored keep what they were sent with. After the 0.66b3 runs, the lab read the 0.66b2 traces again: still 10 spans with a value in each run. Traces from before your upgrade still hold them until they age out.

A request that fails to connect is the other case. Each run also made one download to an endpoint that refuses the connection. On 0.66b3, `url.full` on that span was redacted, but the error requests raised quotes the path and query, and the span recorded it:

```text
b3-1 failed download: trace in Splunk 1, spans with a value anywhere 1, in GET: logs.0.fields.exception.message; GET: logs.0.fields.exception.stacktrace; GET: tags.exception.message; GET: tags.exception.stacktrace; ...
```

Both 0.66b3 runs showed the same. I didn't test a way to mask those fields, so treat exception events on HTTP client spans as fields that can still carry a signed URL.

![Old 0.66b2 traces still hold values; a failed download still leaks via exception fields](https://abhimanyu9988.github.io/assets/posts/presigned-s3-urls-in-splunk-apm-what-opentelemetry-python-0/step-1.png)

## Try it yourself

```bash
git clone https://github.com/Abhimanyu9988/Abhimanyu9988.github.io
cd Abhimanyu9988.github.io/labs/presigned-s3-urls-in-splunk-apm-what-opentelemetry-python-0
export SPLUNK_REALM=us1 SPLUNK_ACCESS_TOKEN=... SPLUNK_API_TOKEN=...
export LAB_NAME=presign-lab AWS_REGION=eu-central-1
terraform init && terraform apply -var lab_name=presign-lab
./reproduce.sh   # 0.66b2: two runs, read back from Splunk APM
./fix.sh         # 0.66b3: two runs, then the 0.66b2 traces again
./cleanup.sh && terraform destroy -var lab_name=presign-lab
```

`check.sh` runs the same app and downloads in Docker for free first. The raw output of my run is in the lab's evidence folder.

## What I didn't test

- httpx, ASGI and AWS Lambda, which the same release lists: this lab measured the requests client and Flask under gunicorn.
- Other WSGI servers such as uWSGI or waitress.
- Real credentials: the URLs were signed with AWS's example key and a made-up token, and S3 answered 403 every time.

## Every file in this lab

Everything above runs from these files. Open any of them to copy it, or clone the repo as shown:

- [`README.md`](https://github.com/Abhimanyu9988/Abhimanyu9988.github.io/blob/main/labs/presigned-s3-urls-in-splunk-apm-what-opentelemetry-python-0/README.md)
- [`check.sh`](https://github.com/Abhimanyu9988/Abhimanyu9988.github.io/blob/main/labs/presigned-s3-urls-in-splunk-apm-what-opentelemetry-python-0/check.sh)
- [`cleanup.sh`](https://github.com/Abhimanyu9988/Abhimanyu9988.github.io/blob/main/labs/presigned-s3-urls-in-splunk-apm-what-opentelemetry-python-0/cleanup.sh)
- [`fix.sh`](https://github.com/Abhimanyu9988/Abhimanyu9988.github.io/blob/main/labs/presigned-s3-urls-in-splunk-apm-what-opentelemetry-python-0/fix.sh)
- [`k8s/00-build.yaml`](https://github.com/Abhimanyu9988/Abhimanyu9988.github.io/blob/main/labs/presigned-s3-urls-in-splunk-apm-what-opentelemetry-python-0/k8s/00-build.yaml)
- [`k8s/10-app.yaml`](https://github.com/Abhimanyu9988/Abhimanyu9988.github.io/blob/main/labs/presigned-s3-urls-in-splunk-apm-what-opentelemetry-python-0/k8s/10-app.yaml)
- [`k8s/20-load.yaml`](https://github.com/Abhimanyu9988/Abhimanyu9988.github.io/blob/main/labs/presigned-s3-urls-in-splunk-apm-what-opentelemetry-python-0/k8s/20-load.yaml)
- [`lib.sh`](https://github.com/Abhimanyu9988/Abhimanyu9988.github.io/blob/main/labs/presigned-s3-urls-in-splunk-apm-what-opentelemetry-python-0/lib.sh)
- [`main.tf`](https://github.com/Abhimanyu9988/Abhimanyu9988.github.io/blob/main/labs/presigned-s3-urls-in-splunk-apm-what-opentelemetry-python-0/main.tf)
- [`providers.tf`](https://github.com/Abhimanyu9988/Abhimanyu9988.github.io/blob/main/labs/presigned-s3-urls-in-splunk-apm-what-opentelemetry-python-0/providers.tf)
- [`reproduce.sh`](https://github.com/Abhimanyu9988/Abhimanyu9988.github.io/blob/main/labs/presigned-s3-urls-in-splunk-apm-what-opentelemetry-python-0/reproduce.sh)
- [`splunk.sh`](https://github.com/Abhimanyu9988/Abhimanyu9988.github.io/blob/main/labs/presigned-s3-urls-in-splunk-apm-what-opentelemetry-python-0/splunk.sh)
- [`evidence/`](https://github.com/Abhimanyu9988/Abhimanyu9988.github.io/tree/main/labs/presigned-s3-urls-in-splunk-apm-what-opentelemetry-python-0/evidence): the raw output of my run

## Sources

- [OpenTelemetry Python contrib CHANGELOG, Version 1.45.3/0.66b3](https://github.com/open-telemetry/opentelemetry-python-contrib/blob/main/CHANGELOG.md)
- [util-http: redact AWS SigV4 query parameters (PR 5280)](https://github.com/open-telemetry/opentelemetry-python-contrib/pull/5280)
- [wsgi: redact query parameters in http.target and url.query (PR 4944)](https://github.com/open-telemetry/opentelemetry-python-contrib/pull/4944)
- [Service Still Down After the Dependency Recovered? See the Retry Storm in Splunk](https://showmerit.com/abhimanyu/articles/service-still-down-after-the-dependency-recovered-retry-storm-in-splunk/)

Disclosure: I work at Splunk, part of Cisco. This is my personal blog; the post isn't sponsored or reviewed by my employer.

---
_I reproduced this in a disposable AWS lab. The lab code and raw output are in the repo. Drafted with AI assistance and reviewed by me._
