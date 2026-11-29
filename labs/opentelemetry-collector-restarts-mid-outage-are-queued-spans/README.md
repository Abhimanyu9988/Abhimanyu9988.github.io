# A Collector restart in the middle of an outage: the sending queue in memory, then on disk

A gateway OpenTelemetry Collector keeps spans in its sending queue while its export target is down. This lab deletes the
gateway's pod in the middle of such an outage, as a node drain, an eviction or a rollout would, and counts what the
replacement pod still has and sends: first with the queue in memory, then with the same queue on disk (`file_storage`).
It follows the batching lab, which sized the in-memory queue in items so a 30 s outage fits, and noted that a queue on disk
also survives a restart but didn't test it.

## What runs

- EKS 1.34 with two t3.large nodes (public subnets, no NAT), the Splunk OTel Collector chart 0.163.1 as the agent.
- A gateway Collector (contrib 0.165.0) in a one-pod StatefulSet pinned to one node, exporting over OTLP to a relay
  Collector (contrib 0.165.0), which forwards to the Splunk agent on its node. Scaling the relay to 0 is the outage. A
  StatefulSet starts a deleted pod's replacement only once the old pod is gone, so two Collectors never open the same
  queue files.
- telemetrygen v0.165.0 sending 60 spans a second as single-span requests (`--batch=false`), 2 spans a trace (a parent and
  telemetrygen's default one child). Each worker logs how many traces it generated.

Four runs, one setting changed (the gateway restarts for each run, and each run has its own queue directory):

| Runs | Gateway config |
| --- | --- |
| memory-1, memory-2 | no batch processor, `sending_queue` with `sizer: items`, `queue_size: 100000`, `batch.enabled: true` (in memory) |
| disk-1, disk-2 | the same, plus `storage: file_storage`, with the `file_storage` extension on a hostPath directory of the node |

Each run: 50 s of load, the relay down from 10 s to 40 s, the gateway pod deleted at 25 s, then up to 60 s for the queue
to drain. Both configs cap the exporter's retry interval at 5 s (default 30 s), so the drain isn't measured against a long
backoff. The relay comes back at 40 s, or 2 s after the old pod is gone if that is later: with the queue in memory, a
Collector can take several seconds to shut down, and it must not send its queue on the way out.

Three counts, from three places, per run:

- **The gateway's own metrics.** A new pod's counters start at 0, so a small sidecar in the gateway pod reads the gateway's
  metrics every 0.25 s and keeps reading after SIGTERM until the gateway stops answering. Its last read is the old pod's
  final count, added to the new pod's. From these: spans accepted and sent, accepted but never sent, the queue in the old pod's final read (the read at the delete command is printed too), what the new pod brought back (its first queue read, minus what it accepted itself, plus what it
  sent), seconds from the delete to Ready, whether the drain completed (queue 0, sent no longer moving) and seconds from
  the relay's return until the queue is back at its pre-outage level.
- **The relay's file.** The relay also writes every span it receives to a file on its node, one file per relay pod. The
  lab counts the run's spans there, all of them and unique by trace and span ID, so a span delivered twice counts once.
  This is the count the pass and fail checks use.
- **Splunk APM.** The span count for the load service over each run's window, with the same count split by span kind.

The load rate is the gateway's accepted spans a second between 2 s and 10 s, before the outage, checked at 54 to 66. The
sender's own count (2 spans a trace, from each worker's log) gives the spans sent while no gateway pod was up (generated
minus accepted), which no queue setting can hold.

## Run it in your own account

Export `SPLUNK_REALM`, `SPLUNK_ACCESS_TOKEN` (ingest) and `SPLUNK_API_TOKEN` (read), and `AWS_REGION` and `LAB_NAME`, then:

```bash
terraform init && terraform apply
./reproduce.sh   # memory-1, memory-2
./fix.sh         # disk-1, disk-2, then the Splunk APM counts for all four
./cleanup.sh && terraform destroy
```

`check.sh` runs the same configs, stats script and load on Docker in a few minutes, with no AWS and no Splunk.

## Limits

One load shape (many small requests), one outage length, one restart point, two runs a config. A hostPath directory ties
the queue to one node: if the pod moves to another node, it starts with an empty queue there. A PersistentVolume follows
the pod. The disk holds the queue in bbolt files; it needs room for the largest backlog you plan for.
