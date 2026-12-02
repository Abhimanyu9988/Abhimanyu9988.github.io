# What Splunk APM stores for an S3 presigned URL: OpenTelemetry Python 0.66b2 vs 0.66b3

An S3 presigned URL carries its authorization in the query string: `X-Amz-Credential` (the access key ID), `X-Amz-Signature`
and, with temporary credentials, `X-Amz-Security-Token`. OpenTelemetry Python contrib 1.45.3/0.66b3 (1 Dec 2026) adds those three
to the query parameters `opentelemetry-util-http` redacts from `url.full`/`http.url` on client spans (PR 5280), and makes the WSGI
instrumentation redact `http.target` and `url.query` (PR 4944, whose description says the old redaction branch was never reached
under gunicorn, which sets `RAW_URI`). This lab measures what Splunk APM actually holds, span by span, before and after.

## What runs

- EKS 1.34 with one t3.large node (public subnets, no NAT) and the Splunk OTel Collector chart 0.163.1 as the agent, as in the
  retry-storm lab this one is built from.
- One Flask 3.1.3 service, `orders`, under gunicorn 23.0.0 (one sync worker), started by `opentelemetry-instrument`: zero-code,
  no tracing in the app. OTLP/HTTP to the agent on its node. `OTEL_SEMCONV_STABILITY_OPT_IN=http/dup`, so the instrumentations
  write the old attributes (`http.url`, `http.target`) and the stable ones (`url.full`, `url.query`) and both are measured.
- One build Job makes two virtualenvs from the same pinned lists (flask, gunicorn, requests 2.34.2, boto3/botocore 1.44.17).
  They differ only in the OpenTelemetry packages: 0.66b2/1.45.2 or 0.66b3/1.45.3. The instrumentations are the set
  `opentelemetry-bootstrap -a requirements` lists for this app (requests, urllib3, botocore, boto3sqs, Flask, WSGI, jinja2,
  click and the defaults), as a zero-code user would install them. The Job prints the packages that differ.
- `orders` has two routes. `GET /presign?id=N`: boto3 signs an S3 GET for `receipts/N.json` (SigV4 query string, 300 s).
  `GET /download/<key>?<signed query>`: a download proxy that forwards the signed query to S3 with requests and answers with
  S3's status and its own trace ID. Each download is one trace: the gunicorn server span (`GET /download/<path:key>`) and the
  requests client span to S3 under it. A third route, `GET /download-down/<key>`, does the same to an endpoint that refuses
  the connection (port 9 on the pod itself), standing in for any failed connect (DNS, proxy, TLS, refused): requests raises.
- No real secret is used. boto3 signs with AWS's documented example key (`<access-key>`) and a made-up session token,
  so a real SigV4 signature is computed, nothing sensitive reaches Splunk or the evidence, and no S3 bucket or S3 permission
  is needed. S3 refuses the unknown key with the same status in every run. Redaction changes only what the span records,
  never the request, which is why S3's status is measured too.

| Run | Virtualenv | Script |
| --- | --- | --- |
| b2-1, b2-2 | OpenTelemetry Python 0.66b2 / 1.45.2 | `reproduce.sh` |
| b3-1, b3-2 | OpenTelemetry Python 0.66b3 / 1.45.3 | `fix.sh` |

Each run gets a fresh `orders` pod (`OTEL_PY` picks the virtualenv and is the only setting that changes), and the lab reads the
installed `opentelemetry-util-http` and `opentelemetry-instrumentation-wsgi` versions from pip inside that running pod. A client
pod (`k8s/20-load.yaml`) then makes 5 downloads, one at a time, with run-specific receipt numbers, and one failed download,
and records each trace ID.

## What is measured, per run

From the lab: the package patch in the pod (`otel_contrib_patch`), downloads answered with HTTP 200, and S3's status.
From Splunk APM, each trace read by its ID through `/v2/apm/trace/{id}` (`splunk.sh`): traces found, spans per trace, and

- `trace_spans_with_secret`: spans in the 5 download traces where any string Splunk holds (every tag, event, log and status,
  not only the URL attributes) shows one of the values: the whole-span scan

- `client_spans_with_secret`: requests client spans whose `url.full` or `http.url` shows any of the three values in clear
- `server_spans_with_secret`: gunicorn server spans whose `url.query` or `http.target` shows any of them
- `client_spans_redacted` / `server_spans_redacted`: spans where both attributes read `REDACTED` for all three
- `client_spans_debug_kept`: client spans whose `url.full` still shows the bucket host, the object key, `X-Amz-Date` and
  `X-Amz-Expires`, the parts an engineer needs to debug a failed download
- `server_spans_debug_kept`: server spans whose `url.path` and `http.target` still show the object key and whose `url.query`
  still shows `X-Amz-Date` and `X-Amz-Expires`
- `failed_download_spans_with_secret`: the whole-span scan on the failed download's trace, with the fields that hold a value

Per attribute counts (signature, credential, token in `url.full`; any value in `http.url`, `url.query`, `http.target`) are
printed beside them, and one trace per version is shown exactly as Splunk returns it.

`reproduce.sh` waits up to 5 minutes for every b2 trace and ends `reproduced` when both 0.66b2 runs have client and server
spans showing the values in Splunk. `fix.sh` first checks the cluster's own metrics reach Splunk, runs b3-1 and b3-2, then
reads all four runs: `fixed` only when every b3 download trace is in Splunk (so ingest lag can't hide a value), each has its
client and server span, no span shows a value anywhere and all four attributes read `REDACTED`, and the same read path still
finds the values in the b2 traces (the control, and the answer to what happens to traces stored before an upgrade). The
failed download is measured, not gated.

## Run it yourself

Export `SPLUNK_REALM`, `SPLUNK_ACCESS_TOKEN` (ingest) and `SPLUNK_API_TOKEN` (read), and `AWS_REGION` and `LAB_NAME`, then:

```bash
terraform init && terraform apply
./reproduce.sh && ./fix.sh
./cleanup.sh && terraform destroy
```

`check.sh` is the free check: the same two virtualenvs, app and downloads in Docker, with the console exporter standing in for
Splunk. To upgrade a real service, pin every OpenTelemetry Python package to the same release (0.66b3 for the instrumentations
and `opentelemetry-util-http`, 1.45.3 for the API, SDK and exporter) and confirm with `pip list` inside the running container.

## Limits

One service on one node, two runs per version, five downloads and one failed download each. Only the requests client and the
WSGI server (Flask under gunicorn) carry the URL here; the release notes also list httpx, ASGI and AWS Lambda redaction, which
this lab does not run. The lab runs only gunicorn, so the cause PR 4944 describes (gunicorn's `RAW_URI`) is cited, not tested.
