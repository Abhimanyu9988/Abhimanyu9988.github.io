---
title: "OpenTelemetry Collector Restarts Mid-Outage: file_storage Kept the Queue"
description: "On EKS, a gateway OpenTelemetry Collector's pod was deleted mid-outage. With a file_storage sending queue, the new pod restored 1,120 and 1,095 spans and every accepted span arrived; in memory, 1,204 and 1,152 never did."
image: /assets/posts/opentelemetry-collector-restarts-mid-outage-file-storage/cover.png
image_alt: "Summary table of four runs: with the in-memory queue, 1,204 and 1,152 accepted spans never arrived and nothing was restored; with file_storage, 1,120 and 1,095 spans were restored and none were lost."
tags: ["opentelemetry", "observability", "kubernetes", "splunk"]
channels: []
lab: labs/opentelemetry-collector-restarts-mid-outage-file-storage
linkedin: "My Collector restarted in the middle of an outage.\nWas the queue still there?\n\nA gateway OpenTelemetry Collector holds spans in its sending queue while the backend is down.\nBy default that queue lives in memory.\n\nI tested it on EKS: backend down, then the gateway pod deleted mid-outage.\n60 spans a second, two runs each:\n→ queue in memory: the new pod started empty. 1,204 and 1,152 accepted spans never arrived.\n→ queue on disk: the new pod restored 1,120 and 1,095 spans, including what the old pod took while shutting down, and delivered every span it accepted.\n\nThe change is one line in the exporter, plus the file_storage extension on a directory that outlives the pod:\nsending_queue:\n  storage: file_storage\n\nWhat I took away:\n→ A queue on disk keeps what the Collector already accepted through a restart.\n→ It can't hold spans no pod accepted during the restart: 288 to 325 per run here.\n→ Give it a directory that outlives the pod, and one Collector per directory.\n\nI reproduced it in a throwaway AWS account. The post has every config and the raw counts:\n\n{LINKS}\n\nIs your gateway's queue in memory or on disk?\n\nI work at Splunk, part of Cisco. Views are my own.\n\n#OpenTelemetry #Observability #Kubernetes #showmerit"
replies: [{"url": "https://github.com/open-telemetry/opentelemetry-collector-contrib/issues/52868", "text": "A small data point from a gateway Collector (contrib 0.165.0) on EKS with a file_storage sending queue (sizer: items) on a hostPath directory: I deleted the pod about 18 s into a backend outage with 992 and 960 spans queued at the delete; the old pod kept accepting while it shut down, and its final queue was 1,120 and 1,095. The replacement logged \"Loaded queue metadata\", brought back exactly the old pod's final queue (1,120 and 1,095 spans), was Ready 17 and 14 s after the delete, and sent every accepted span once the backend returned. My backlog was small, so this says nothing about restart time with a large one. Full write-up: {POST_URL}"}]
---
![Summary table of four runs: with the in-memory queue, 1,204 and 1,152 accepted spans never arrived and nothing was restored; with file_storage, 1,120 and 1,095 spans were restored and none were lost.](https://abhimanyu9988.github.io/assets/posts/opentelemetry-collector-restarts-mid-outage-file-storage/cover.png)

When Kubernetes deleted my gateway OpenTelemetry Collector's pod in the middle of a backend outage, a sending queue on disk (`file_storage`) brought back everything the old pod was holding: **1,120 and 1,095 spans, exactly the old pod's final queue**. Every span the gateway had accepted arrived at the relay in front of Splunk, counted by trace and span ID, in both runs.

It also kept the spans the old pod took while it shut down. The pod went on accepting spans while it shut down (its last metrics read came 12.3 and 9.0 seconds after SIGTERM), so its queue grew from 992 and 960 spans to 1,120 and 1,095, and every one came back. With the same queue in memory, those spans and the whole backlog went with the pod: the replacement started empty, and 1,204 and 1,152 accepted spans never arrived.

## What I tested

A gateway Collector forwards traces to the backend. When the backend can't be reached, it keeps what it can't send in its sending queue, in memory by default.

A node drain, an eviction or a rollout can land during a backend incident. So I made both happen at once on EKS:

- telemetrygen sent spans to a gateway Collector (contrib 0.165.0), one span per request: 60 a second before the outage, measured in every run.
- About 10 seconds in, the gateway's export target went away. That's a small relay Collector, scaled to 0.
- About 30 seconds in, I deleted the gateway's pod. The script starts the delete at 25 seconds; reading the gateway first and a 1-second wait put it at 29 to 30 seconds. A one-pod StatefulSet started the replacement on the same node.
- The relay came back 40 seconds in, or 2 seconds after the old pod was gone if that was later, so the old pod couldn't send its queue on its way out.

Both configs are the queue I sized in [last week's batching lab](https://showmerit.com/abhimanyu/articles/batch-processor-deprecated-size-sending-queue-in-items/): exporter batching, `sizer: items`, `queue_size: 100000`. The only change is where the queue lives. Two runs each.

I counted three ways: the gateway's own metrics, every span the relay received (counted by trace and span ID, so a duplicate counts once), and Splunk APM.

## With the queue in memory, the replacement starts empty

The old pod took 14 and 16 seconds to shut down. A sidecar kept reading the gateway's metrics until it stopped answering. In its last read, the queue had gone from 1,073 and 1,024 spans to 16, and the gateway's sent count hadn't moved (704 and 736). The queued spans weren't sent anywhere. The lab measured that they were gone, not how the Collector let go of them while shutting down.

Across both pods, the gateway accepted 2,111 and 1,983 spans. The relay received 907 and 831.

![memory-1: old pod's queue before the delete, in its final read, and the new pod's first read](https://abhimanyu9988.github.io/assets/posts/opentelemetry-collector-restarts-mid-outage-file-storage/step-1.png)

## With file_storage, the replacement picks up the queue

With the queue on disk, the new pod's first log lines show it loading the queue:

```text
info	queue/persistent_queue.go:186	Loaded queue metadata ...
info	queue/persistent_queue.go:454	Fetching items left for dispatch by consumers ...
```

It brought back 1,120 and 1,095 spans, exactly the old pod's final queue (a difference of 0 in both runs). After the outage, the gateway sent 2,056 of 2,056 and 2,251 of 2,251 accepted spans. The relay received the same numbers, with no duplicates.

The restart took as long either way: Ready 16 and 18 seconds after the delete in memory, 17 and 14 on disk. After the relay returned, the queue was back to normal in 7 to 10 seconds in every run.

![disk-1: the new pod loads the queue and brings back 1,120 spans](https://abhimanyu9988.github.io/assets/posts/opentelemetry-collector-restarts-mid-outage-file-storage/step-2.png)

## What no queue setting can hold

Plan for this one too: 291 and 289 spans in the memory runs, 288 and 325 in the disk runs were generated by the sender and never accepted by either gateway pod. A queue only holds what the Collector has received. The sender also generated fewer than 3,000 spans in 50 seconds in every run (2,272 to 2,576); the lab didn't measure why. I didn't test what covers that gap, such as a second gateway replica or retries in the sender.

## The numbers

| Run | Sent by the app | Accepted | Queue at the delete | Queue in the old pod's final read | Brought back | Arrived at the relay | Accepted, never arrived |
| --- | --- | --- | --- | --- | --- | --- | --- |
| memory-1 | 2,402 | 2,111 | 1,073 | 16 | 0 | 907 | 1,204 |
| memory-2 | 2,272 | 1,983 | 1,024 | 16 | 0 | 831 | 1,152 |
| disk-1 | 2,344 | 2,056 | 992 | 1,120 | 1,120 | 2,056 | 0 |
| disk-2 | 2,576 | 2,251 | 960 | 1,095 | 1,095 | 2,251 | 0 |

Both configs held a similar backlog at the delete.

The lab's own summary, from the AWS run:

```text
run       rate/s generated  accepted    sent relay_unq relay_all q_before restored   ready_s acc_unsent  drain_s complete
memory-1    60.0      2402      2111     907      907      907      16       0        16      1204        7        1
memory-2    60.0      2272      1983     831      831      831      16       0        18      1152        9        1
disk-1      60.0      2344      2056    2056     2056     2056    1120    1120        17         0       10        1
disk-2      60.0      2576      2251    2251     2251     2251    1095    1095        14         0        7        1
```

Splunk APM, further down the line: 453 and 415 spans for the load service in the memory runs, 1,028 and 1,124 in the disk runs. In every run that's about half the relay's count, within 2 spans. The lab read the same count split by span kind, and both parts read 0, so it doesn't explain the factor of 2. As a relative check it agrees with the relay: disk-1 held 2.27 times as many spans as memory-1 in both counts. The program, per run window:

```text
data('spans.count', filter=filter('sf_environment', '<lab name>') and filter('sf_service', 'checkout-load'), rollup='delta').sum().publish()
```

![Lab summary of all four runs](https://abhimanyu9988.github.io/assets/posts/opentelemetry-collector-restarts-mid-outage-file-storage/step-3.png)

## Try it yourself

The disk config adds the extension and one line to the exporter:

```yaml
extensions:
  file_storage:
    directory: /var/lib/otelcol/queue/${env:LAB_RUN}
    create_directory: true
exporters:
  otlphttp:
    endpoint: http://relay:4318
    retry_on_failure:
      max_interval: 5s
    sending_queue:
      storage: file_storage
      sizer: items
      queue_size: 100000
      batch:
        enabled: true
service:
  extensions: [file_storage]
```

The Collector image runs as user 10001, so an init container hands it the node directory:

```yaml
initContainers:
  - name: queue-dir
    image: public.ecr.aws/docker/library/busybox:1.36
    command: ["sh", "-c", "chown 10001:10001 /q && ls -lnd /q"]
```

The load:

```bash
telemetrygen traces --otlp-http --otlp-endpoint=gateway.demo.svc.cluster.local:4318 --otlp-insecure \
  --batch=false --workers=4 --rate=15 --duration=50s --service=checkout-load --allow-export-failures
```

Things to plan for:

- A StatefulSet starts the replacement only after the old pod is gone, so two Collectors never open the same queue files.
- A hostPath ties the queue to one node. If the pod moves, it starts empty there. A PersistentVolume follows the pod.
- I didn't measure the disk's CPU and I/O cost.
- I capped the retry interval at 5 s in both configs so drains were comparable.
- One setup: one pod on one node, one load shape, one restart point, two runs each.

Every script and the raw output of every run are in the [lab folder](https://github.com/Abhimanyu9988/Abhimanyu9988.github.io/tree/main/labs/opentelemetry-collector-restarts-mid-outage-file-storage).

## Every file in this lab

Everything above runs from these files. Open any of them to copy it, or clone the repo as shown:

- [`README.md`](https://github.com/Abhimanyu9988/Abhimanyu9988.github.io/blob/main/labs/opentelemetry-collector-restarts-mid-outage-file-storage/README.md)
- [`check-run.sh`](https://github.com/Abhimanyu9988/Abhimanyu9988.github.io/blob/main/labs/opentelemetry-collector-restarts-mid-outage-file-storage/check-run.sh)
- [`check.sh`](https://github.com/Abhimanyu9988/Abhimanyu9988.github.io/blob/main/labs/opentelemetry-collector-restarts-mid-outage-file-storage/check.sh)
- [`cleanup.sh`](https://github.com/Abhimanyu9988/Abhimanyu9988.github.io/blob/main/labs/opentelemetry-collector-restarts-mid-outage-file-storage/cleanup.sh)
- [`fix.sh`](https://github.com/Abhimanyu9988/Abhimanyu9988.github.io/blob/main/labs/opentelemetry-collector-restarts-mid-outage-file-storage/fix.sh)
- [`k8s/20-load.yaml`](https://github.com/Abhimanyu9988/Abhimanyu9988.github.io/blob/main/labs/opentelemetry-collector-restarts-mid-outage-file-storage/k8s/20-load.yaml)
- [`k8s/30-gateway.yaml`](https://github.com/Abhimanyu9988/Abhimanyu9988.github.io/blob/main/labs/opentelemetry-collector-restarts-mid-outage-file-storage/k8s/30-gateway.yaml)
- [`k8s/40-stats.yaml`](https://github.com/Abhimanyu9988/Abhimanyu9988.github.io/blob/main/labs/opentelemetry-collector-restarts-mid-outage-file-storage/k8s/40-stats.yaml)
- [`lib.sh`](https://github.com/Abhimanyu9988/Abhimanyu9988.github.io/blob/main/labs/opentelemetry-collector-restarts-mid-outage-file-storage/lib.sh)
- [`main.tf`](https://github.com/Abhimanyu9988/Abhimanyu9988.github.io/blob/main/labs/opentelemetry-collector-restarts-mid-outage-file-storage/main.tf)
- [`measure.sh`](https://github.com/Abhimanyu9988/Abhimanyu9988.github.io/blob/main/labs/opentelemetry-collector-restarts-mid-outage-file-storage/measure.sh)
- [`providers.tf`](https://github.com/Abhimanyu9988/Abhimanyu9988.github.io/blob/main/labs/opentelemetry-collector-restarts-mid-outage-file-storage/providers.tf)
- [`reproduce.sh`](https://github.com/Abhimanyu9988/Abhimanyu9988.github.io/blob/main/labs/opentelemetry-collector-restarts-mid-outage-file-storage/reproduce.sh)
- [`restart.sh`](https://github.com/Abhimanyu9988/Abhimanyu9988.github.io/blob/main/labs/opentelemetry-collector-restarts-mid-outage-file-storage/restart.sh)
- [`splunk.sh`](https://github.com/Abhimanyu9988/Abhimanyu9988.github.io/blob/main/labs/opentelemetry-collector-restarts-mid-outage-file-storage/splunk.sh)
- [`evidence/`](https://github.com/Abhimanyu9988/Abhimanyu9988.github.io/tree/main/labs/opentelemetry-collector-restarts-mid-outage-file-storage/evidence): the raw output of my run

## Sources

- [Resiliency, OpenTelemetry Collector docs](https://opentelemetry.io/docs/collector/resiliency/)
- [Data Persistence in the OpenTelemetry Collector, Splunk Community Blog](https://community.splunk.com/t5/Community-Blog/Data-Persistence-in-the-OpenTelemetry-Collector/bc-p/753121)
- [Restart with a large file_storage backlog, opentelemetry-collector-contrib issue 52868](https://github.com/open-telemetry/opentelemetry-collector-contrib/issues/52868)

I work at Splunk, part of Cisco. Views are my own.
