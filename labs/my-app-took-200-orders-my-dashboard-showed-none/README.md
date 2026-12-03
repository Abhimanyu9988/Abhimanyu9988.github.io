# OpenTelemetry Collector 0.166 Prometheus exporter: resource labels, before and after the upgrade

OpenTelemetry Collector contrib v0.166.0 promotes the `exporter.prometheus.DisableResourceToTelemetryConversion` feature
gate to beta: the Prometheus exporter's deprecated `resource_to_telemetry_conversion` section is disabled by default, in
favour of `resource_constant_labels` (contrib CHANGELOG, issue 48861). With `resource_to_telemetry_conversion: enabled: true`, every resource attribute (pod, node, namespace) becomes a label on every series. This
lab runs that config on 0.165.0 and on 0.166.0, then the replacement, and reads what `/metrics` and Splunk Observability
Cloud see each time.

## Setup

EKS 1.34 with two t3.large nodes, as in the proven Prometheus lab (`count-every-order-once-with-prometheus-and-opentelemetry`).

- `orders`, the same Flask service as that lab, runs as two pods (orders-a on node A, orders-b on node B) from a
  virtualenv with pinned packages (`k8s/00-build.yaml`, unchanged). Zero-code OpenTelemetry (0.66b2) records
  `http.server.request.duration` for every POST and pushes it over OTLP to the Collector. Each pod's resource carries
  `k8s.pod.name`, `k8s.node.name`, `k8s.namespace.name` and the run (`k8s/10-app.yaml`).
- One contrib Collector Deployment on node B (`k8s/15-collector.yaml`): OTLP in, Prometheus exporter on port 8889 out.
  Two configs that differ only in the exporter setting:

| Config | Exporter setting |
| --- | --- |
| `legacy.yaml` | `resource_to_telemetry_conversion: { enabled: true }` |
| `constant.yaml` | `resource_constant_labels: { included: ["*"] }` (the README's equivalent of `enabled: true`) |

- The Splunk OTel Collector agent (chart 0.163.1, `values.yaml`) scrapes port 8889 every 10 s with one pod discovery job
  scoped to the agent's own node, so only one agent scrapes the Collector, and sends to Splunk. The job copies the
  Collector pod's `lab/run` annotation into a `lab_run` label, so Splunk finds each run's series (and the agent's `up` for
  the target) by `lab_run`, whatever the exporter does with resource attributes. The job sets `honor_labels: true`, so
  the exporter's own `job` and `instance` (one per orders process) are kept and the receiver matches each `target_info`
  to its own process; the free rehearsal without it showed Splunk putting one pod's labels on the other pod's series.

| Runs | Collector | Config | Script |
| --- | --- | --- | --- |
| v165-legacy-1, v165-legacy-2 | 0.165.0 | legacy.yaml | `reproduce.sh` |
| v166-legacy-1, v166-legacy-2 | 0.166.0 | legacy.yaml | `reproduce.sh` |
| v166-constant-1, v166-constant-2 | 0.166.0 | constant.yaml | `fix.sh` |

Each run scales the orders pods to 0, restarts the Collector with the run's image and config (strategy Recreate, so the
old pod is gone first and `/metrics` starts empty), waits until it is Ready or its container has exited twice (at most
60 s), starts both orders pods with a new `run` label, sends 20 s of open-loop load at 10 orders a second through the
Service, and waits 22 s for two more OTLP exports and two more scrapes.

## What is measured, per run

- `orders_ok`: orders that succeeded, counted by the load; `pod_orders`: what the two pods counted themselves.
- `collector_minor`, `collector_ready`, `collector_restarts`: the image in the pod spec (and its digest), whether the
  Collector was Ready at the end of the run, and its container restarts; if it was not Ready, its own error line, and
  `collector_error_names_gate` (1 if that line names `DisableResourceToTelemetryConversion`).
- At the Collector's `/metrics`, read from inside the cluster by `reader_py` in `lib.sh` (every series is parsed):
  `metrics_reachable`, `metrics_post_series` (POST request count series), `metrics_pod_label_series` (of those, with
  `k8s_pod_name`), `metrics_all_pod_label_series` (every series of every metric with `k8s_pod_name`),
  `metrics_label_names` and `metrics_labels_differing_from_v165` (against v165-legacy-1), `metrics_post_count` (POST 200,
  summed), `target_info_series`.
- In Splunk, read in `fix.sh` for all six runs by `lab_run`: `splunk_post_series` (request count series, any name matching
  `http_server_request_duration*_count`), `splunk_pod_dim_series` (of those, with `k8s_pod_name`), `splunk_post_count`
  (newest POST 200 value of each series, summed), `splunk_dims_differing_from_v165`, `splunk_up_max` (the agent's `up` for
  the Collector) and `metric_name_matches_v165` (1 if the request count metric has v165-legacy-1's name at `/metrics` and
  in Splunk: 0.166.0 also makes `add_metric_suffixes` ignored, so a renamed metric shows here, not as a label change).

The promise of the article's title, the same pod labels and counts as on 0.165.0, is checked as its own numbers on the
0.165.0 runs and the `resource_constant_labels` runs only: `kept_pod_label_series` (2), `kept_label_names_differing` (0),
`kept_count_minus_pods` (0) at `/metrics`, and `kept_splunk_pods_labelled` (2: both pods, every series with `k8s_pod_name`),
`kept_splunk_count_minus_pods` (0) in Splunk. If Splunk holds more than one series for a pod, the dimensions that differ
between them are printed.

`reproduce.sh` passes when both 0.165.0 runs show two series with `k8s_pod_name` adding up to what the pods counted, and
both 0.166.0 runs with the same config differ from that (no `/metrics`, or no pod label). What they show instead is
measured. `fix.sh` passes when both `resource_constant_labels` runs show two labelled series adding up to the pods' count
at `/metrics` with no label name added or missing against v165-legacy-1, and Splunk holds two labelled series with the
pods' count and no dimension name added or missing for the four 0.165.0 and `constant` runs.

`check.sh` is the free check on a GitHub runner with Docker: the same app, packages, load, Collector configs and reader,
for the three steps, with no Kubernetes or Splunk.

Run it yourself: two t3.large EKS nodes (Kubernetes 1.34), `helm`, `kubectl`, `jq`, and a Splunk Observability Cloud org
(`SPLUNK_REALM`, `SPLUNK_ACCESS_TOKEN`, `SPLUNK_API_TOKEN` with API read). Apply `main.tf`, then `bash reproduce.sh` and
`bash fix.sh`, then `bash cleanup.sh`. The lab is published with its article on showmerit.com.

## Background and sources

- OpenTelemetry Collector contrib CHANGELOG, v1.5.0/v0.166.0: `exporter/prometheus` promotes
  `exporter.prometheus.DisableResourceToTelemetryConversion` to beta; "To temporarily restore the legacy behavior, pass
  `--feature-gates=-exporter.prometheus.DisableResourceToTelemetryConversion`" (not measured here). The same release makes
  `exporter.prometheusexporter.DisableAddMetricSuffixes` stable, so `add_metric_suffixes` is ignored; this lab sets
  neither it nor `translation_strategy`, and records the metric names each version exposes.
- Prometheus exporter README and `config.go` at v0.166.0: `resource_constant_labels` takes `included`/`excluded` patterns;
  `enabled: true` corresponds to `included: ["*"]`; `Validate()` returns an error for a non-empty
  `resource_to_telemetry_conversion` while the gate is on.
- The checks compare 0.166.0 `constant` with 0.165.0 `legacy`, which differ in version and setting: 0.166.0 `legacy` is
  the one-change step in between, and what it does is measured on its own.
- OpenTelemetry Collector contrib issue 48861 (deprecation and gate), with follow-ups 53367 and 53372.
