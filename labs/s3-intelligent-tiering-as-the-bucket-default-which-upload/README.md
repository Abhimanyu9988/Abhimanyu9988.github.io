# S3 Intelligent-Tiering as the bucket default: which upload tools send x-amz-storage-class

Since 29 November 2026 an Amazon S3 general purpose bucket can default to S3 Intelligent-Tiering
([AWS What's New](https://aws.amazon.com/about-aws/whats-new/2026/11/amazon-s3-intelligent-tiering-default-storage-class/)).
AWS's API page says "A storage class that you specify on the write request takes precedence over the bucket default", for
PutObject, CopyObject and CreateMultipartUpload
([PutBucketDefaultStorageClass](https://docs.aws.amazon.com/AmazonS3/latest/API/API_PutBucketDefaultStorageClass.html)).
So the default only decides writes that send no `x-amz-storage-class` header. This lab records that header for six common
upload tools and four kinds of write, with nothing set and with each tool's own setting.

**The lab records requests, not stored objects.** The lab account can't set a bucket's default storage class, and nothing is
written to real S3. Where an object would land rests on AWS's rule above.

## What runs

- EKS 1.34 with one t3.large node (public subnets, no NAT), as in the presigned-URL lab this one is built from.
- **The record.** moto 5.2.7, an S3-compatible server, in a pod with its request recorder on (`k8s/10-moto.yaml`; bodies
  are dropped). `summary.py` prints one line per request that creates an object (PutObject, CreateMultipartUpload or
  CopyObject): the key, the request kind, the `x-amz-storage-class` header or `-`, and how many UploadPart requests the key got.
- **The tools**, one pod each, pinned (`k8s/20-tools.yaml`, `k8s/15-tool.yaml`), newest releases on 29 Dec 2026:
  [AWS CLI](https://github.com/aws/aws-cli/blob/v2/CHANGELOG.rst), [boto3](https://pypi.org/project/boto3/1.45.9/),
  [s3cmd](https://pypi.org/project/s3cmd/2.4.0/), [@aws-sdk/client-s3](https://www.npmjs.com/package/@aws-sdk/client-s3/v/3.1198.0),
  [rclone](https://github.com/rclone/rclone/releases/tag/v1.76.1), [Terraform](https://github.com/hashicorp/terraform/releases/tag/v1.17.3)
  and [hashicorp/aws](https://registry.terraform.io/providers/hashicorp/aws/6.75.0).

  | Tool | Version | put (64 KiB) | multipart (24 MiB) | copy, copyit | Its storage class setting |
  |---|---|---|---|---|---|
  | AWS CLI v2 | 2.44.9 | `aws s3 cp` | `aws s3 cp` | `aws s3 cp s3:// s3://` | `--storage-class` |
  | boto3 | 1.45.9 | `upload_file` | `upload_file` | `copy` | `ExtraArgs={"StorageClass": ...}` |
  | AWS SDK for JavaScript v3 | 3.1198.0 | `PutObjectCommand` | lib-storage `Upload` | `CopyObjectCommand` | `StorageClass` |
  | rclone | 1.76.1 | `copyto` | `copyto` | `copyto` (server-side) | `--s3-storage-class` |
  | s3cmd | 2.4.0 | `put` | `put` | `cp` | `--storage-class` |
  | Terraform + hashicorp/aws | 1.17.3, 6.75.0 | `aws_s3_object` | (none) | (none) | `storage_class` |

  `copy` copies the tool's own `put` (a Standard object). `copyit` copies `srcit`, an object the same tool first uploads with
  INTELLIGENT_TIERING: it stands in for an object the bucket default put in Intelligent-Tiering, and the lab checks it with
  HeadObject before using it.

  Only what the endpoint needs is changed: path-style addressing for the SDKs and the CLI (the endpoint is a plain host
  name), rclone's provider `AWS` with the bucket's virtual-hosted name mapped to the endpoint, `--s3-use-unsigned-payload=true`
  for rclone because the endpoint is plain HTTP, and rclone's upload cutoff lowered to 8 MiB so the 24 MiB file takes its
  multipart path (at rclone's own 200 MiB default it goes in one PutObject). None of these sets a storage class, and each
  tool's effective settings are printed before the runs.
- **Splunk APM**: one boto3 pod with the OpenTelemetry botocore instrumentation. A botocore `before-send` handler copies the
  `x-amz-storage-class` header boto3 is about to send onto that call's span as `aws.s3.storage_class` (`none` when it sends
  none), so the span shows what went on the wire. The spans go straight to Splunk Observability Cloud over OTLP/HTTP and are
  read back by trace ID, then compared with moto's record of the same object key. In production the same handler lets you
  filter spans on `aws.s3.storage_class` to find writes that don't leave the choice to the bucket default.

## The steps

`reproduce.sh` (no storage class set anywhere):
1. Each tool's effective settings (`effective_config`): config files, environment variable names, `s3cmd --dump-config`,
   `rclone config show`, and `terraform plan`'s `storage_class` line.
2. Every tool, runs 1 and 2: the header of each creating request (`sc_value`: 0 none, 1 STANDARD, 2 INTELLIGENT_TIERING,
   3 other) and whether it is the right request kind (`op_kind`: a multipart upload must be a CreateMultipartUpload with at
   least 2 UploadPart requests, a copy must be a CopyObject). `source_it` checks each Intelligent-Tiering source.
3. The control `aws s3 cp --storage-class INTELLIGENT_TIERING` (`capture_control`) proves the record shows a header when one is sent.

`fix.sh`: every tool again with its own setting set to INTELLIGENT_TIERING, runs 1 and 2 (`sc_explicit`); then boto3 put,
multipart and copy, with no class and with INTELLIGENT_TIERING, each its own trace, read back from Splunk APM (`span_sc`,
`span_vs_record`).

Each value is printed as `HERO_MEASURE: <id>[<tool>-<op>-r<run>]=<n>` (tools aws, boto3, js, rclone, s3cmd, tf; ops put,
mpu, cp, cpit), right under the raw line it comes from.

## Where a header comes from

Read from the pinned sources, for the article to cite:
- s3cmd 2.4.0: `storage_class()` returns `'STANDARD'` unless `storage_class` is set in the config (or `--rr`), and both the
  upload and the copy set `headers["x-amz-storage-class"] = self.storage_class()`
  ([S3/S3.py](https://github.com/s3tools/s3cmd/blob/v2.4.0/S3/S3.py)).
- rclone 1.76.1: a server-side copy sets the request's storage class from the source object's
  (`req.StorageClass = types.StorageClass(*srcObj.storageClass)` in
  [backend/s3/s3.go](https://github.com/rclone/rclone/blob/v1.76.1/backend/s3/s3.go)); an upload sets one only when
  `--s3-storage-class` is set.

## Run it yourself

Free, on any machine with Docker: `bash check.sh` runs moto and the same tool images as containers with the same `tool.sh`,
both modes, both runs, and prints what each tool sends with nothing set.

On AWS: `terraform init && terraform apply`, export `AWS_REGION`, `LAB_NAME`, `SPLUNK_REALM`, `SPLUNK_ACCESS_TOKEN`
(ingest) and `SPLUNK_API_TOKEN` (API read), then `bash reproduce.sh`, `bash fix.sh`, `bash cleanup.sh` and
`terraform destroy`. A bucket's own default is set with PutBucketDefaultStorageClass (see the API page above); this lab
doesn't call it.

## Limits

- The default itself is not run, and no object is written to real S3 (see above).
- Headers are recorded on moto because only an endpoint we run can show every request header. A tool picks the header before
  the endpoint answers, with one exception measured here: rclone's copy reads the source's class first. moto returns the
  source's class the way S3 documents it ("Amazon S3 returns this header for all objects except for S3 Standard storage class
  objects", [HeadObject](https://docs.aws.amazon.com/AmazonS3/latest/API/API_HeadObject.html)), and INTELLIGENT_TIERING for
  `srcit`; the lab prints both.
- Objects under 128 KB are not monitored or auto-tiered by Intelligent-Tiering
  ([AWS docs](https://docs.aws.amazon.com/AmazonS3/latest/userguide/intelligent-tiering-overview.html)). The lab doesn't
  measure a bill.
- Six tools at one pinned version each; other versions, SDKs and sync tools are not run.
