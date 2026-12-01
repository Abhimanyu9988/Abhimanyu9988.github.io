---
title: "Splunk OTel Collector 0.165: system.disk.operations Matches disk_ops.total"
description: "On one EKS node, the release note's system.disk.operations query matched disk_ops.total to the operation in three Splunk OTel Collector 0.164.0 runs (75,640, 72,268, 84,148), kept going on 0.165.1, and a device filter gave the disk's own count."
image: /assets/posts/splunk-otel-collector-0-165-system-disk-operations-matches/cover.png
image_alt: "Terminal output comparing disk_ops.total and system.disk.operations sums on agents 0.164 and 0.165, plus the per-device series list that includes partitions."
tags: ["opentelemetry", "splunk", "observability", "kubernetes"]
channels: []
lab: labs/splunk-otel-collector-0-165-system-disk-operations-matches
linkedin: "My disk charts moved to a new metric.\nOld: 75,640 operations. New: 75,640.\n\nSplunk OTel Collector 0.165 reports disk activity as the OpenTelemetry-native system.disk.operations. 0.164 also sent disk_ops.total, and the release note gives a SignalFlow query to replace it.\n\nI ran both versions on one EKS node: 40 s of direct 4 KiB writes, three runs each, read back from Splunk next to the kernel's own /proc/diskstats.\n\n→ The release note's query matched disk_ops.total exactly: 75,640, 72,268 and 84,148.\n→ With 0.165.1, no disk_ops.total point arrived, and the query carried on through the upgrade.\n→ Both add the disk nvme0n1 and its partitions together, so the sum was twice the disk's own operations.\n\nThe query that keeps a chart's old numbers:\ndata('system.disk.operations', rollup='delta').sum(by=['host.name'])\n\nFor the disk's own operations, add filter('device', 'nvme0n1'). It read within 0.7% of the kernel in five of six runs.\n\nWhat I took away:\n→ You can move charts before the upgrade. The query already works on 0.164.\n→ Check which devices feed your sum.\n\nI reproduced it in a throwaway AWS account. The post has every step:\n{LINKS}\n\nDo your disk charts count partitions too?\n\nI work at Splunk, part of Cisco. Views are my own.\n\n#OpenTelemetry #Splunk #Observability #showmerit"
replies: []
---
![Terminal output comparing disk_ops.total and system.disk.operations sums on agents 0.164 and 0.165, plus the per-device series list that includes partitions.](https://abhimanyu9988.github.io/assets/posts/splunk-otel-collector-0-165-system-disk-operations-matches/cover.png)

On the Splunk OTel Collector, the release note's SignalFlow query on `system.disk.operations` gave exactly the numbers `disk_ops.total` gave: **75,640, 72,268 and 84,148 operations, to the operation**, in three runs on the same EKS node, while 0.164.0 still sent both. So a chart moved to the new query kept its numbers in every window I measured, and you can move it before you upgrade.

The same runs show what that number counts. The kernel counted 37,559 operations on my one disk in the first run; both metrics said 75,640, because the disk's partitions are reported as devices next to `nvme0n1`. One device filter gives the disk's own count, within 0.7% of the kernel in five of six runs.

**TL;DR**
- Splunk OTel Collector 0.165 reports disk activity as the OpenTelemetry-native `system.disk.operations`; 0.164.0 also sent `disk_ops.total`.
- The release note's query matched `disk_ops.total` exactly in all three 0.164 runs, so existing charts keep their numbers.
- Both add the disk and its partitions together. Add `filter('device', 'nvme0n1')` when you want the disk's own operations.

## What I tested

`system.disk.operations` is the host metrics receiver's counter of reads and writes the kernel completed, one series per device and direction. 0.164.0's signalfx exporter also sent `disk_ops.total`, derived from it by its default translation rules (linked in Sources). 0.165 no longer sends it by default.

On EKS 1.34 with two t3.large nodes, I installed the Splunk OTel Collector chart 0.164.0 (agent 0.164.0), ran three runs, then ran `helm upgrade` on the same release to chart 0.165.0 (agent 0.165.1) and ran three more. One values file served both, pinning host metrics to 10 s, because chart 0.165.0 alone collects every minute by default. The chart version was the only change.

Each run, on one node: a pod read `/proc/diskstats` (the kernel's table the receiver reads), waited 20 s, wrote 4 KiB blocks with `O_DIRECT` for 40 s, waited 30 s and read it again. Then I read Splunk for that node over exactly that 90 s window.

## What you'll see: one sum on both metrics

The first 0.164 run, as the lab printed it:

```text
node A /proc/diskstats reads+writes: 75118 on every device line, 37559 on non-partition devices, 37559 on nvme0n1 alone; ...
disk_ops.total: 9 points over 1 series, sum 75640
system.disk.operations delta .sum(by=['host.name']): 9 points over 8 series (device x direction), sum 75640; device nvme0n1 only: 37820
```

All six runs, in operations over each run's window:

| Run | Agent | `disk_ops.total` | Release note's query | Query, `nvme0n1` only | Kernel, `nvme0n1` | dd writes |
| --- | --- | --- | --- | --- | --- | --- |
| v164-1 | 0.164.0 | 75,640 | 75,640 | 37,820 | 37,559 | 37,376 |
| v164-2 | 0.164.0 | 72,268 | 72,268 | 36,134 | 35,877 | 35,840 |
| v164-3 | 0.164.0 | 84,148 | 84,148 | 42,074 | 41,811 | 41,728 |
| v165-1 | 0.165.1 | no points | 88,122 | 44,061 | 42,116 | 41,984 |
| v165-2 | 0.165.1 | no points | 81,498 | 40,749 | 40,486 | 40,448 |
| v165-3 | 0.165.1 | no points | 83,034 | 41,517 | 41,256 | 41,216 |

With 0.165.1, Splunk held no `disk_ops.total` point for the node in any of the three windows, and the query carried straight on through the upgrade.

![v164-1: disk_ops.total and the query both sum to 75640](https://abhimanyu9988.github.io/assets/posts/splunk-otel-collector-0-165-system-disk-operations-matches/step-1.png)

![All six runs side by side after the upgrade to 0.165](https://abhimanyu9988.github.io/assets/posts/splunk-otel-collector-0-165-system-disk-operations-matches/step-2.png)

## Why the sum is twice the disk: partitions are devices too

At the end, the lab listed the node's `system.disk.operations` series as Splunk holds them:

```text
node A system.disk.operations series in Splunk (device/direction): nvme0n1/read nvme0n1/write nvme0n1p1/read nvme0n1p1/write nvme0n1p127/read nvme0n1p127/write nvme0n1p128/read nvme0n1p128/write
```

The disk `nvme0n1` and its partitions `nvme0n1p1`, `nvme0n1p127` and `nvme0n1p128` each have their own series, and the query adds them all up. The kernel's table shows what that does: 75,118 on every device line, exactly twice the 37,559 on `nvme0n1` alone, so each write was counted on the disk and again on one of its partitions. `disk_ops.total` gave the same sum to the operation, doubling included.

## The fix: the release note's query, plus a device filter for one disk

The release note's query keeps a chart's old numbers; the device filter answers "how busy is this disk". As the lab ran them:

```text
data('system.disk.operations', filter=filter('k8s.cluster.name', '<cluster>') and filter('k8s.node.name', '<node>'), rollup='delta').sum(by=['host.name'])
data('system.disk.operations', filter=filter('k8s.cluster.name', '<cluster>') and filter('k8s.node.name', '<node>') and filter('device', 'nvme0n1'), rollup='delta').sum(by=['host.name'])
```

The one-disk query read 0.6% to 0.7% above the kernel in five runs, 257 to 263 operations each time. A likely cause is the 256 test writes the lab makes just before each window opens, which the first 10 s point can include; I didn't isolate it. The first 0.165 run read 4.6% above, and the lab didn't record what ran on the node just before that window, right after the upgrade.

Device names depend on the instance, so check your own series list before you add the filter.

Things to plan for: chart 0.165.0 collects host metrics every minute by default. If your charts expect 10 s points, this is the one setting the lab used in both versions:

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
cd Abhimanyu9988.github.io/labs/splunk-otel-collector-0-165-system-disk-operations-matches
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

- [`README.md`](https://github.com/Abhimanyu9988/Abhimanyu9988.github.io/blob/main/labs/splunk-otel-collector-0-165-system-disk-operations-matches/README.md)
- [`check.sh`](https://github.com/Abhimanyu9988/Abhimanyu9988.github.io/blob/main/labs/splunk-otel-collector-0-165-system-disk-operations-matches/check.sh)
- [`cleanup.sh`](https://github.com/Abhimanyu9988/Abhimanyu9988.github.io/blob/main/labs/splunk-otel-collector-0-165-system-disk-operations-matches/cleanup.sh)
- [`clock.sh`](https://github.com/Abhimanyu9988/Abhimanyu9988.github.io/blob/main/labs/splunk-otel-collector-0-165-system-disk-operations-matches/clock.sh)
- [`fix.sh`](https://github.com/Abhimanyu9988/Abhimanyu9988.github.io/blob/main/labs/splunk-otel-collector-0-165-system-disk-operations-matches/fix.sh)
- [`k8s/10-io.yaml`](https://github.com/Abhimanyu9988/Abhimanyu9988.github.io/blob/main/labs/splunk-otel-collector-0-165-system-disk-operations-matches/k8s/10-io.yaml)
- [`lib.sh`](https://github.com/Abhimanyu9988/Abhimanyu9988.github.io/blob/main/labs/splunk-otel-collector-0-165-system-disk-operations-matches/lib.sh)
- [`main.tf`](https://github.com/Abhimanyu9988/Abhimanyu9988.github.io/blob/main/labs/splunk-otel-collector-0-165-system-disk-operations-matches/main.tf)
- [`providers.tf`](https://github.com/Abhimanyu9988/Abhimanyu9988.github.io/blob/main/labs/splunk-otel-collector-0-165-system-disk-operations-matches/providers.tf)
- [`reproduce.sh`](https://github.com/Abhimanyu9988/Abhimanyu9988.github.io/blob/main/labs/splunk-otel-collector-0-165-system-disk-operations-matches/reproduce.sh)
- [`splunk.sh`](https://github.com/Abhimanyu9988/Abhimanyu9988.github.io/blob/main/labs/splunk-otel-collector-0-165-system-disk-operations-matches/splunk.sh)
- [`values.yaml`](https://github.com/Abhimanyu9988/Abhimanyu9988.github.io/blob/main/labs/splunk-otel-collector-0-165-system-disk-operations-matches/values.yaml)
- [`evidence/`](https://github.com/Abhimanyu9988/Abhimanyu9988.github.io/tree/main/labs/splunk-otel-collector-0-165-system-disk-operations-matches/evidence): the raw output of my run

## Sources

- [Splunk OTel Collector CHANGELOG](https://github.com/signalfx/splunk-otel-collector/blob/main/CHANGELOG.md)
- [Splunk OTel Collector chart CHANGELOG](https://github.com/signalfx/splunk-otel-collector-chart/blob/main/CHANGELOG.md)
- [signalfx exporter default translation rules, contrib v0.164.0](https://github.com/open-telemetry/opentelemetry-collector-contrib/blob/v0.164.0/exporter/signalfxexporter/internal/translation/default_translation_rules.yaml)
- [signalfx exporter: stop producing disk_ops metrics by default (contrib PR 52729)](https://github.com/open-telemetry/opentelemetry-collector-contrib/pull/52729)

Disclosure: I work at Splunk, part of Cisco. This is my personal blog; the post isn't sponsored or reviewed by my employer.

---
_I reproduced this in a disposable AWS lab. The lab code and raw output are in the repo. Drafted with AI assistance and reviewed by me._
