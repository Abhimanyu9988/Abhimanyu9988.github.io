---
title: "Splunk OTel Collector 0.165: Keep disk_ops.total Charts, Same Numbers"
description: "On one EKS node, the release note's system.disk.operations query matched disk_ops.total to the operation in three Splunk OTel Collector 0.164.0 windows and carried on through 0.165.1; it counts partitions too, and a device filter gives one disk's own operations."
image: /assets/posts/splunk-otel-collector-0-165-keep-disk-ops-total-charts-same/cover.png
image_alt: "Terminal output from the first run: disk_ops.total and the system.disk.operations query both sum to 75640, while the nvme0n1 disk alone has about half that, 37,559 in the kernel."
tags: ["opentelemetry", "splunk", "observability", "kubernetes"]
channels: []
lab: labs/splunk-otel-collector-0-165-keep-disk-ops-total-charts-same
linkedin: "My disk chart moved to a new metric.\nOld: 75,640 operations. New: 75,640.\n\nSplunk OTel Collector 0.165 reports disk activity as the OpenTelemetry-native system.disk.operations, and its release note gives a SignalFlow query for charts built on disk_ops.total.\n\nI ran 0.164.0 and 0.165.1 on one EKS node: 40 s of direct 4 KiB writes, three runs each, read back from Splunk next to the kernel's /proc/diskstats.\n\nWhat I saw:\n→ The query matched disk_ops.total to the operation in all three 0.164.0 runs: 75,640, 72,268 and 84,148.\n→ It adds up every device, and the disk's partitions are devices too: the disk itself did 37,559 in the first run.\n→ With 0.165.1, no disk_ops.total arrived, and the query carried on through the upgrade.\n\nTwo queries for two questions.\nSame scale as your old chart:\ndata('system.disk.operations', rollup='delta').sum(by=['host.name'])\nOne disk's own operations: add filter('device', 'nvme0n1'). It read within 0.7% of the kernel in five of six runs, about half the old values, so rescale thresholds.\n\nWhat I took away:\n→ You can move charts before the upgrade. The query already works on 0.164.\n→ Check your series list for partitions.\n\nI reproduced it in a throwaway AWS account. The post has every step:\n{LINKS}\n\nDo your disk charts count partitions too?\n\nI work at Splunk, part of Cisco. Views are my own.\n\n#OpenTelemetry #Splunk #Observability #showmerit"
replies: []
---
![Terminal output from the first run: disk_ops.total and the system.disk.operations query both sum to 75640, while the nvme0n1 disk alone has about half that, 37,559 in the kernel.](https://abhimanyu9988.github.io/assets/posts/splunk-otel-collector-0-165-keep-disk-ops-total-charts-same/cover.png)

Moving a `disk_ops.total` chart to the Splunk OTel Collector's `system.disk.operations` kept its numbers exactly: the release note's SignalFlow query matched `disk_ops.total` to the operation in all three 0.164.0 windows where both were sent (75,640, 72,268 and 84,148), and it carried straight on after the upgrade to 0.165.1. So you can move charts before you upgrade.

The same runs show what that number counts, and how to see one disk on its own. The query adds up every device, and the disk's partitions are devices too: in the first run the kernel counted 37,559 operations on `nvme0n1` and exactly twice that, 75,118, across every device line. Adding `filter('device', 'nvme0n1')` gave the disk's own count, within 0.7% of the kernel in five of six runs. On this node (one NVMe disk, the writes on one of its partitions) the filtered query read about half the old values, so compare your own device list and rescale any threshold you carry over.

**TL;DR**
- Same scale as `disk_ops.total`: `data('system.disk.operations', rollup='delta').sum(by=['host.name'])`.
- One disk's real operations: the same query with `filter('device', 'nvme0n1')`, about half of that here.

## How I compared the two versions

`system.disk.operations` has one series per device and direction (the list Splunk returned is below). Splunk OTel Collector 0.164.0 also sent `disk_ops.total`; 0.165 no longer sends it by default.

On EKS 1.34 with two t3.large nodes, I installed the Splunk OTel Collector chart 0.164.0 (agent 0.164.0), ran three runs, then ran `helm upgrade` on the same release to chart 0.165.0 (agent 0.165.1) and ran three more. One values file served both, pinning host metrics to 10 s, because chart 0.165.0 alone collects every minute by default. The chart version was the only change.

Each run, on one node: a pod read `/proc/diskstats` (the kernel's per-device table), waited 20 s, wrote 4 KiB blocks with `O_DIRECT` for 40 s, waited 30 s and read it again. Then I read Splunk for that node over exactly that 90 s window.

## Six runs side by side: 75,640 on the query, 37,559 on the disk

The first 0.164 run, as the lab printed it:

```text
node A /proc/diskstats reads+writes: 75118 on every device line, 37559 on non-partition devices, 37559 on nvme0n1 alone; ...
disk_ops.total: 9 points over 1 series, sum 75640
system.disk.operations delta .sum(by=['host.name']): 9 points over 8 series (device x direction), sum 75640; device nvme0n1 only: 37820
```

All six runs, in operations over each run's window:

| Run | Agent | `disk_ops.total` | Release note's query | Kernel, every device line | Query, `nvme0n1` only | Kernel, `nvme0n1` | dd writes |
| --- | --- | --- | --- | --- | --- | --- | --- |
| v164-1 | 0.164.0 | 75,640 | 75,640 | 75,118 | 37,820 | 37,559 | 37,376 |
| v164-2 | 0.164.0 | 72,268 | 72,268 | 71,754 | 36,134 | 35,877 | 35,840 |
| v164-3 | 0.164.0 | 84,148 | 84,148 | 83,622 | 42,074 | 41,811 | 41,728 |
| v165-1 | 0.165.1 | no points | 88,122 | 84,232 | 44,061 | 42,116 | 41,984 |
| v165-2 | 0.165.1 | no points | 81,498 | 80,972 | 40,749 | 40,486 | 40,448 |
| v165-3 | 0.165.1 | no points | 83,034 | 82,512 | 41,517 | 41,256 | 41,216 |

With 0.165.1, Splunk held no `disk_ops.total` point for the node in any of the three windows, and the query carried straight on through the upgrade.

![fix.sh side-by-side: disk_ops.total vanishes after the upgrade, the query carries on](https://abhimanyu9988.github.io/assets/posts/splunk-otel-collector-0-165-keep-disk-ops-total-charts-same/step-1.png)

## Partitions are devices too

At the end, the lab listed the node's `system.disk.operations` series as Splunk holds them:

```text
node A system.disk.operations series in Splunk (device/direction): nvme0n1/read nvme0n1/write nvme0n1p1/read nvme0n1p1/write nvme0n1p127/read nvme0n1p127/write nvme0n1p128/read nvme0n1p128/write
```

The disk `nvme0n1` and its partitions `nvme0n1p1`, `nvme0n1p127` and `nvme0n1p128` each have their own series, and the query adds them all up. The kernel's table shows what that does: in every run, the count over every device line is exactly twice the count on `nvme0n1` alone (75,118 and 37,559 in the first), so each write was counted on the disk and again on one of its partitions. `disk_ops.total` gave the same sum, which is why a chart keeps its scale when it moves to the query.

![Run v164-2: every device line is twice nvme0n1 alone](https://abhimanyu9988.github.io/assets/posts/splunk-otel-collector-0-165-keep-disk-ops-total-charts-same/step-2.png)

## Two queries for two questions

As the lab ran them, for one node:

```text
data('system.disk.operations', filter=filter('k8s.cluster.name', '<cluster>') and filter('k8s.node.name', '<node>'), rollup='delta').sum(by=['host.name'])
data('system.disk.operations', filter=filter('k8s.cluster.name', '<cluster>') and filter('k8s.node.name', '<node>') and filter('device', 'nvme0n1'), rollup='delta').sum(by=['host.name'])
```

The one-disk query read 0.6% to 0.7% above the kernel in five runs, 257 to 263 operations each time. A likely cause is the 256 test writes the lab makes just before each window opens, which the first 10 s point can include; I didn't isolate it. The first 0.165 run read 4.6% above, and the lab didn't record what ran on the node just before that window, right after the upgrade.

Device names depend on the instance, so check your own series list before you add the filter.

![First 0.165 run: no disk_ops.total points, and the 4.6% outlier](https://abhimanyu9988.github.io/assets/posts/splunk-otel-collector-0-165-keep-disk-ops-total-charts-same/step-3.png)

## Keep 10 s points through the upgrade

Chart 0.165.0 collects host metrics every minute by default. If your charts expect 10 s points, this is the setting from the lab's [values.yaml](https://github.com/Abhimanyu9988/Abhimanyu9988.github.io/blob/main/labs/splunk-otel-collector-0-165-keep-disk-ops-total-charts-same/values.yaml), the same file for both charts; the agents' rendered ConfigMaps read 10s with each:

```yaml
agent:
  config:
    receivers:
      host_metrics:
        collection_interval: 10s
```

## Try it yourself

```bash
git clone https://github.com/Abhimanyu9988/Abhimanyu9988.github.io
cd Abhimanyu9988.github.io/labs/splunk-otel-collector-0-165-keep-disk-ops-total-charts-same
export SPLUNK_REALM=us1 SPLUNK_ACCESS_TOKEN=... SPLUNK_API_TOKEN=...
export LAB_NAME=disk-lab AWS_REGION=eu-central-1
terraform init && terraform apply -var lab_name=disk-lab
./reproduce.sh   # chart 0.164.0: three runs
./fix.sh         # helm upgrade to chart 0.165.0: three runs, then all six side by side
./cleanup.sh && terraform destroy -var lab_name=disk-lab
```

Every command is in those short scripts, and the raw output of my run is in the lab's evidence folder.

## What I didn't test

- `disk_ops.pending` and `system.disk.pending_operations`: this lab measured operations only.
- Detectors: I read the sums a chart would show, not how an alert behaves.
- Other disk layouts: one EKS node, one partitioned disk, one write pattern.

## Every file in this lab

Everything above runs from these files. Open any of them to copy it, or clone the repo as shown:

- [`README.md`](https://github.com/Abhimanyu9988/Abhimanyu9988.github.io/blob/main/labs/splunk-otel-collector-0-165-keep-disk-ops-total-charts-same/README.md)
- [`check.sh`](https://github.com/Abhimanyu9988/Abhimanyu9988.github.io/blob/main/labs/splunk-otel-collector-0-165-keep-disk-ops-total-charts-same/check.sh)
- [`cleanup.sh`](https://github.com/Abhimanyu9988/Abhimanyu9988.github.io/blob/main/labs/splunk-otel-collector-0-165-keep-disk-ops-total-charts-same/cleanup.sh)
- [`clock.sh`](https://github.com/Abhimanyu9988/Abhimanyu9988.github.io/blob/main/labs/splunk-otel-collector-0-165-keep-disk-ops-total-charts-same/clock.sh)
- [`fix.sh`](https://github.com/Abhimanyu9988/Abhimanyu9988.github.io/blob/main/labs/splunk-otel-collector-0-165-keep-disk-ops-total-charts-same/fix.sh)
- [`k8s/10-io.yaml`](https://github.com/Abhimanyu9988/Abhimanyu9988.github.io/blob/main/labs/splunk-otel-collector-0-165-keep-disk-ops-total-charts-same/k8s/10-io.yaml)
- [`lib.sh`](https://github.com/Abhimanyu9988/Abhimanyu9988.github.io/blob/main/labs/splunk-otel-collector-0-165-keep-disk-ops-total-charts-same/lib.sh)
- [`main.tf`](https://github.com/Abhimanyu9988/Abhimanyu9988.github.io/blob/main/labs/splunk-otel-collector-0-165-keep-disk-ops-total-charts-same/main.tf)
- [`providers.tf`](https://github.com/Abhimanyu9988/Abhimanyu9988.github.io/blob/main/labs/splunk-otel-collector-0-165-keep-disk-ops-total-charts-same/providers.tf)
- [`reproduce.sh`](https://github.com/Abhimanyu9988/Abhimanyu9988.github.io/blob/main/labs/splunk-otel-collector-0-165-keep-disk-ops-total-charts-same/reproduce.sh)
- [`splunk.sh`](https://github.com/Abhimanyu9988/Abhimanyu9988.github.io/blob/main/labs/splunk-otel-collector-0-165-keep-disk-ops-total-charts-same/splunk.sh)
- [`values.yaml`](https://github.com/Abhimanyu9988/Abhimanyu9988.github.io/blob/main/labs/splunk-otel-collector-0-165-keep-disk-ops-total-charts-same/values.yaml)
- [`evidence/`](https://github.com/Abhimanyu9988/Abhimanyu9988.github.io/tree/main/labs/splunk-otel-collector-0-165-keep-disk-ops-total-charts-same/evidence): the raw output of my run

## Sources

- [Splunk OTel Collector CHANGELOG](https://github.com/signalfx/splunk-otel-collector/blob/main/CHANGELOG.md)
- [Splunk OTel Collector chart CHANGELOG](https://github.com/signalfx/splunk-otel-collector-chart/blob/main/CHANGELOG.md)
- [signalfx exporter: stop producing disk_ops metrics by default (contrib PR 52729)](https://github.com/open-telemetry/opentelemetry-collector-contrib/pull/52729)

Disclosure: I work at Splunk, part of Cisco. This is my personal blog; the post isn't sponsored or reviewed by my employer.

---
_I reproduced this in a disposable AWS lab. The lab code and raw output are in the repo. Drafted with AI assistance and reviewed by me._
