---
title: "Collector 0.166: Keep Labels With resource_constant_labels"
description: "On EKS, OpenTelemetry Collector contrib 0.166.0 rejected the Prometheus exporter's resource_to_telemetry_conversion at startup. resource_constant_labels included [\"*\"] kept the same 22 label names at /metrics, the same dimension names in Splunk, and counts equal to the pods' 200 orders."
image: /assets/posts/collector-0-166-keep-labels-with-resource-constant-labels/cover.png
image_alt: "Splunk Observability Cloud chart of orders per pod by run, 3 Dec 2026 21:49-22:03 Brussels: two labelled pods on Collector 0.165.0, nothing during the two 0.166.0 runs with the old setting, then both pods again with resource_constant_labels"
tags: ["opentelemetry", "prometheus", "splunk", "kubernetes"]
channels: []
lab: labs/collector-0-166-keep-labels-with-resource-constant-labels
linkedin: "My app took 200 orders.\nMy chart showed none.\n\nThe app was fine. The OpenTelemetry Collector refused to start after I upgraded it to contrib 0.166.0. OpenTelemetry already has the answer: resource_constant_labels.\n\nThe reason is one setting on the Prometheus exporter. 0.166.0 disables resource_to_telemetry_conversion by default (its feature gate went to beta). With enabled: true still in the config, the Collector stops at startup: \"resource_to_telemetry_conversion is disabled ... use resource_constant_labels instead\".\n\nWhat I measured on EKS, two runs each, 200 orders per run:\n→ 0.165.0: 2 series with the pod label, 200 orders, at /metrics and in Splunk.\n→ 0.166.0, same config: never Ready, 4 restarts, 0 orders in Splunk.\n→ 0.166.0 with the replacement: 0 of 22 label names changed, 200 = 200.\n\nThe fix, in the exporter:\nresource_constant_labels:\n  included: [\"*\"]\n\nTakeaways:\n→ Search your Collector configs for resource_to_telemetry_conversion before you upgrade.\n→ Alert on the scrape target's up metric, not only on your request charts.\n→ included: [\"*\"] keeps every resource attribute as a label, like enabled: true did.\n\nI reproduced it in a throwaway AWS account, and the post has every step:\n{LINKS}\n\nHave you checked your Collector configs for 0.166 yet?\n\nI work at Splunk, part of Cisco. Views are my own.\n\n#OpenTelemetry #Prometheus #Splunk #showmerit"
replies: []
---
![Splunk Observability Cloud chart of orders per pod by run, 3 Dec 2026 21:49-22:03 Brussels: two labelled pods on Collector 0.165.0, nothing during the two 0.166.0 runs with the old setting, then both pods again with resource_constant_labels](https://abhimanyu9988.github.io/assets/posts/collector-0-166-keep-labels-with-resource-constant-labels/cover.png)

On OpenTelemetry Collector contrib 0.166.0, one exporter block, `resource_constant_labels` with `included: ["*"]`, kept all 22 label names, both pods' series and every order count, at `/metrics` and in Splunk Observability Cloud. I measured it on EKS against 0.165.0, two runs each.

0.166.0 also checks the exporter config at startup and names the replacement in its error, so the move is easy once you know it's needed. In my lab, with `resource_to_telemetry_conversion: enabled: true` still in the config, the Collector stopped at that check and didn't start.

**TL;DR**
- What changes: OpenTelemetry Collector contrib 0.166.0 rejects a Prometheus exporter config that still has `resource_to_telemetry_conversion: enabled: true`, and its error names `resource_constant_labels`.
- Cause: 0.166.0 promotes the `exporter.prometheus.DisableResourceToTelemetryConversion` feature gate to beta, so that section is disabled by default and the config fails validation.
- Fix: `resource_constant_labels: included: ["*"]`. At `/metrics`, 0 of the 22 label names changed against 0.165.0; in Splunk, 0 dimension names changed; counts matched the pods' 200 orders in all four 0.165.0 and resource_constant_labels runs, at `/metrics` and in Splunk.

## What 0.166.0 says about the old setting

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

The second 0.166.0 run was the same: never Ready, 4 restarts, 0 orders in Splunk against 200 counted by the pods, while the app served all 200.

![Splunk chart of the agent's up metric for the Collector's scrape target, by run: 1 on 0.165.0, 0 for both 0.166.0 runs with the old setting (21:54-21:58), 1 again with resource_constant_labels](https://abhimanyu9988.github.io/assets/posts/collector-0-166-keep-labels-with-resource-constant-labels/splunk-collector-up.png)

## Why one old setting now stops the Collector

`resource_to_telemetry_conversion` copies every resource attribute onto every series as a label. On 0.165.0 the POST count series carried 22 label names, `k8s_pod_name` among them:

```text
v165-legacy-1 /metrics label names on the POST count series (22): deployment_environment,deployment_environment_name,http_request_method,http_response_status_code,http_route,instance,job,k8s_namespace_name,k8s_node_name,k8s_pod_name,network_protocol_version,otel_scope_name,otel_scope_schema_url,otel_scope_version,run,service_instance_id,service_name,telemetry_auto_version,telemetry_sdk_language,telemetry_sdk_name,telemetry_sdk_version,url_scheme
```

The contrib CHANGELOG for v0.166.0 promotes the feature gate that disables this section to beta, and the exporter README marks the section deprecated and says the equivalent of `enabled: true` is `resource_constant_labels` with `included: ["*"]`. With the old section still enabled, the exporter's config check rejects the whole config at startup, as the error above says. So the Collector never becomes Ready, the agent's `up` for the scrape target drops to 0, and charts built on these metrics go flat.

In this lab every run restarts the Collector (strategy Recreate). With a rolling update, an old pod might keep serving while the new one fails; I didn't test that. The CHANGELOG also names a feature gate that brings the old section back for now, which I didn't test either. The README points to `resource_constant_labels` as the replacement, so that's the setting I measured.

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

Both pods kept their own labelled series, with the same metric name as 0.165.0. At `/metrics` no label name was added or missing against the 22 on 0.165.0, and in Splunk no dimension name was added or missing among those the agent keeps. Both runs counted exactly what the pods counted.

![Splunk chart of http_server_request_duration_seconds_count (POST) per pod by run: two labelled pods at about 100 orders each on 0.165.0 and on 0.166.0 with resource_constant_labels, nothing in between](https://abhimanyu9988.github.io/assets/posts/collector-0-166-keep-labels-with-resource-constant-labels/splunk-orders-per-pod.png)

![Splunk data table at 21:52:10, Collector 0.165.0: orders-a 101 and orders-b 99](https://abhimanyu9988.github.io/assets/posts/collector-0-166-keep-labels-with-resource-constant-labels/splunk-table-0165.png)

![Splunk data table at about 22:01, Collector 0.166.0 with resource_constant_labels: orders-b 103 and orders-a 97, 200 in total](https://abhimanyu9988.github.io/assets/posts/collector-0-166-keep-labels-with-resource-constant-labels/splunk-table-0166-constant.png)

## Keep fewer labels if you want

`included: ["*"]` keeps every resource attribute as a label, the same as `enabled: true` did. If your dashboards only use a few, such as the pod, node and namespace, you can list those patterns in `included` instead of `"*"`. I measured only `"*"`.

## Try it yourself

```bash
git clone https://github.com/Abhimanyu9988/Abhimanyu9988.github.io
cd Abhimanyu9988.github.io/labs/collector-0-166-keep-labels-with-resource-constant-labels
export SPLUNK_REALM=us1 SPLUNK_ACCESS_TOKEN=... SPLUNK_API_TOKEN=...
export LAB_NAME=prom-labels AWS_REGION=eu-central-1
./check.sh       # free first: the same app and Collector in Docker
terraform init && terraform apply
./reproduce.sh   # 0.165.0, then 0.166.0, same config, two runs each
./fix.sh         # 0.166.0 with resource_constant_labels, then all six runs from Splunk
./cleanup.sh && terraform destroy
```

In my run, `reproduce.sh` took 505 s and `fix.sh` 229 s, about 12 minutes together; creating and destroying the two-node EKS cluster adds its own time. Every command is in those short scripts, and the raw output of my run is in the lab's evidence folder.

## What I didn't test

- The feature gate that restores `resource_to_telemetry_conversion` for now.
- A rolling update: every run restarts the Collector (Recreate), so an old pod never kept serving while a new one failed.
- A Prometheus server scraping the exporter directly, and `add_metric_suffixes` or `translation_strategy`, which the lab doesn't set.
- `included` with a short list of attributes instead of `"*"`.

## Every file in this lab

Everything above runs from these files. Open any of them to copy it, or clone the repo as shown:

- [`README.md`](https://github.com/Abhimanyu9988/Abhimanyu9988.github.io/blob/main/labs/collector-0-166-keep-labels-with-resource-constant-labels/README.md)
- [`check.sh`](https://github.com/Abhimanyu9988/Abhimanyu9988.github.io/blob/main/labs/collector-0-166-keep-labels-with-resource-constant-labels/check.sh)
- [`cleanup.sh`](https://github.com/Abhimanyu9988/Abhimanyu9988.github.io/blob/main/labs/collector-0-166-keep-labels-with-resource-constant-labels/cleanup.sh)
- [`fix.sh`](https://github.com/Abhimanyu9988/Abhimanyu9988.github.io/blob/main/labs/collector-0-166-keep-labels-with-resource-constant-labels/fix.sh)
- [`k8s/00-build.yaml`](https://github.com/Abhimanyu9988/Abhimanyu9988.github.io/blob/main/labs/collector-0-166-keep-labels-with-resource-constant-labels/k8s/00-build.yaml)
- [`k8s/10-app.yaml`](https://github.com/Abhimanyu9988/Abhimanyu9988.github.io/blob/main/labs/collector-0-166-keep-labels-with-resource-constant-labels/k8s/10-app.yaml)
- [`k8s/15-collector.yaml`](https://github.com/Abhimanyu9988/Abhimanyu9988.github.io/blob/main/labs/collector-0-166-keep-labels-with-resource-constant-labels/k8s/15-collector.yaml)
- [`k8s/20-load.yaml`](https://github.com/Abhimanyu9988/Abhimanyu9988.github.io/blob/main/labs/collector-0-166-keep-labels-with-resource-constant-labels/k8s/20-load.yaml)
- [`lib.sh`](https://github.com/Abhimanyu9988/Abhimanyu9988.github.io/blob/main/labs/collector-0-166-keep-labels-with-resource-constant-labels/lib.sh)
- [`main.tf`](https://github.com/Abhimanyu9988/Abhimanyu9988.github.io/blob/main/labs/collector-0-166-keep-labels-with-resource-constant-labels/main.tf)
- [`providers.tf`](https://github.com/Abhimanyu9988/Abhimanyu9988.github.io/blob/main/labs/collector-0-166-keep-labels-with-resource-constant-labels/providers.tf)
- [`reproduce.sh`](https://github.com/Abhimanyu9988/Abhimanyu9988.github.io/blob/main/labs/collector-0-166-keep-labels-with-resource-constant-labels/reproduce.sh)
- [`splunk.sh`](https://github.com/Abhimanyu9988/Abhimanyu9988.github.io/blob/main/labs/collector-0-166-keep-labels-with-resource-constant-labels/splunk.sh)
- [`values.yaml`](https://github.com/Abhimanyu9988/Abhimanyu9988.github.io/blob/main/labs/collector-0-166-keep-labels-with-resource-constant-labels/values.yaml)
- [`evidence/`](https://github.com/Abhimanyu9988/Abhimanyu9988.github.io/tree/main/labs/collector-0-166-keep-labels-with-resource-constant-labels/evidence): the raw output of my run

## Sources

- [OpenTelemetry Collector contrib CHANGELOG (v0.166.0)](https://github.com/open-telemetry/opentelemetry-collector-contrib/blob/main/CHANGELOG.md)
- [Prometheus exporter README at v0.166.0: resource_constant_labels](https://github.com/open-telemetry/opentelemetry-collector-contrib/blob/v0.166.0/exporter/prometheusexporter/README.md)
- [I Sold 200 Orders. My Dashboard Said 400. (the Prometheus lab this one builds on)](https://showmerit.com/abhimanyu/articles/count-every-order-once-with-prometheus-and-opentelemetry/)

Disclosure: I work at Splunk, part of Cisco. This is my personal blog; the post isn't sponsored or reviewed by my employer.

---
_I reproduced this in a disposable AWS lab. The lab code and raw output are in the repo. Drafted with AI assistance and reviewed by me._
