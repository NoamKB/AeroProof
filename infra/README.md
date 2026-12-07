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
| ECR repository | `aeroproof/compliance-api` | 5.3 |
| ECR repository | `aeroproof/ai-worker` | 5.3 |
| VPC subnet | `aeroproof-db-1a` | 5.4 |
| RDS DB subnet group | `aeroproof-db-subnet-group` | 5.4 |
| Security group (EC2) | `aeroproof-app-sg` | 5.4 |
| Security group (RDS) | `aeroproof-db-sg` | 5.4 |
| RDS PostgreSQL instance | `aeroproof-db` | 5.4 |
| IAM role (created by the Console for RDS) | `rds-monitoring-role` | 5.4 |
| IAM role + instance profile (EC2) | `aeroproof-ec2-role` | 5.5a |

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

---

## ECR: `aeroproof/compliance-api` and `aeroproof/ai-worker`

**Resource:** two private ECR repositories, one per service image. CD builds the images and
pushes them here; EC2 pulls them for `docker compose up`.

**Region:** `eu-north-1`
Registry: `<account-id>.dkr.ecr.eu-north-1.amazonaws.com` (the `IMAGE_REGISTRY` value in
`.env`). Image URIs: `<registry>/aeroproof/compliance-api:<git sha>` and
`<registry>/aeroproof/ai-worker:<git sha>`.

**Configuration** (same for both):

| Setting | Value | Why |
|---|---|---|
| `imageTagMutability` | `IMMUTABLE` | A tag, once pushed, can never point to a different image: the git SHA tag always means exactly that commit. Consequence for CD: never push a moving tag such as `latest`, and pushing the same SHA twice (a re-run deploy) fails, so CD must skip the push when the tag already exists |
| `imageScanningConfiguration.scanOnPush` | `true` | Basic vulnerability scan of each pushed image (free) |
| `encryptionConfiguration` | `AES256` (default) | Encrypted at rest |
| Lifecycle policy | none | Storage is small for the demo |
| Repository policy | none: push access comes from the GitHub OIDC role (step 5.6), pull access from the EC2 instance role (step 5.5) | |

**Tags:** `Project=aeroproof`, `Owner=noam`

**Creation method:** AWS Console (step 5.3); tags added in the Console after creation.

**CLI equivalent:**

```bash
for repo in aeroproof/compliance-api aeroproof/ai-worker; do
  aws ecr create-repository --repository-name "$repo" \
    --image-tag-mutability IMMUTABLE \
    --image-scanning-configuration scanOnPush=true \
    --encryption-configuration encryptionType=AES256 \
    --tags Key=Project,Value=aeroproof Key=Owner,Value=noam
done
```

**Verification:**

```bash
aws ecr describe-repositories \
  --repository-names aeroproof/compliance-api aeroproof/ai-worker \
  --query 'repositories[].[repositoryName, imageTagMutability, imageScanningConfiguration.scanOnPush, encryptionConfiguration.encryptionType]' \
  --output table

for repo in aeroproof/compliance-api aeroproof/ai-worker; do
  aws ecr list-tags-for-resource --output json \
    --resource-arn "$(aws ecr describe-repositories --repository-names "$repo" \
      --query 'repositories[0].repositoryArn' --output text)"
done
```

Expected: both repositories with `IMMUTABLE`, `True`, `AES256`; each with the tags
`Project=aeroproof` and `Owner=noam`.

---

## VPC subnet: `aeroproof-db-1a`

**Resource:** a subnet of our own in the account's default VPC. It exists only to give the RDS
subnet group a second Availability Zone: RDS requires subnets in at least 2 AZs, even for a
single-AZ instance, and the shared default VPC had only one subnet (`eu-north-1c`). The existing
default subnet was not changed.

**Region:** `eu-north-1`, Availability Zone `eu-north-1a`
Subnet ID: `subnet-0c1f3645cb81e2523`, in the default VPC `vpc-0b0d9c1577cecee42`
(`172.31.0.0/16`).

**Configuration:**

| Setting | Value | Why |
|---|---|---|
| CIDR | `172.31.16.0/20` | Free range next to the default subnet (`172.31.0.0/20`) |
| Auto-assign public IPv4 | off (`MapPublicIpOnLaunch=false`) | Nothing in it should be reachable from the internet |
| Route table | the VPC's main route table (implicit association) | Unchanged shared setup |

**Tags:** `Name=aeroproof-db-1a`, `Project=aeroproof`, `Owner=noam`

**Creation method:** AWS Console (step 5.4).

**CLI equivalent:**

```bash
VPC_ID=vpc-0b0d9c1577cecee42   # the account's default VPC in eu-north-1

aws ec2 create-subnet --vpc-id "$VPC_ID" \
  --availability-zone eu-north-1a --cidr-block 172.31.16.0/20 \
  --tag-specifications 'ResourceType=subnet,Tags=[{Key=Name,Value=aeroproof-db-1a},{Key=Project,Value=aeroproof},{Key=Owner,Value=noam}]'
```

**Verification:**

```bash
aws ec2 describe-subnets --filters Name=tag:Name,Values=aeroproof-db-1a \
  --query 'Subnets[].[SubnetId,VpcId,AvailabilityZone,CidrBlock,MapPublicIpOnLaunch]' --output text
```

Expected: one subnet in `vpc-0b0d9c1577cecee42`, `eu-north-1a`, `172.31.16.0/20`, `False`.

---

## RDS DB subnet group: `aeroproof-db-subnet-group`

**Resource:** the list of subnets RDS may place the database in.

**Region:** `eu-north-1`, VPC `vpc-0b0d9c1577cecee42` (default)

**Configuration:**

| Subnet | AZ | Owner |
|---|---|---|
| `subnet-0c1f3645cb81e2523` (`aeroproof-db-1a`) | `eu-north-1a` | ours |
| `subnet-01b66ec524611fa0e` | `eu-north-1c` | the default VPC's subnet (shared, unchanged) |

Description: `Subnet group for AeroProof PostgreSQL RDS`.

**Tags:** `Project=aeroproof`, `Owner=noam`

**Creation method:** AWS Console (step 5.4).

**CLI equivalent:**

```bash
aws rds create-db-subnet-group --db-subnet-group-name aeroproof-db-subnet-group \
  --db-subnet-group-description "Subnet group for AeroProof PostgreSQL RDS" \
  --subnet-ids subnet-0c1f3645cb81e2523 subnet-01b66ec524611fa0e \
  --tags Key=Project,Value=aeroproof Key=Owner,Value=noam
```

**Verification:**

```bash
aws rds describe-db-subnet-groups --db-subnet-group-name aeroproof-db-subnet-group \
  --query 'DBSubnetGroups[0].[SubnetGroupStatus, Subnets[].[SubnetIdentifier,SubnetAvailabilityZone.Name,SubnetStatus]]' \
  --output json
aws rds list-tags-for-resource --output json \
  --resource-name "$(aws rds describe-db-subnet-groups --db-subnet-group-name aeroproof-db-subnet-group \
    --query 'DBSubnetGroups[0].DBSubnetGroupArn' --output text)"
```

Expected: status `Complete`; both subnets (`eu-north-1a`, `eu-north-1c`) `Active`; the tags
`Project=aeroproof` and `Owner=noam`.

---

## Security groups: `aeroproof-app-sg` and `aeroproof-db-sg`

**Resource:** two security groups (stateful firewalls attached to a resource). The database rule
references the app security group instead of an IP address: whatever carries
`aeroproof-app-sg` (the EC2 instance, step 5.5) can reach Postgres, and nothing else can, not
even a laptop with the password.

**Region:** `eu-north-1`, default VPC `vpc-0b0d9c1577cecee42`

**Configuration:**

| Security group | ID | Inbound | Outbound |
|---|---|---|---|
| `aeroproof-app-sg` (EC2) | `sg-030ab932577071423` | none yet (port 80 is added in step 5.5) | all (default): EC2 must reach ECR, SQS, S3, SSM and RDS |
| `aeroproof-db-sg` (RDS) | `sg-0f9812c913d9fc427` | TCP 5432 from `aeroproof-app-sg` only | all (default) |

**Tags:** `Name=<group name>`, `Project=aeroproof`, `Owner=noam`

**Creation method:** AWS CLI (step 5.4).

**CLI equivalent:**

```bash
VPC_ID=vpc-0b0d9c1577cecee42
TAGS='{Key=Project,Value=aeroproof},{Key=Owner,Value=noam}'

APP_SG=$(aws ec2 create-security-group --group-name aeroproof-app-sg \
  --description "AeroProof EC2 app host" --vpc-id "$VPC_ID" \
  --tag-specifications "ResourceType=security-group,Tags=[{Key=Name,Value=aeroproof-app-sg},$TAGS]" \
  --query GroupId --output text)

DB_SG=$(aws ec2 create-security-group --group-name aeroproof-db-sg \
  --description "AeroProof RDS, Postgres from the app host only" --vpc-id "$VPC_ID" \
  --tag-specifications "ResourceType=security-group,Tags=[{Key=Name,Value=aeroproof-db-sg},$TAGS]" \
  --query GroupId --output text)

aws ec2 authorize-security-group-ingress --group-id "$DB_SG" \
  --protocol tcp --port 5432 --source-group "$APP_SG"
```

**Verification:**

```bash
aws ec2 describe-security-groups --filters 'Name=group-name,Values=aeroproof-*' \
  --query 'SecurityGroups[].{name:GroupName,id:GroupId,inbound:IpPermissions}' --output json
```

Expected: `aeroproof-app-sg` with no inbound rules; `aeroproof-db-sg` with one rule, TCP
5432–5432, `UserIdGroupPairs` → the `aeroproof-app-sg` ID, and no `IpRanges`.

---

## RDS: `aeroproof-db` (PostgreSQL 16)

**Resource:** the production database. Reachable only from inside the VPC, from resources
carrying `aeroproof-app-sg`; it has no public IP. Local development and CI use
`pgvector/pgvector:pg16` in Docker instead.

**Region:** `eu-north-1`, Availability Zone `eu-north-1c` (the AZ the EC2 instance will use:
lower latency, no cross-AZ traffic charge).
Endpoint: `aeroproof-db.<id>.eu-north-1.rds.amazonaws.com:5432`; it goes into `DATABASE_URL` in
the EC2 `.env`.

**Configuration:**

| Setting | Value | Why |
|---|---|---|
| Engine | PostgreSQL `16.16` | Same major version as local `pgvector/pgvector:pg16` |
| Class | `db.t4g.micro` | Smallest that works |
| Storage | 20 GB gp3 (3000 IOPS, 125 MiB/s baseline), encrypted (AWS-managed KMS key), no storage autoscaling | 20 GB is the gp3 minimum |
| Database / master user | `aeroproof` / `aeroproof` | Same names as local |
| Master password | self-managed (not in Secrets Manager); 48 hex chars from `openssl rand -hex 24`, kept in the owner's password manager | Hex is URL-safe in `DATABASE_URL`. A Secrets Manager-managed password rotates and would break the fixed `.env` |
| Network | subnet group `aeroproof-db-subnet-group`, security group `aeroproof-db-sg`, not publicly accessible, single-AZ | |
| Backups | 1 day retention, window 05:26–05:56 UTC; tags copied to snapshots | Minimum automated backup |
| Deletion protection | on | Guards against deleting it by mistake. To delete: turn it off first (`modify-db-instance --no-deletion-protection`) |
| Auto minor version upgrade | off | No surprise upgrade restarts before the demo |
| Maintenance window | Fri 23:41 – Sat 00:11 UTC | Console default |
| Parameter / option group | `default.postgres16` / `default:postgres-16` | |
| Performance Insights / Database Insights | on, standard mode, 7-day retention | Console default; the 7-day tier is free |
| Enhanced Monitoring | every 60 s, role `rds-monitoring-role` | Console default |
| Log export to CloudWatch | `postgresql` | Console default; useful for debugging |
| Estimated cost | about $14/month (owner's estimate) | |

**pgvector:** the `vector` extension is **not** created by hand. The first Alembic migration
(M2) runs `CREATE EXTENSION IF NOT EXISTS vector`, so local, CI and RDS get it the same way
(decision D7, 2026-12-07). The master user (`rds_superuser`) is allowed to create it. Step 5.5
checks from EC2 that RDS offers the extension.

**Tags:** `Project=aeroproof`, `Owner=noam`

**Creation method:** AWS Console (step 5.4).

**CLI equivalent** (needs `DB_SG` from the security groups section):

```bash
DB_PASSWORD=$(openssl rand -hex 24)
echo "$DB_PASSWORD"     # save in a password manager now: there is no other copy

aws rds create-db-instance \
  --db-instance-identifier aeroproof-db \
  --engine postgres --engine-version 16.16 \
  --db-instance-class db.t4g.micro \
  --allocated-storage 20 --storage-type gp3 --storage-encrypted \
  --db-name aeroproof \
  --master-username aeroproof --master-user-password "$DB_PASSWORD" \
  --db-subnet-group-name aeroproof-db-subnet-group \
  --vpc-security-group-ids "$DB_SG" \
  --availability-zone eu-north-1c \
  --no-publicly-accessible --no-multi-az \
  --backup-retention-period 1 --copy-tags-to-snapshot \
  --deletion-protection \
  --no-auto-minor-version-upgrade \
  --enable-performance-insights \
  --monitoring-interval 60 \
  --monitoring-role-arn "arn:aws:iam::<account-id>:role/rds-monitoring-role" \
  --enable-cloudwatch-logs-exports postgresql \
  --tags Key=Project,Value=aeroproof Key=Owner,Value=noam

unset DB_PASSWORD
aws rds wait db-instance-available --db-instance-identifier aeroproof-db
```

**Verification:**

```bash
aws rds describe-db-instances --db-instance-identifier aeroproof-db --output json \
  --query 'DBInstances[0].{status:DBInstanceStatus,engine:EngineVersion,class:DBInstanceClass,az:AvailabilityZone,public:PubliclyAccessible,encrypted:StorageEncrypted,storage:[StorageType,AllocatedStorage],db:DBName,user:MasterUsername,sg:VpcSecurityGroups[].VpcSecurityGroupId,deletionProtection:DeletionProtection,backupRetention:BackupRetentionPeriod,secret:MasterUserSecret,endpoint:Endpoint.Address}'
```

Expected: `available`, `16.16`, `db.t4g.micro`, `eu-north-1c`, `public: false`,
`encrypted: true`, `["gp3", 20]`, `aeroproof` / `aeroproof`, `["sg-0f9812c913d9fc427"]`,
deletion protection `true`, backup retention `1`, `secret: null` (self-managed password), and an
endpoint ending in `.eu-north-1.rds.amazonaws.com`.

---

## IAM role: `rds-monitoring-role` (side effect of the RDS Console wizard)

**Resource:** the role RDS Enhanced Monitoring uses to send OS metrics to CloudWatch Logs. The
Console created it automatically when `aeroproof-db` was created with Enhanced Monitoring on
(2026-12-07 19:11 UTC). It is account-wide, has the Console's standard name, and is untagged:
other students' databases may start using it too, so **do not delete it** when tearing down
AeroProof.

**Region:** global (IAM)

**Configuration:** trusted by `monitoring.rds.amazonaws.com`, with the AWS managed policy
`AmazonRDSEnhancedMonitoringRole`.

**Creation method:** AWS Console (automatic, during RDS creation).

**CLI equivalent** (only needed if Enhanced Monitoring is wanted and the role does not exist):

```bash
aws iam create-role --role-name rds-monitoring-role \
  --assume-role-policy-document '{"Version":"2012-10-17","Statement":[{"Effect":"Allow","Principal":{"Service":"monitoring.rds.amazonaws.com"},"Action":"sts:AssumeRole"}]}'
aws iam attach-role-policy --role-name rds-monitoring-role \
  --policy-arn arn:aws:iam::aws:policy/service-role/AmazonRDSEnhancedMonitoringRole
```

**Verification:**

```bash
aws iam get-role --role-name rds-monitoring-role --query 'Role.AssumeRolePolicyDocument' --output json
aws iam list-attached-role-policies --role-name rds-monitoring-role --output json
```

---

## IAM role and instance profile: `aeroproof-ec2-role`

**Resource:** the role the EC2 app host runs as, and the instance profile that attaches it to
the instance. Both containers get short-lived, auto-rotated credentials for it from the instance
metadata service (IMDS); no AWS keys are stored anywhere. The Console created the instance
profile with the same name as the role.

**Region:** global (IAM). The permissions point at `eu-north-1` resources.

**Configuration:**

| Part | Value |
|---|---|
| Trust policy | only `ec2.amazonaws.com` may assume it: [iam/ec2-trust-policy.json](iam/ec2-trust-policy.json) |
| Managed policy | `AmazonSSMManagedInstanceCore`: lets SSM manage the instance (Run Command for CD, Session Manager instead of SSH) |
| Inline policy `aeroproof-app` | [iam/ec2-app-policy.json](iam/ec2-app-policy.json) (`ACCOUNT_ID` is replaced when applied) |
| Max session duration | 1 hour (default) |

What `aeroproof-app` allows, each statement scoped to our resources:

| Sid | Allows |
|---|---|
| `EcrLogin` | `ecr:GetAuthorizationToken` (cannot be scoped: it is account-wide by design) |
| `EcrPullOurImages` | pull from `aeroproof/compliance-api` and `aeroproof/ai-worker` only |
| `DocumentsBucketList`, `DocumentsReadWrite` | list, get and put objects in `noam-aeroproof-documents` only |
| `JobsQueue` | send, receive, delete, change visibility, read attributes on `aeroproof-jobs` only |
| `ReadAppConfig` | `ssm:GetParameter` on `/aeroproof/prod/*` (the production `.env`, decision D8) |
| `DenyParametersOutsideOurPath` | **explicit Deny** of parameter reads outside `/aeroproof/prod/*` |

Why the Deny: `AmazonSSMManagedInstanceCore` allows `ssm:GetParameter(s)` on `*`, and IAM
Allows add up, so `ReadAppConfig` alone would not limit anything: the instance could read every
parameter in the shared account. An explicit Deny always wins over an Allow. It blocks only
parameter reads; the SSM agent, Run Command and Session Manager use other actions and keep
working. It would break SSM features that read parameters from the instance (State Manager,
Patch Manager, Distributor, public `/aws/service/*` parameters), which AeroProof does not use.

**Accepted limitation:** both containers share this role, so the worker could technically use
the bucket, the queue and `/aeroproof/prod/env` (including `DATABASE_URL`). Enforced by code and
configuration instead (the worker container receives only `API_BASE_URL`, `AWS_REGION`,
`SQS_QUEUE_URL`). See docs/decisions.md, R11.

**Tags:** role and instance profile: `Project=aeroproof`, `Owner=noam`

**Creation method:** role and instance profile: AWS Console (step 5.5a), with the
`AmazonSSMManagedInstanceCore` policy. Inline policy and instance-profile tags: AWS CLI.

**CLI equivalent** (from the repo root):

```bash
ACCOUNT_ID=$(aws sts get-caller-identity --query Account --output text)

aws iam create-role --role-name aeroproof-ec2-role \
  --description "AeroProof EC2 app host: ECR pull, S3 documents, SQS jobs, SSM" \
  --assume-role-policy-document file://infra/iam/ec2-trust-policy.json \
  --tags Key=Project,Value=aeroproof Key=Owner,Value=noam

aws iam attach-role-policy --role-name aeroproof-ec2-role \
  --policy-arn arn:aws:iam::aws:policy/AmazonSSMManagedInstanceCore

aws iam put-role-policy --role-name aeroproof-ec2-role --policy-name aeroproof-app \
  --policy-document "$(sed "s/ACCOUNT_ID/${ACCOUNT_ID}/g" infra/iam/ec2-app-policy.json)"

aws iam create-instance-profile --instance-profile-name aeroproof-ec2-role \
  --tags Key=Project,Value=aeroproof Key=Owner,Value=noam
aws iam add-role-to-instance-profile \
  --instance-profile-name aeroproof-ec2-role --role-name aeroproof-ec2-role
```

To change the inline policy later: edit the JSON file, then run `put-role-policy` again (it
replaces the stored version).

**Verification:**

```bash
aws iam list-attached-role-policies --role-name aeroproof-ec2-role --output json
aws iam list-role-policies --role-name aeroproof-ec2-role --output json
aws iam get-instance-profile --instance-profile-name aeroproof-ec2-role \
  --query 'InstanceProfile.Roles[].RoleName' --output text

# The stored inline policy matches the file
diff <(aws iam get-role-policy --role-name aeroproof-ec2-role --policy-name aeroproof-app \
        --query PolicyDocument --output json | jq -S .) \
     <(sed "s/ACCOUNT_ID/${ACCOUNT_ID}/g" infra/iam/ec2-app-policy.json | jq -S .) && echo identical

# Effective Parameter Store access (simulated, changes nothing)
aws iam simulate-principal-policy \
  --policy-source-arn "arn:aws:iam::${ACCOUNT_ID}:role/aeroproof-ec2-role" \
  --action-names ssm:GetParameter \
  --resource-arns "arn:aws:ssm:eu-north-1:${ACCOUNT_ID}:parameter/aeroproof/prod/env" \
                  "arn:aws:ssm:eu-north-1:${ACCOUNT_ID}:parameter/someone-else/secret" \
  --query 'EvaluationResults[].ResourceSpecificResults[].[EvalResourceName,EvalResourceDecision]' \
  --output text
```

Expected: `AmazonSSMManagedInstanceCore` attached; inline policy `aeroproof-app`; the instance
profile contains `aeroproof-ec2-role`; `identical`; our parameter `allowed`, the other one
`explicitDeny`.
