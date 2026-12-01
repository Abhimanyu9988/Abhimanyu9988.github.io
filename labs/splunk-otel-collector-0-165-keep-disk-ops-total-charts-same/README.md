# Keep your disk_ops.total charts on Splunk OTel Collector 0.165: 0.164 and 0.165 side by side on one EKS node

The Splunk OTel Collector 0.165 (the Splunk OTel Collector chart 0.165.0 ships 0.165.1) reports disk activity as the
OpenTelemetry-native `system.disk.operations`: an upstream change to the signalfx exporter's default translation rules
means it no longer also builds `disk_ops.total` (and `disk_ops.pending`). The release note's query for charts is
`data('system.disk.operations', rollup='delta').sum(by=['host.name'])`. In contrib v0.164.0's
`exporter/signalfxexporter/internal/translation/default_translation_rules.yaml`, `disk_ops.total` is built from
`system.disk.operations`: copied, summed without the `direction` and `device` dimensions, then sent as the change since the
last report. Whether the two give the same numbers is what the 0.164 runs measure (`old_vs_replacement_pct`).

This lab runs both versions on the same EKS node, with the same disk work, and reads both metrics back from Splunk
Observability Cloud next to the node's own kernel counters, so a reader can carry a chart over knowing what the new
query returns, and which device filter gives one disk.

| Config | Runs | Agent |
| --- | --- | --- |
| chart `0.164.0` + `values.yaml` | v164-1, v164-2, v164-3 (`reproduce.sh`) | Splunk OTel Collector 0.164.0 |
| chart `0.165.0` + `values.yaml` | v165-1, v165-2, v165-3 (`fix.sh`, an in-place `helm upgrade` of the same release) | Splunk OTel Collector 0.165.1 |

`values.yaml` is the same file for both. Its one setting pins `host_metrics` to `collection_interval: 10s`, the
per-receiver override in the chart's UPGRADING.md, because chart 0.164.0 writes 10s and chart 0.165.0 writes its new
`defaultCollectionInterval` of 1m. So both agents report the disk counters every 10 s and the version is the only change.
Each chart's rendered agent ConfigMap is saved whole (`config-agent-<chart>.yaml`) and the interval is read from it.

## A run

Every run is the same, on node A (`k8s/10-io.yaml`, one pod with an `emptyDir` on the node's root disk):

1. read `/proc/diskstats` (the kernel's table for the whole node, the file the agent's `host_metrics` disk scraper reads
   through `/hostfs`);
2. 20 s idle (the node's background I/O for that time is printed);
3. 40 s of 4 KiB writes with `O_DIRECT`, so each write reaches the disk instead of the page cache (dd counts them);
4. 30 s idle, then read `/proc/diskstats` again.

Then Splunk is read by SignalFlow for node A (`k8s.cluster.name` and `k8s.node.name`) over exactly that window, at 10 s
resolution:

- `disk_ops.total`: how many points arrived, over how many series, and their sum (`rollup='sum'`);
- the release note's query, `system.disk.operations` with `rollup='delta'` and `.sum(by=['host.name'])`: its sum, and how
  many series (one per device and direction) feed it;
- the same query kept to one device, the disk the writes went to (the busiest device that isn't a partition), compared
  with the node's counter for that same device.

The window starts 20 s before the writes and ends 30 s after them, so a 10 s point that straddles either edge holds only
background I/O. The node's background I/O in the 20 s before and the 30 s after the writes is printed for every run, which
bounds that edge difference. At the end, `fix.sh` lists node A's `system.disk.operations` series as Splunk holds them
(device and direction), which shows which devices feed the release note's sum.

## What is measured, per run

| Measure | What |
| --- | --- |
| `agent_version_minor` | the agent image's minor version (164 or 165), from the DaemonSet |
| `host_metrics_interval_s` | `host_metrics` collection_interval in the rendered ConfigMap |
| `dd_writes` | 4 KiB writes dd completed |
| `node_disk_ops_all_lines` | reads + writes completed over the window, every line of `/proc/diskstats` (every device the scraper reports, partitions included) |
| `node_disk_ops_whole_disks` | the same, devices that aren't partitions only (printed beside the contract) |
| `node_disk_ops_one_disk` | the same, the one disk the writes went to |
| `splunk_disk_ops_total_points` | `disk_ops.total` points Splunk holds for node A in the window |
| `splunk_disk_ops_total_sum` | their sum (runs with points only) |
| `splunk_system_disk_operations_sum` | the release note's query, summed over the window |
| `splunk_system_disk_operations_series` | series behind it |
| `splunk_one_disk_query_sum` | the same query for the one disk |
| `replacement_vs_node_pct` | (query sum - node, every line) / node, percent |
| `one_disk_vs_node_disk_pct` | (one-disk query sum - node counter for that disk) / that counter, percent |
| `old_vs_replacement_pct` | (`disk_ops.total` sum - query sum) / query sum, percent, in the 0.164 runs, same agent and window |

`reproduce.sh` passes when all three 0.164 runs show the agent at 0.164 and 10 s, disk work on node A, at least 3
`disk_ops.total` points and the replacement series. `fix.sh` passes when all three 0.165 runs show the agent at 0.165 and 10 s,
disk work, no `disk_ops.total` point for node A, and the replacement series read through the same path for the same node
and window, so an empty `disk_ops.total` answer is the metric's absence and not a failed read. How the sums compare with
each other and with the node is measured, never gated.

`check.sh` is the free check on a GitHub runner: `helm template` of both charts with `values.yaml` (10s in both, images
0.164.0 and 0.165.1, the same signalfx exporter block and DaemonSet selector), both Collector images sending host
metrics to a local stand-in for the ingest API (0.164.0 sends `disk_ops.total`, 0.165.1 doesn't, both send
`system.disk.operations`), and `io.sh` in the same image as on EKS.

Run it yourself: two t3.large EKS nodes (Kubernetes 1.34), `helm`, `kubectl`, `jq`, and a Splunk Observability Cloud org
(`SPLUNK_REALM`, `SPLUNK_ACCESS_TOKEN`, `SPLUNK_API_TOKEN` with API read). Apply `main.tf`, then `bash reproduce.sh` and
`bash fix.sh`, then `bash cleanup.sh`. Limits: one node, one write pattern, 10 s collection, three runs per version.
