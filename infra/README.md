# AWS infrastructure

Every AeroProof resource in AWS: how it is configured, how it was created, the CLI commands that
reproduce it, and how to verify it. Resources are created by hand (no Terraform: one environment,
a short project).

- **Account:** the shared course account. Never modify resources we did not create (for example
  the existing GitHub OIDC provider).
- **Region:** `eu-north-1` (Stockholm) for everything.
- **Tags:** every resource carries `Project=aeroproof` and `Owner=noam`.
- **Local development** uses none of this: `docker-compose.local.yml` runs moto instead, and
  [local/init_local_aws.py](local/init_local_aws.py) creates the same queues and bucket there.

| Resource | Name | Step |
|---|---|---|
| SQS queue (dead-letter) | `aeroproof-jobs-dlq` | 5.1 |
| SQS queue (jobs) | `aeroproof-jobs` | 5.1 |
| S3 bucket | `noam-aeroproof-documents` | 5.2 |

All commands below assume:

```bash
export AWS_REGION=eu-north-1
```

---

## SQS: `aeroproof-jobs-dlq` (dead-letter queue)

**Resource:** standard SQS queue that receives jobs that failed 3 times on `aeroproof-jobs`.
Nothing consumes it automatically: a message here is a failed job to inspect.

**Region:** `eu-north-1`
URL: `https://sqs.eu-north-1.amazonaws.com/<account-id>/aeroproof-jobs-dlq`

**Configuration:**

| Setting | Value | Why |
|---|---|---|
| `MessageRetentionPeriod` | `1209600` (14 days, the maximum) | Time to inspect failed jobs |
| `VisibilityTimeout` | `30` (default) | Not consumed by the worker |
| `SqsManagedSseEnabled` | `true` (default) | Encrypted at rest |

**Tags:** `Project=aeroproof`, `Owner=noam`

**Creation method:** AWS CLI (step 5.1). Created before the jobs queue, because the jobs queue's
redrive policy needs its ARN.

**CLI equivalent:**

```bash
DLQ_URL=$(aws sqs create-queue --queue-name aeroproof-jobs-dlq \
  --attributes MessageRetentionPeriod=1209600 \
  --tags Project=aeroproof,Owner=noam \
  --query QueueUrl --output text)
```

**Verification:**

```bash
aws sqs get-queue-attributes --queue-url "$DLQ_URL" \
  --attribute-names MessageRetentionPeriod --output json
aws sqs list-queue-tags --queue-url "$DLQ_URL" --output json
```

Expected: `"MessageRetentionPeriod": "1209600"` and both tags.

---

## SQS: `aeroproof-jobs` (jobs queue)

**Resource:** standard SQS queue between compliance-api (producer) and ai-worker (consumer).

**Region:** `eu-north-1`
URL: `https://sqs.eu-north-1.amazonaws.com/<account-id>/aeroproof-jobs`

**Configuration:**

| Setting | Value | Why |
|---|---|---|
| `VisibilityTimeout` | `900` (15 min) | After a receive, the message stays hidden this long. The worker must finish and delete it (or give it back) within that time, or SQS delivers it again |
| `RedrivePolicy.deadLetterTargetArn` | `arn:aws:sqs:eu-north-1:<account-id>:aeroproof-jobs-dlq` | Where failed jobs go |
| `RedrivePolicy.maxReceiveCount` | `3` | On the 4th receive, SQS moves the message to the DLQ instead of delivering it |
| `MessageRetentionPeriod` | `345600` (4 days, default) | |
| `SqsManagedSseEnabled` | `true` (default) | Encrypted at rest |

**Tags:** `Project=aeroproof`, `Owner=noam`

**Creation method:** AWS CLI (step 5.1)

**CLI equivalent** (needs `DLQ_URL` from the previous section, and `jq`):

```bash
DLQ_ARN=$(aws sqs get-queue-attributes --queue-url "$DLQ_URL" \
  --attribute-names QueueArn --query Attributes.QueueArn --output text)

REDRIVE=$(jq -nc --arg arn "$DLQ_ARN" '{deadLetterTargetArn: $arn, maxReceiveCount: "3"}')

QUEUE_URL=$(aws sqs create-queue --queue-name aeroproof-jobs \
  --attributes "$(jq -nc --arg r "$REDRIVE" '{VisibilityTimeout: "900", RedrivePolicy: $r}')" \
  --tags Project=aeroproof,Owner=noam \
  --query QueueUrl --output text)
```

**Verification:**

```bash
aws sqs get-queue-attributes --queue-url "$QUEUE_URL" \
  --attribute-names VisibilityTimeout RedrivePolicy --output json
aws sqs list-queue-tags --queue-url "$QUEUE_URL" --output json
```

Expected:

```json
{
    "Attributes": {
        "VisibilityTimeout": "900",
        "RedrivePolicy": "{\"deadLetterTargetArn\":\"arn:aws:sqs:eu-north-1:<account-id>:aeroproof-jobs-dlq\",\"maxReceiveCount\":3}"
    }
}
```

and both tags. (AWS returns `maxReceiveCount` as a number although it was sent as a string.)

---

## S3: `noam-aeroproof-documents`

**Resource:** private S3 bucket for the uploaded manuals (used from M2). compliance-api stores
each file here; the database keeps only its S3 key. Bucket names are global across all AWS
accounts, hence the `noam-` prefix.

**Region:** `eu-north-1`

**Configuration:** all AWS defaults for a new bucket (since 2023), nothing set by hand:

| Setting | Value |
|---|---|
| Block Public Access | all four settings `true` |
| Default encryption | SSE-S3 (`AES256`); SSE-C uploads blocked |
| Object Ownership | `BucketOwnerEnforced` (ACLs disabled) |
| Versioning | never enabled |
| Bucket policy | none: access comes from the EC2 instance role's IAM policy (step 5.5) |

Not configured, on purpose: versioning, lifecycle rules, bucket policy, CORS. The demo does not
need them.

Note: in the shared account, other students with administrator access can read this bucket.
Accepted by the owner (decisions.md, D1).

**Tags:** `Project=aeroproof`, `Owner=noam`

**Creation method:** AWS Console (step 5.2), with default settings.

**CLI equivalent:**

```bash
BUCKET=noam-aeroproof-documents

# Outside us-east-1, S3 requires LocationConstraint
aws s3api create-bucket --bucket "$BUCKET" \
  --create-bucket-configuration LocationConstraint=eu-north-1

# create-bucket cannot add tags; a separate call does
aws s3api put-bucket-tagging --bucket "$BUCKET" \
  --tagging 'TagSet=[{Key=Project,Value=aeroproof},{Key=Owner,Value=noam}]'
```

**Verification:**

```bash
aws s3api get-bucket-location     --bucket "$BUCKET" --output json
aws s3api get-public-access-block --bucket "$BUCKET" --output json
aws s3api get-bucket-encryption   --bucket "$BUCKET" --output json
aws s3api get-bucket-tagging      --bucket "$BUCKET" --output json
```

Expected: `"LocationConstraint": "eu-north-1"`; `BlockPublicAcls`, `IgnorePublicAcls`,
`BlockPublicPolicy` and `RestrictPublicBuckets` all `true`; `"SSEAlgorithm": "AES256"`; both
tags.
