---
title: "My App Took 200 Orders. My Dashboard Showed None."
description: "On EKS, OpenTelemetry Collector contrib 0.166.0 refused to start with the Prometheus exporter's resource_to_telemetry_conversion enabled, so Splunk got no request counts while the pods counted 200 orders. resource_constant_labels included [\"*\"] gave the same 22 labels and the same counts as 0.165.0."
image: /assets/posts/my-app-took-200-orders-my-dashboard-showed-none/cover.png
image_alt: "Terminal output showing the OpenTelemetry Collector 0.166.0 rejecting the old Prometheus exporter config, Splunk receiving 0 of 200 orders, then 200 of 200 after the fix."
tags: ["opentelemetry", "prometheus", "splunk", "kubernetes"]
channels: []
lab: labs/my-app-took-200-orders-my-dashboard-showed-none
linkedin: "My app took 200 orders.\nMy dashboard showed none.\n\nThe app was fine. The OpenTelemetry Collector refused to start after I upgraded it to contrib 0.166.0.\n\nThe reason is one setting on the Prometheus exporter. 0.166.0 disables resource_to_telemetry_conversion by default (its feature gate went to beta). With enabled: true still in the config, the Collector stops at startup: \"resource_to_telemetry_conversion is disabled ... use resource_constant_labels instead\".\n\nWhat I measured on EKS, two runs each, 200 orders per run:\n→ 0.165.0: 2 series with the pod label, 200 orders, at /metrics and in Splunk.\n→ 0.166.0, same config: never Ready, 4 restarts, 0 orders in Splunk.\n→ 0.166.0 with the replacement: the same 22 label names as before, 200 = 200.\n\nThe fix, in the exporter:\nresource_constant_labels:\n  included: [\"*\"]\n\nTakeaways:\n→ Search your Collector configs for resource_to_telemetry_conversion before you upgrade.\n→ Alert on the scrape target's up metric, not only on your request charts.\n→ Every resource attribute as a label adds up fast. Keep the labels you chart.\n\nI reproduced it in a throwaway AWS account, and the post has every step:\n{LINKS}\n\nHave you checked your Collector configs for 0.166 yet?\n\nI work at Splunk, part of Cisco. Views are my own.\n\n#OpenTelemetry #Prometheus #Splunk #showmerit"
replies: []
---
![Terminal output showing the OpenTelemetry Collector 0.166.0 rejecting the old Prometheus exporter config, Splunk receiving 0 of 200 orders, then 200 of 200 after the fix.](https://abhimanyu9988.github.io/assets/posts/my-app-took-200-orders-my-dashboard-showed-none/cover.png)

A café's till rang up 200 coffees. The end-of-day report showed none. Nothing was wrong at the counter: the machine that collects the tickets refused to start after an update, so nothing reached the report.

That is what an OpenTelemetry Collector upgrade did in my lab. Two app pods took 200 orders in every run. After moving the Collector from contrib 0.165.0 to 0.166.0 with the same config, Splunk Observability Cloud received no request counts at all, while the pods themselves counted all 200.

**TL;DR**
- Problem: OpenTelemetry Collector contrib 0.166.0 won't start when the Prometheus exporter still has `resource_to_telemetry_conversion: enabled: true`.
- Cause: 0.166.0 promotes the `exporter.prometheus.DisableResourceToTelemetryConversion` feature gate to beta, so that section is disabled by default.
- Fix: replace it with `resource_constant_labels: included: ["*"]`. Same 22 label names and the same counts as 0.165.0, at `/metrics` and in Splunk.

## What you'll see: the Collector restarts, and your order charts go quiet

The lab runs on EKS 1.34 with two t3.large nodes. Two zero-code Python pods (OpenTelemetry 0.66b2) push OTLP to one contrib Collector. Its Prometheus exporter serves port 8889, and the Splunk OTel Collector agent (chart 0.163.1) scrapes it every 10 s. Each run sends 200 orders at 10 a second. Every resource attribute on the pods (`k8s.pod.name`, `k8s.node.name`, `k8s.namespace.name`) becomes a label, so each series says which pod it came from.

On 0.165.0 that works. On 0.166.0, with the config unchanged:

```text
v166-legacy-1 Collector: image otel/opentelemetry-collector-contrib:0.166.0, args --config=/conf/legacy.yaml, Ready 0 after 19s, restarts 2
v166-legacy-1: orders sent 200, ok 200; the pods counted 200 (orders-a-59b4f87747-nt77p 90; orders-b-767c77c64b-v7rd2 110; )
v166-legacy-1 Collector at the end of the run: Ready 0, restarts 4, image 0.166 (digest sha256:3e18fe04181d)
  v166-legacy-1 Collector log: Error: invalid configuration: exporters::prometheus: resource_to_telemetry_conversion is disabled by the exporter.prometheus.DisableResourceToTelemetryConversion feature gate; use resource_constant_labels instead
v166-legacy-1 /metrics: not reachable (URLError: <urlopen error [Errno 111] Connection refused>)
...
v166-legacy-1 in Splunk by lab_run: up 1 series, max 0; no request count metric: 0 series, 0 with k8s_pod_name; POST 200 0 (max 10 s point, epoch 1796331249-1796331677); pods counted 200
```

The second 0.166.0 run was the same: never Ready, 4 restarts, 0 orders in Splunk against 200 counted by the pods. The app kept serving every order. Only the telemetry stopped.

![0.166.0 with the legacy config: Collector rejects the config and never becomes Ready](https://abhimanyu9988.github.io/assets/posts/my-app-took-200-orders-my-dashboard-showed-none/step-1.png)

## Why one old setting now stops the Collector

`resource_to_telemetry_conversion` copies every resource attribute onto every series as a label. On the POST count series here that meant 22 label names, `k8s_pod_name` among them. The contrib CHANGELOG for v0.166.0 promotes the feature gate that disables this section to beta, so it is off by default, and the exporter README points to `resource_constant_labels` instead.

What I didn't expect before running it: the Collector doesn't quietly drop the labels. It rejects the whole config at startup and never becomes Ready. The agent's `up` for the scrape target drops to 0, and every chart built on these metrics simply goes flat. The CHANGELOG also names a feature gate that brings the old section back for now. I didn't test that.

## The fix: resource_constant_labels with included ["*"]

One block in the exporter replaces the old one. Nothing else changes:

```yaml
exporters:
  prometheus:
    endpoint: 0.0.0.0:8889
    resource_constant_labels:
      included: ["*"]
```

Two runs on 0.166.0 with that config, checked label by label against 0.165.0 and read back from Splunk:

```text
v166-constant-2 label names that differ from v165-legacy-1: 0
v166-constant-2 /metrics count minus pods: 200 - 200 = 0
v166-constant-1 in Splunk by lab_run: up 1 series, max 1; http_server_request_duration_seconds_count: 2 series, 2 with k8s_pod_name; POST 200 200 (max 10 s point, epoch 1796331469-1796331684); pods counted 200
  v166-constant-1 dimension names that differ from v165-legacy-1: 0
v166-constant-2 in Splunk by lab_run: up 1 series, max 1; http_server_request_duration_seconds_count: 2 series, 2 with k8s_pod_name; POST 200 200 (max 10 s point, epoch 1796331562-1796331686); pods counted 200
```

Both pods kept their own labelled series, with the same metric name as 0.165.0 and counts that match what the pods counted.

![0.166.0 with resource_constant_labels: Ready, no restarts, same labels and counts](https://abhimanyu9988.github.io/assets/posts/my-app-took-200-orders-my-dashboard-showed-none/step-2.png)

![Splunk by run: legacy on 0.166.0 shows 0, constant labels show 200](https://abhimanyu9988.github.io/assets/posts/my-app-took-200-orders-my-dashboard-showed-none/step-3.png)

## Plan for this in Splunk: every resource attribute is a label

Turning every resource attribute into a label adds up quickly. In my first paid run of this lab, the agent got `up` into Splunk but no request count series for any run, most likely over Splunk's limit of 36 dimensions per series: the 22 labels plus the `cloud.*` and `host.*` attributes that the eks and ec2 detectors add on EKS. This run keeps only the labels the lab charts at the agent's scrape, and every series arrived:

```yaml
metric_relabel_configs:
  - action: labelkeep
    regex: __name__|le|job|instance|lab_run|run|k8s_pod_name|k8s_node_name|k8s_namespace_name|http_request_method|http_response_status_code|http_route
```

The scrape job also sets `honor_labels: true`, so each series keeps the exporter's own `job` and `instance`. Without it, the free rehearsal showed Splunk putting one pod's labels on the other pod's series.

## Try it yourself in about 25 minutes

```bash
git clone https://github.com/Abhimanyu9988/Abhimanyu9988.github.io
cd Abhimanyu9988.github.io/labs/my-app-took-200-orders-my-dashboard-showed-none
export SPLUNK_REALM=us1 SPLUNK_ACCESS_TOKEN=... SPLUNK_API_TOKEN=...
export LAB_NAME=prom-labels AWS_REGION=eu-central-1
./check.sh       # free first: the same app and Collector in Docker
terraform init && terraform apply
./reproduce.sh   # 0.165.0, then 0.166.0, same config, two runs each
./fix.sh         # 0.166.0 with resource_constant_labels, then all six runs from Splunk
./cleanup.sh && terraform destroy
```

Every command is in those short scripts, and the raw output of my run is in the lab's evidence folder.

## What I didn't test

- The feature gate that restores `resource_to_telemetry_conversion` for now.
- A rolling update: every run restarts the Collector (Recreate), so an old pod never kept serving while a new one failed.
- A Prometheus server scraping the exporter directly, and `add_metric_suffixes` or `translation_strategy`, which the lab doesn't set.

## Every file in this lab

Everything above runs from these files. Open any of them to copy it, or clone the repo as shown:

- [`README.md`](https://github.com/Abhimanyu9988/Abhimanyu9988.github.io/blob/main/labs/my-app-took-200-orders-my-dashboard-showed-none/README.md)
- [`check.sh`](https://github.com/Abhimanyu9988/Abhimanyu9988.github.io/blob/main/labs/my-app-took-200-orders-my-dashboard-showed-none/check.sh)
- [`cleanup.sh`](https://github.com/Abhimanyu9988/Abhimanyu9988.github.io/blob/main/labs/my-app-took-200-orders-my-dashboard-showed-none/cleanup.sh)
- [`fix.sh`](https://github.com/Abhimanyu9988/Abhimanyu9988.github.io/blob/main/labs/my-app-took-200-orders-my-dashboard-showed-none/fix.sh)
- [`k8s/00-build.yaml`](https://github.com/Abhimanyu9988/Abhimanyu9988.github.io/blob/main/labs/my-app-took-200-orders-my-dashboard-showed-none/k8s/00-build.yaml)
- [`k8s/10-app.yaml`](https://github.com/Abhimanyu9988/Abhimanyu9988.github.io/blob/main/labs/my-app-took-200-orders-my-dashboard-showed-none/k8s/10-app.yaml)
- [`k8s/15-collector.yaml`](https://github.com/Abhimanyu9988/Abhimanyu9988.github.io/blob/main/labs/my-app-took-200-orders-my-dashboard-showed-none/k8s/15-collector.yaml)
- [`k8s/20-load.yaml`](https://github.com/Abhimanyu9988/Abhimanyu9988.github.io/blob/main/labs/my-app-took-200-orders-my-dashboard-showed-none/k8s/20-load.yaml)
- [`lib.sh`](https://github.com/Abhimanyu9988/Abhimanyu9988.github.io/blob/main/labs/my-app-took-200-orders-my-dashboard-showed-none/lib.sh)
- [`main.tf`](https://github.com/Abhimanyu9988/Abhimanyu9988.github.io/blob/main/labs/my-app-took-200-orders-my-dashboard-showed-none/main.tf)
- [`providers.tf`](https://github.com/Abhimanyu9988/Abhimanyu9988.github.io/blob/main/labs/my-app-took-200-orders-my-dashboard-showed-none/providers.tf)
- [`reproduce.sh`](https://github.com/Abhimanyu9988/Abhimanyu9988.github.io/blob/main/labs/my-app-took-200-orders-my-dashboard-showed-none/reproduce.sh)
- [`splunk.sh`](https://github.com/Abhimanyu9988/Abhimanyu9988.github.io/blob/main/labs/my-app-took-200-orders-my-dashboard-showed-none/splunk.sh)
- [`values.yaml`](https://github.com/Abhimanyu9988/Abhimanyu9988.github.io/blob/main/labs/my-app-took-200-orders-my-dashboard-showed-none/values.yaml)
- [`evidence/`](https://github.com/Abhimanyu9988/Abhimanyu9988.github.io/tree/main/labs/my-app-took-200-orders-my-dashboard-showed-none/evidence): the raw output of my run

## Sources

- [OpenTelemetry Collector contrib CHANGELOG (v0.166.0)](https://github.com/open-telemetry/opentelemetry-collector-contrib/blob/main/CHANGELOG.md)
- [Prometheus exporter README: resource_constant_labels](https://github.com/open-telemetry/opentelemetry-collector-contrib/blob/main/exporter/prometheusexporter/README.md)
- [I Sold 200 Orders. My Dashboard Said 400. (the Prometheus lab this one builds on)](https://showmerit.com/abhimanyu/articles/count-every-order-once-with-prometheus-and-opentelemetry/)

Disclosure: I work at Splunk, part of Cisco. This is my personal blog; the post isn't sponsored or reviewed by my employer.

---
_I reproduced this in a disposable AWS lab. The lab code and raw output are in the repo. Drafted with AI assistance and reviewed by me._
