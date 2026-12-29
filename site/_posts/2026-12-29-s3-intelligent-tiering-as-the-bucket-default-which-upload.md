---
title: "S3 Intelligent-Tiering as the Bucket Default: Which Upload Tools Use It"
description: "AWS's new S3 bucket default covers writes that send no storage class. Recorded on EKS: the AWS CLI, boto3, the JavaScript SDK and Terraform sent none, so the default applies; s3cmd 2.4.0 sent STANDARD on every write, and rclone 1.76.1 copied the source's class."
image: /assets/posts/s3-intelligent-tiering-as-the-bucket-default-which-upload/cover.png
image_alt: "Terminal lines showing the AWS CLI sends no storage class while s3cmd and rclone send STANDARD, and s3cmd sending INTELLIGENT_TIERING once the flag is set."
tags: ["aws", "s3", "opentelemetry", "splunk"]
channels: []
lab: labs/s3-intelligent-tiering-as-the-bucket-default-which-upload
linkedin: "s3cmd asks S3 for Standard, even with nothing set.\n\nThat matters since AWS added a new S3 feature on 29 Nov 2026: a bucket can now default to Intelligent-Tiering. The default covers every write that sends no storage class, because a class on the request wins.\n\nSo I recorded the x-amz-storage-class header from six upload tools at their newest versions, on EKS, twice: put, multipart upload and two kinds of copy (Terraform: put only):\n→ s3cmd 2.4.0: STANDARD on every put, multipart upload and copy.\n→ rclone 1.76.1: uploads send none; a server-side copy repeats the source's class.\n→ AWS CLI, boto3, the JavaScript SDK v3 and Terraform aws_s3_object: no header, so the bucket default decides.\n\nThe fix is one setting per tool:\ns3cmd put file s3://bucket/key --storage-class=INTELLIGENT_TIERING\nrclone copyto src remote:bucket/key --s3-storage-class INTELLIGENT_TIERING\n\nTakeaways:\n→ Before you rely on the bucket default, check what your scripts send.\n→ A copy can choose its own class, so test copies too.\n→ For Python, OpenTelemetry and a small boto3 hook show the class each write sent in Splunk APM.\n\nThe post has every step and the raw output:\n{LINKS}\n\nWhich upload tool does your team use most for S3?\n\nI work at Splunk, part of Cisco. Views are my own.\n\n#AWS #S3 #OpenTelemetry #showmerit"
replies: []
---
![Terminal lines showing the AWS CLI sends no storage class while s3cmd and rclone send STANDARD, and s3cmd sending INTELLIGENT_TIERING once the flag is set.](https://abhimanyu9988.github.io/assets/posts/s3-intelligent-tiering-as-the-bucket-default-which-upload/cover.png)

On 29 November 2026 AWS let S3 general purpose buckets default to Intelligent-Tiering. Turn it on and new objects that arrive without a storage class land in Intelligent-Tiering, where S3 moves them between access tiers for you.

One rule decides who gets it. AWS's API page says: "A storage class that you specify on the write request takes precedence over the bucket default." So the default covers writes that carry no `x-amz-storage-class` header. I recorded that header for six everyday upload tools, so you know which ones pick up the default as they are.

**TL;DR**
- With nothing configured, s3cmd 2.4.0 sent `x-amz-storage-class: STANDARD` on every put, multipart upload and copy, and rclone 1.76.1 copied the source object's class on a server-side copy.
- The AWS CLI, boto3, the AWS SDK for JavaScript v3 and Terraform's `aws_s3_object` sent none, so the bucket default decides.
- One flag per tool asks for Intelligent-Tiering directly.

## What you'll see: two tools name the class themselves

The tools ran in pods on EKS, at their newest releases on 29 December 2026, against moto, an S3-compatible endpoint that records every request header. Five tools made four writes each: a 64 KiB put, a 24 MiB multipart upload, a copy of the put, and a copy of an object first uploaded as Intelligent-Tiering (standing in for one the bucket default placed there). Terraform's `aws_s3_object` made one put. No tool's settings named a storage class. The header each creating request carried, run 1:

| Tool (pinned) | put 64 KiB | multipart 24 MiB | copy of a Standard object | copy of an Intelligent-Tiering object |
|---|---|---|---|---|
| AWS CLI 2.44.9 | none | none | none | none |
| boto3 1.45.9 | none | none | none | none |
| AWS SDK for JavaScript v3 3.1198.0 | none | none | none | none |
| Terraform 1.17.3, hashicorp/aws 6.75.0 | none | (no multipart) | (no copy) | (no copy) |
| rclone 1.76.1 | none | none | STANDARD | INTELLIGENT_TIERING |
| s3cmd 2.4.0 | STANDARD | STANDARD | STANDARD | STANDARD |

Selected lines from run 1 (`-` means no header was sent):

```text
aws-cp-r1 copy parts=0 - v=0 ok=1
boto3-cp-r1 copy parts=0 - v=0 ok=1
s3cmd-put-r1 put parts=0 STANDARD v=1 ok=1
s3cmd-mpu-r1 mpu parts=2 STANDARD v=1 ok=1
s3cmd-cpit-r1 copy parts=0 STANDARD v=1 ok=1
js-mpu-r1 mpu parts=5 - v=0 ok=1
rclone-cp-r1 copy parts=0 STANDARD v=1 ok=1
rclone-cpit-r1 copy parts=0 INTELLIGENT_TIERING v=2 ok=1
tf-put-r1 put parts=0 - v=0 ok=1
```

Run 2 matched run 1. A control, `aws s3 cp --storage-class INTELLIGENT_TIERING`, showed up in the record, so a missing header really means none was sent.

![reproduce.sh: header sent with no class set](https://abhimanyu9988.github.io/assets/posts/s3-intelligent-tiering-as-the-bucket-default-which-upload/step-1.png)

## Why s3cmd and rclone send one

Both come from the tools' own code. In s3cmd 2.4.0, `storage_class()` returns `'STANDARD'` unless `storage_class` is set in your config, and `put` and `cp` both send it. The run's `--dump-config` shows `storage_class = ` empty, so the STANDARD is that built-in default.

rclone uploads send no class unless you set `--s3-storage-class`, but its server-side copy repeats the source object's class: STANDARD for a Standard source, INTELLIGENT_TIERING for an Intelligent-Tiering one. That one depends on what the endpoint reports for the source, and I measured it on moto, not on S3; moto leaves the class out of HeadObject for a Standard object, as S3 does.

The other four tools leave the header out, so the bucket default applies to all their writes. The lab records requests: where an object finally lands rests on AWS's documented rule.

## The fix: ask for Intelligent-Tiering in the tool

With s3cmd, or rclone copies of Standard objects, name the class yourself. Each tool has one setting:

```bash
s3cmd put file s3://my-bucket/key --storage-class=INTELLIGENT_TIERING
rclone copyto src remote:my-bucket/key --s3-storage-class INTELLIGENT_TIERING
aws s3 cp file s3://my-bucket/key --storage-class INTELLIGENT_TIERING
```

boto3 takes `ExtraArgs={"StorageClass": "INTELLIGENT_TIERING"}`, the JavaScript SDK `StorageClass`, and Terraform `storage_class`. With each set, all 42 creating requests across both runs carried `INTELLIGENT_TIERING`.

For Python services, I traced boto3 with the OpenTelemetry botocore instrumentation (0.67b2) plus a small handler that copies the header boto3 actually sends onto the call's span:

```python
import boto3
from opentelemetry import trace
from opentelemetry.instrumentation.botocore import BotocoreInstrumentor

BotocoreInstrumentor().instrument()   # plus your usual tracer provider and exporter
s3 = boto3.client("s3")

def storage_class_on_span(request, **kwargs):
    value = request.headers.get("x-amz-storage-class", "none")
    trace.get_current_span().set_attribute("aws.s3.storage_class", value.decode() if isinstance(value, bytes) else str(value))

for op in ("PutObject", "CreateMultipartUpload", "CopyObject"):
    s3.meta.events.register(f"before-send.s3.{op}", storage_class_on_span)
```

Read back from Splunk APM, all 12 spans (put, multipart and copy, with and without the class, two runs) matched the record:

```text
unset-put-r1 trace 5e671189db10 spans=2 aws.s3.storage_class=none moto=none asked=1 matches=1
unset-mpu-r1 trace a97d3daa3eae spans=6 aws.s3.storage_class=none moto=none asked=1 matches=1
it-mpu-r1 trace 1a673dff723c spans=6 aws.s3.storage_class=INTELLIGENT_TIERING moto=INTELLIGENT_TIERING asked=1 matches=1
it-cp-r2 trace dda328c9ec88 spans=3 aws.s3.storage_class=INTELLIGENT_TIERING moto=INTELLIGENT_TIERING asked=1 matches=1
...
```

In Splunk APM, a filter on `aws.s3.storage_class` then shows which boto3 writes leave the class to the bucket default (`none`). Only boto3 was traced here; CLI jobs such as s3cmd or rclone need their logs or a check like this lab's.

![fix.sh: every creating request now carries INTELLIGENT_TIERING](https://abhimanyu9988.github.io/assets/posts/s3-intelligent-tiering-as-the-bucket-default-which-upload/step-2.png)

## Try it yourself in 20 minutes

```bash
git clone https://github.com/Abhimanyu9988/Abhimanyu9988.github.io
cd Abhimanyu9988.github.io/labs/s3-intelligent-tiering-as-the-bucket-default-which-upload
./check.sh       # free first: moto and the same tool images in Docker, both modes, both runs
export SPLUNK_REALM=us1 SPLUNK_ACCESS_TOKEN=... SPLUNK_API_TOKEN=...
export LAB_NAME=s3-it-lab AWS_REGION=eu-central-1
terraform init && terraform apply
./reproduce.sh   # each tool with nothing set, two runs, and a control
./fix.sh         # each tool's own setting, two runs, then the spans in Splunk APM
./cleanup.sh && terraform destroy
```

In my run, `reproduce.sh` took 314 s and `fix.sh` 246 s; with the one-node EKS cluster created and destroyed, the whole run took about 20 minutes. Every command is in those short scripts, and the raw output of my run is in the lab's evidence folder.

## What I didn't test

- The bucket default on a real bucket, and where objects end up: the lab records requests, not stored objects.
- Other versions of these tools, other SDKs, and sync commands such as `aws s3 sync` or `rclone sync`.
- rclone's multipart path at its own 200 MiB cutoff: the lab lowered it to 8 MiB so the 24 MiB file took that path.
- Copies above a tool's multipart threshold (8 MiB for the AWS CLI and boto3): those use CreateMultipartUpload and UploadPartCopy, a request path this lab didn't record. The copies here were of 64 KiB objects.
- Cost: objects under 128 KB are not monitored or auto-tiered by Intelligent-Tiering, so the saving depends on your object sizes.

## Every file in this lab

Everything above runs from these files. Open any of them to copy it, or clone the repo as shown:

- [`README.md`](https://github.com/Abhimanyu9988/Abhimanyu9988.github.io/blob/main/labs/s3-intelligent-tiering-as-the-bucket-default-which-upload/README.md)
- [`check.sh`](https://github.com/Abhimanyu9988/Abhimanyu9988.github.io/blob/main/labs/s3-intelligent-tiering-as-the-bucket-default-which-upload/check.sh)
- [`cleanup.sh`](https://github.com/Abhimanyu9988/Abhimanyu9988.github.io/blob/main/labs/s3-intelligent-tiering-as-the-bucket-default-which-upload/cleanup.sh)
- [`fix.sh`](https://github.com/Abhimanyu9988/Abhimanyu9988.github.io/blob/main/labs/s3-intelligent-tiering-as-the-bucket-default-which-upload/fix.sh)
- [`k8s/10-moto.yaml`](https://github.com/Abhimanyu9988/Abhimanyu9988.github.io/blob/main/labs/s3-intelligent-tiering-as-the-bucket-default-which-upload/k8s/10-moto.yaml)
- [`k8s/15-tool.yaml`](https://github.com/Abhimanyu9988/Abhimanyu9988.github.io/blob/main/labs/s3-intelligent-tiering-as-the-bucket-default-which-upload/k8s/15-tool.yaml)
- [`k8s/16-otel.yaml`](https://github.com/Abhimanyu9988/Abhimanyu9988.github.io/blob/main/labs/s3-intelligent-tiering-as-the-bucket-default-which-upload/k8s/16-otel.yaml)
- [`k8s/20-tools.yaml`](https://github.com/Abhimanyu9988/Abhimanyu9988.github.io/blob/main/labs/s3-intelligent-tiering-as-the-bucket-default-which-upload/k8s/20-tools.yaml)
- [`lib.sh`](https://github.com/Abhimanyu9988/Abhimanyu9988.github.io/blob/main/labs/s3-intelligent-tiering-as-the-bucket-default-which-upload/lib.sh)
- [`main.tf`](https://github.com/Abhimanyu9988/Abhimanyu9988.github.io/blob/main/labs/s3-intelligent-tiering-as-the-bucket-default-which-upload/main.tf)
- [`providers.tf`](https://github.com/Abhimanyu9988/Abhimanyu9988.github.io/blob/main/labs/s3-intelligent-tiering-as-the-bucket-default-which-upload/providers.tf)
- [`reproduce.sh`](https://github.com/Abhimanyu9988/Abhimanyu9988.github.io/blob/main/labs/s3-intelligent-tiering-as-the-bucket-default-which-upload/reproduce.sh)
- [`splunk.sh`](https://github.com/Abhimanyu9988/Abhimanyu9988.github.io/blob/main/labs/s3-intelligent-tiering-as-the-bucket-default-which-upload/splunk.sh)
- [`evidence/`](https://github.com/Abhimanyu9988/Abhimanyu9988.github.io/tree/main/labs/s3-intelligent-tiering-as-the-bucket-default-which-upload/evidence): the raw output of my run

## Sources

- [Amazon S3 Intelligent-Tiering as a default storage class (AWS What's New)](https://aws.amazon.com/about-aws/whats-new/2026/11/amazon-s3-intelligent-tiering-default-storage-class/)
- [PutBucketDefaultStorageClass (Amazon S3 API Reference)](https://docs.aws.amazon.com/AmazonS3/latest/API/API_PutBucketDefaultStorageClass.html)
- [How S3 Intelligent-Tiering works (Amazon S3 User Guide)](https://docs.aws.amazon.com/AmazonS3/latest/userguide/intelligent-tiering-overview.html)
- [HeadObject (Amazon S3 API Reference)](https://docs.aws.amazon.com/AmazonS3/latest/API/API_HeadObject.html)
- [s3cmd 2.4.0 S3/S3.py](https://github.com/s3tools/s3cmd/blob/v2.4.0/S3/S3.py)
- [rclone 1.76.1 backend/s3/s3.go](https://github.com/rclone/rclone/blob/v1.76.1/backend/s3/s3.go)

Disclosure: I work at Splunk, part of Cisco. This is my personal blog; the post isn't sponsored or reviewed by my employer.

---
_I reproduced this in a disposable AWS lab. The lab code and raw output are in the repo. Drafted with AI assistance and reviewed by me._
