# AWS infrastructure

Every AeroProof resource in AWS: how it is configured, how it was created, the CLI commands that
reproduce it, and how to verify it. Resources are created by hand (no Terraform: one environment,
a short project).

- **Account:** the shared course account. Never modify resources we did not create (for example
  the existing GitHub OIDC provider).
- **Region:** `eu-north-1` (Stockholm) for everything, except the CloudFront certificate (ACM in
  `us-east-1`, which CloudFront requires); CloudFront and Route 53 are global.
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
| ECR repository | `aeroproof/frontend` | M8 |
| VPC subnet | `aeroproof-db-1a` | 5.4 |
| RDS DB subnet group | `aeroproof-db-subnet-group` | 5.4 |
| Security group (EC2) | `aeroproof-app-sg` | 5.4 |
| Security group (RDS) | `aeroproof-db-sg` | 5.4 |
| RDS PostgreSQL instance | `aeroproof-db` | 5.4 |
| IAM role (created by the Console for RDS) | `rds-monitoring-role` | 5.4 |
| IAM role + instance profile (EC2) | `aeroproof-ec2-role` | 5.5a |
| EC2 instance (+ root volume) | `aeroproof-app` | 5.5b |
| Elastic IP | `aeroproof-app-eip` | 5.5b |
| SSM parameter (SecureString) | `/aeroproof/prod/env` | 5.5c |
| IAM role (GitHub Actions CD, OIDC) | `aeroproof-github-cd` | 5.6 |
| CloudFront distribution | `aeroproof-cdn` (`E3AJQ61VXBUP8A`) | M9 |
| Route 53 domain + hosted zone | `reguair.com` (`Z0031852EQN5603ZEUPS`) | R24 |
| ACM certificate (`us-east-1`) | `reguair.com`, `www.reguair.com` | R24 |
| CloudWatch alarm | `aeroproof-dlq-not-empty` | M9 |
| RDS manual snapshot | `aeroproof-db-pre-m9-reset` (the database before the M9 reset; synthetic data only, deletable after the demo) | M9 |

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

## ECR: `aeroproof/compliance-api`, `aeroproof/ai-worker` and `aeroproof/frontend`

**Resource:** three private ECR repositories, one per service image (`aeroproof/frontend` added in M8). CD builds the images and
pushes them here; EC2 pulls them for `docker compose up`.

**Region:** `eu-north-1`
Registry: `<account-id>.dkr.ecr.eu-north-1.amazonaws.com` (the `ECR_REGISTRY` GitHub variable;
`docker login` uses it). Image URIs: `<registry>/aeroproof/compliance-api:<git sha>` and
`<registry>/aeroproof/ai-worker:<git sha>`, `<registry>/aeroproof/frontend:<git sha>`. On EC2, `.env` holds `IMAGE_REGISTRY=<registry>/aeroproof`
(registry plus namespace: everything before `/<service>` in `docker-compose.yml`).

**Configuration** (same for all three):

| Setting | Value | Why |
|---|---|---|
| `imageTagMutability` | `IMMUTABLE` | A tag, once pushed, can never point to a different image: the git SHA tag always means exactly that commit. Consequence for CD: never push a moving tag such as `latest`, and pushing the same SHA twice (a re-run deploy) fails, so CD must skip the push when the tag already exists |
| `imageScanningConfiguration.scanOnPush` | `true` | Basic vulnerability scan of each pushed image (free) |
| `encryptionConfiguration` | `AES256` (default) | Encrypted at rest |
| Lifecycle policy | none | Storage is small for the demo |
| Repository policy | none: push access comes from the GitHub OIDC role (step 5.6), pull access from the EC2 instance role (step 5.5) | |

**Tags:** `Project=aeroproof`, `Owner=noam`

**Creation method:** AWS Console (step 5.3); tags added in the Console after creation. `aeroproof/frontend`: AWS CLI (M8), the command below.

**CLI equivalent:**

```bash
for repo in aeroproof/compliance-api aeroproof/ai-worker aeroproof/frontend; do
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
  --repository-names aeroproof/compliance-api aeroproof/ai-worker aeroproof/frontend \
  --query 'repositories[].[repositoryName, imageTagMutability, imageScanningConfiguration.scanOnPush, encryptionConfiguration.encryptionType]' \
  --output table

for repo in aeroproof/compliance-api aeroproof/ai-worker aeroproof/frontend; do
  aws ecr list-tags-for-resource --output json \
    --resource-arn "$(aws ecr describe-repositories --repository-names "$repo" \
      --query 'repositories[0].repositoryArn' --output text)"
done
```

Expected: all three repositories with `IMMUTABLE`, `True`, `AES256`; each with the tags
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
| `aeroproof-app-sg` (EC2) | `sg-030ab932577071423` | TCP 80 from the CloudFront origin-facing prefix list `com.amazonaws.global.cloudfront.origin-facing` (`pl-fab65393`) only, since M9 (step 5.5b–M8: from `0.0.0.0/0`). No port 22: access is through SSM | all (default): EC2 must reach ECR, SQS, S3, SSM and RDS |
| `aeroproof-db-sg` (RDS) | `sg-0f9812c913d9fc427` | TCP 5432 from `aeroproof-app-sg` only | all (default) |

**Tags:** `Name=<group name>`, `Project=aeroproof`, `Owner=noam`

**Creation method:** AWS CLI (groups and the 5432 rule: step 5.4; the port 80 rule: step 5.5b).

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

# M9: port 80 from CloudFront only (the prefix list counts as about 55 rules of the group's 60)
aws ec2 authorize-security-group-ingress --group-id "$APP_SG" \
  --ip-permissions 'IpProtocol=tcp,FromPort=80,ToPort=80,PrefixListIds=[{PrefixListId=pl-fab65393,Description=CloudFront origin-facing only}]'
```

Until M9 the port 80 rule was `IpRanges=[{CidrIp=0.0.0.0/0}]`; M9 added the prefix-list rule, then
removed that one with `aws ec2 revoke-security-group-ingress --group-id "$APP_SG" --protocol tcp --port 80 --cidr 0.0.0.0/0`.

**Verification:**

```bash
aws ec2 describe-security-groups --filters 'Name=group-name,Values=aeroproof-*' \
  --query 'SecurityGroups[].{name:GroupName,id:GroupId,inbound:IpPermissions}' --output json
```

Expected: `aeroproof-app-sg` with one rule, TCP 80–80 from `PrefixListIds` `pl-fab65393` and no `IpRanges`; `aeroproof-db-sg` with one rule, TCP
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
(decisions.md R6, 2026-12-07). The master user (`rds_superuser`) is allowed to create it. Step 5.5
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
| `ReadAppConfig` | `ssm:GetParameter` on `/aeroproof/prod/*` (the production `.env`, decisions.md R13) |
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
replaces the stored version). M8 added `aeroproof/frontend` to the pull statement this way.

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

---

## EC2: `aeroproof-app` (the app host)

**Resource:** the single instance that runs the containers with Docker Compose. It holds no
state: all data is in RDS and S3, the images are in ECR and the config is in Parameter Store, so
it can be rebuilt. No key pair and no SSH: commands and shell sessions go through SSM.

**Region:** `eu-north-1`, Availability Zone `eu-north-1c` (same AZ as RDS)
Instance ID: `i-09dcdf81daba8fa24`; private IP `172.31.7.67`; public IP: the Elastic IP below.

**Configuration:**

| Setting | Value | Why |
|---|---|---|
| AMI | Amazon Linux 2023, x86_64, resolved at launch from `/aws/service/ami-amazon-linux-latest/al2023-ami-kernel-default-x86_64` (`ami-05b026c6eac63e77b`, `al2023-ami-2023.12.20261204.0`) | SSM agent and AWS CLI preinstalled; x86 because CI builds x86 images |
| Type | `t3.medium` (2 vCPU, 4 GiB), CPU credits `standard` | Owner decision (decisions.md R13). Standard credits: sustained high CPU is throttled, not billed extra (`t3` defaults to unlimited) |
| Subnet | `subnet-01b66ec524611fa0e` (default, `eu-north-1c`) | Gets a public IP at launch, needed at first boot to download packages (no NAT) |
| Security group | `aeroproof-app-sg` | |
| IAM instance profile | `aeroproof-ec2-role` | |
| Instance metadata | IMDSv2 only (`HttpTokens=required`), hop limit `2` | Hop limit 2 lets containers reach IMDS for the role's credentials |
| Root volume | `/dev/xvda`, 20 GB gp3, encrypted, deleted with the instance; tagged `aeroproof-app-root` | Room for images; encryption set explicitly (not the account default) |
| User data | [ec2/user-data.sh](ec2/user-data.sh) | First boot only: Docker, log rotation, Docker enabled at boot, Compose plugin `v5.8.1` (SHA-256 checked), `/opt/aeroproof` |
| Estimated cost | about $30/month if never stopped, plus about $2/month for the volume | |

The course budget keeper stops running instances at 01:00, 08:00 and 16:00 (Asia/Jerusalem) and
terminates instances stopped for 15 days. Docker starts at boot and the containers use
`restart: unless-stopped`, so the app returns after a start; CD starts the instance if needed
(decisions.md R12).

**Tags:** `Name=aeroproof-app`, `Project=aeroproof`, `Owner=noam` (volume: `Name=aeroproof-app-root`)

**Creation method:** AWS CLI (step 5.5b).

**CLI equivalent** (from the repo root):

```bash
INSTANCE_ID=$(aws ec2 run-instances \
  --image-id resolve:ssm:/aws/service/ami-amazon-linux-latest/al2023-ami-kernel-default-x86_64 \
  --instance-type t3.medium \
  --credit-specification CpuCredits=standard \
  --subnet-id subnet-01b66ec524611fa0e \
  --security-group-ids sg-030ab932577071423 \
  --iam-instance-profile Name=aeroproof-ec2-role \
  --metadata-options HttpTokens=required,HttpPutResponseHopLimit=2,HttpEndpoint=enabled \
  --block-device-mappings 'DeviceName=/dev/xvda,Ebs={VolumeSize=20,VolumeType=gp3,Encrypted=true,DeleteOnTermination=true}' \
  --user-data file://infra/ec2/user-data.sh \
  --tag-specifications \
    'ResourceType=instance,Tags=[{Key=Name,Value=aeroproof-app},{Key=Project,Value=aeroproof},{Key=Owner,Value=noam}]' \
    'ResourceType=volume,Tags=[{Key=Name,Value=aeroproof-app-root},{Key=Project,Value=aeroproof},{Key=Owner,Value=noam}]' \
  --query 'Instances[0].InstanceId' --output text)

aws ec2 wait instance-running --instance-ids "$INSTANCE_ID"
```

Add `--dry-run` first to check permissions and the course limits without creating anything.

**Verification:**

```bash
aws ec2 describe-instances --instance-ids "$INSTANCE_ID" --output json \
  --query 'Reservations[0].Instances[0].{state:State.Name,type:InstanceType,az:Placement.AvailabilityZone,publicIp:PublicIpAddress,profile:IamInstanceProfile.Arn,imds:MetadataOptions.[HttpTokens,HttpPutResponseHopLimit],sg:SecurityGroups[].GroupName,keyName:KeyName}'
aws ec2 describe-instance-credit-specifications --instance-ids "$INSTANCE_ID" \
  --query 'InstanceCreditSpecifications[].CpuCredits' --output text
aws ssm describe-instance-information --filters "Key=InstanceIds,Values=$INSTANCE_ID" \
  --query 'InstanceInformationList[].[InstanceId,PingStatus,PlatformName]' --output text
```

Expected: `running`, `t3.medium`, `eu-north-1c`, the Elastic IP, the `aeroproof-ec2-role`
profile, `["required", 2]`, `["aeroproof-app-sg"]`, `keyName: null`; `standard`; SSM `Online`.

Checks from inside the instance (run through SSM, step 5.5c; all passed on 2026-12-07):

| Check | Command (on the instance) | Result |
|---|---|---|
| First boot finished | `cloud-init status` | `status: done` |
| Docker / Compose | `systemctl is-enabled docker`; `docker compose version` | `enabled`; `v5.8.1` |
| Role credentials inside a container | `docker run --rm public.ecr.aws/aws-cli/aws-cli sts get-caller-identity` | `assumed-role/aeroproof-ec2-role/...` |
| Parameter Store Deny | same image, `ssm get-parameter --name /someone-else/secret` | `AccessDeniedException ... explicit deny` |
| ECR login | `aws ecr get-login-password \| docker login ...` | `Login Succeeded` |
| RDS reachable | `docker run --rm public.ecr.aws/docker/library/postgres:16-alpine pg_isready -h <rds-endpoint> -p 5432` | `accepting connections` |
| pgvector offered | `psql` with `DATABASE_URL` from `/aeroproof/prod/env`: `SELECT ... FROM pg_available_extensions WHERE name = 'vector'` | `0.8.6`, not installed (created by the first Alembic migration, R6); user is in `rds_superuser` |

Run a check through SSM without a shell session:

```bash
CMD_ID=$(aws ssm send-command --instance-ids "$INSTANCE_ID" --document-name AWS-RunShellScript \
  --parameters 'commands=["cloud-init status","docker compose version"]' \
  --query Command.CommandId --output text)
aws ssm wait command-executed --command-id "$CMD_ID" --instance-id "$INSTANCE_ID"
aws ssm get-command-invocation --command-id "$CMD_ID" --instance-id "$INSTANCE_ID" \
  --query StandardOutputContent --output text
```

---

## Elastic IP: `aeroproof-app-eip`

**Resource:** a fixed public IPv4 address for the app host. A normal public IP changes on every
stop/start, and the budget keeper stops the instance several times a day; the Elastic IP stays.

**Region:** `eu-north-1`
Address: `13.53.103.7`, allocation `eipalloc-0011553d03d7cecaf`, associated with
`i-09dcdf81daba8fa24`.

**Configuration:** domain `vpc`. Cost: about $3.60/month, charged even while the instance is
stopped. Release it when AeroProof is torn down.

**Tags:** `Name=aeroproof-app-eip`, `Project=aeroproof`, `Owner=noam`

**Creation method:** AWS CLI (step 5.5b).

**CLI equivalent:**

```bash
ALLOC_ID=$(aws ec2 allocate-address --domain vpc \
  --tag-specifications 'ResourceType=elastic-ip,Tags=[{Key=Name,Value=aeroproof-app-eip},{Key=Project,Value=aeroproof},{Key=Owner,Value=noam}]' \
  --query AllocationId --output text)
aws ec2 associate-address --instance-id "$INSTANCE_ID" --allocation-id "$ALLOC_ID"
```

**Verification:**

```bash
aws ec2 describe-addresses --filters Name=tag:Name,Values=aeroproof-app-eip \
  --query 'Addresses[].[PublicIp,InstanceId]' --output text
curl -sS --connect-timeout 5 http://<elastic-ip>/health
```

Expected: the address and `i-09dcdf81daba8fa24`. Before the first deploy, `curl` is refused
immediately (port 80 is open but nothing listens); a timeout instead would mean the security
group blocks it. After a deploy: the compliance-api health JSON.

---

## SSM parameter: `/aeroproof/prod/env`

**Resource:** the production `.env` for Docker Compose, stored whole as one encrypted parameter
(decisions.md R13). CD writes it to `/opt/aeroproof/.env` on the instance at each deploy, so a rebuilt
instance gets its config back, and the DB password never sits in a file outside AWS.

**Region:** `eu-north-1`

**Configuration:**

| Setting | Value |
|---|---|
| Type | `SecureString`, encrypted with the AWS managed key `alias/aws/ssm` |
| Tier | Standard (free) |
| Keys in the value | from M9: `ORIGIN_VERIFY_SECRET` (the CloudFront origin header value; `deploy.sh` refuses to deploy without it); `API_PORT`, `AWS_REGION`, `SQS_QUEUE_URL`, `S3_BUCKET`, `DATABASE_URL`; from M2: `JWT_SECRET`, `REVIEWER_USERNAME`, `REVIEWER_PASSWORD_HASH`, `SERVICE_TOKEN`; from M3: `OPENAI_API_KEY`; from M5 (for ai-worker): `ANTHROPIC_API_KEY`, `LANGFUSE_PUBLIC_KEY`, `LANGFUSE_SECRET_KEY`, `LANGFUSE_HOST` (template: `.env.example`). The API refuses to start without the auth keys and the OpenAI key; the worker starts without the M5 keys, but assessments then fail (`model_not_configured`) or run untraced |
| Not in the value | `IMAGE_REGISTRY`, `IMAGE_TAG`, `LANGFUSE_TRACING_ENVIRONMENT=production`, `COOKIE_SECURE=true`: `deploy.sh` appends them on each deploy |
| Who can read it | the EC2 role (scoped to `/aeroproof/prod/*`, see the role section), and anyone with administrator access to the shared account |

**Tags:** `Project=aeroproof`, `Owner=noam`

**Creation method:** AWS CLI (step 5.5c), the password typed with `read -s` (not echoed, not in
shell history).

**CLI equivalent:**

```bash
read -s "DB_PASSWORD?RDS password: "; echo     # zsh; in bash: read -s -p "RDS password: " DB_PASSWORD

ENV_FILE=$(mktemp)
cat > "$ENV_FILE" <<EOV
API_PORT=80
AWS_REGION=eu-north-1
SQS_QUEUE_URL=https://sqs.eu-north-1.amazonaws.com/<account-id>/aeroproof-jobs
S3_BUCKET=noam-aeroproof-documents
DATABASE_URL=postgresql+psycopg://aeroproof:${DB_PASSWORD}@<rds-endpoint>:5432/aeroproof
EOV

aws ssm put-parameter --name /aeroproof/prod/env --type SecureString \
  --description "AeroProof production .env (written to /opt/aeroproof/.env by CD)" \
  --value "file://$ENV_FILE" \
  --tags Key=Project,Value=aeroproof Key=Owner,Value=noam

rm -f "$ENV_FILE"; unset DB_PASSWORD
```

To change a value later: write the new full content the same way and run `put-parameter` with
`--overwrite` instead of `--tags` (tags can be set only at creation). The next deploy picks it up.

**Adding keys without retyping the others** (M2: the four auth keys, 2026-12-09). Run in zsh from the
repo root. Every secret goes from a command into a private temporary file; none is printed or kept
in shell history.

```bash
export AWS_REGION=eu-north-1
umask 077                       # files created from now on: readable by you only
WORK=$(mktemp -d)               # private temporary folder

# 1. The current value, decrypted into a file (not printed). Check the key names only
aws ssm get-parameter --name /aeroproof/prod/env --with-decryption \
  --query Parameter.Value --output text > "$WORK/env"
[ -n "$(tail -c1 "$WORK/env")" ] && echo >> "$WORK/env"   # make sure it ends with a newline
cut -d= -f1 "$WORK/env"         # expect: API_PORT AWS_REGION SQS_QUEUE_URL S3_BUCKET DATABASE_URL

# 2. Throwaway reviewer password → scrypt hash (asked twice, not echoed). Keep the password
#    in your password manager: you need it to log in
REVIEWER_HASH=$(cd compliance-api && uv run python -m app.auth hash-password)

# 3. Append the four keys; the two random secrets are generated inside the command
{
  echo "JWT_SECRET=$(python3 -c 'import secrets; print(secrets.token_urlsafe(32))')"
  echo "REVIEWER_USERNAME=reviewer"
  echo "REVIEWER_PASSWORD_HASH=$REVIEWER_HASH"
  echo "SERVICE_TOKEN=$(python3 -c 'import secrets; print(secrets.token_urlsafe(32))')"
} >> "$WORK/env"
cut -d= -f1 "$WORK/env"         # expect the 5 keys above + the 4 new ones, once each

# 4. Write the whole value back as a new version (same type and key; tags are kept)
aws ssm put-parameter --name /aeroproof/prod/env --type SecureString --overwrite \
  --description "AeroProof production .env (written to /opt/aeroproof/.env by CD)" \
  --value "file://$WORK/env" --query Version --output text

# 5. Clean up
rm -rf "$WORK"; unset REVIEWER_HASH
```

**M3: the OpenAI key.** Same steps 1, 4 and 5; instead of 2 and 3, type the key hidden and append it
(set a monthly budget limit in the OpenAI account first, decisions R10):

```bash
read -s "OPENAI_KEY?OpenAI API key: "; echo     # zsh; not echoed, not in history
echo "OPENAI_API_KEY=$OPENAI_KEY" >> "$WORK/env"; unset OPENAI_KEY
cut -d= -f1 "$WORK/env"         # expect the 9 keys above + OPENAI_API_KEY, once each
```

Running containers are not affected: the next deploy writes the new `.env`. Undo: every version is
kept; `aws ssm get-parameter --name /aeroproof/prod/env:<version> --with-decryption` reads an
older one, to write back the same way.

**Verification** (metadata only, nothing decrypted):

```bash
aws ssm describe-parameters --parameter-filters Key=Name,Values=/aeroproof/prod/env \
  --query 'Parameters[].[Name,Type,KeyId,Version,Tier]' --output text
aws ssm list-tags-for-resource --resource-type Parameter --resource-id /aeroproof/prod/env \
  --query TagList --output text
```

Expected: `/aeroproof/prod/env  SecureString  alias/aws/ssm  <version>  Standard`; both tags.
Key names only (values stay hidden):
`aws ssm get-parameter --name /aeroproof/prod/env --with-decryption --query Parameter.Value --output text | cut -d= -f1`.
That the content is correct is shown by the pgvector check in the EC2 section (it logs in with it).

---

## IAM role: `aeroproof-github-cd` (GitHub Actions CD, through OIDC)

**Resource:** the role the CD workflow assumes. No AWS keys are stored in GitHub: each workflow
run gets a short-lived token signed by GitHub, AWS STS checks it against the account's GitHub
OIDC provider and this role's trust policy, and returns credentials valid for 1 hour.

The OIDC provider `token.actions.githubusercontent.com` (audience `sts.amazonaws.com`) already
existed in the shared account. It is only referenced here: never modify or delete it.

**Region:** global (IAM). The permissions point at `eu-north-1` resources.
ARN: `arn:aws:iam::<account-id>:role/aeroproof-github-cd` (a GitHub repository variable for CD;
not a secret).

**Configuration:**

| Part | Value |
|---|---|
| Trust policy | [iam/github-cd-trust-policy.json](iam/github-cd-trust-policy.json) |
| Inline policy `aeroproof-cd` | [iam/github-cd-policy.json](iam/github-cd-policy.json) |
| Managed policies | none |
| Max session duration | 1 hour (default) |

Who may assume it (trust policy conditions):

| Condition | Value | Effect |
|---|---|---|
| Federated principal | the GitHub OIDC provider | Only tokens signed by GitHub |
| `token.actions.githubusercontent.com:aud` | `sts.amazonaws.com` | The token was issued for AWS |
| `token.actions.githubusercontent.com:sub` | `repo:NoamKB@158513190/AeroProof@1479794533:ref:refs/heads/main` | Only workflow runs on `main` of this repository. Pull requests, other branches, forks and other repositories are refused |

The repository uses GitHub's **immutable subject claims**: the `sub` carries the numeric IDs of
the owner (`158513190`) and the repository (`1479794533`), so a renamed or re-created repository
with the same name cannot match. Check the format with
`gh api repos/NoamKB/AeroProof/actions/oidc/customization/sub` (`sub_claim_prefix`); a `sub`
without the IDs (`repo:NoamKB/AeroProof:...`) is refused, which is what made the first CD run fail
(2026-12-07).

A job that uses a GitHub `environment:` gets a different `sub`
(`<sub_claim_prefix>:environment:<name>`) and is refused: the CD job must not use one, or the
trust policy must change.

What `aeroproof-cd` allows:

| Sid | Allows | Used by CD for |
|---|---|---|
| `EcrLogin` | `ecr:GetAuthorizationToken` (cannot be scoped) | ECR login |
| `EcrPushOurImages` | push actions, `BatchGetImage`, `DescribeImages` on the three AeroProof repositories (`aeroproof/frontend` since M8) | Push images; skip the push when the immutable SHA tag already exists |
| `StartOurInstance` | `ec2:StartInstances` on `aeroproof-app` only | Start the instance if stopped (R12) |
| `WatchInstanceState` | `ec2:DescribeInstances`, `ec2:DescribeInstanceStatus`, `ssm:DescribeInstanceInformation` (cannot be scoped) | Wait for EC2 and SSM readiness (R12) |
| `RunDeployCommandOnOurInstance` | `ssm:SendCommand` with `AWS-RunShellScript` on `aeroproof-app` only | The deploy command |
| `ReadDeployCommandResult` | `ssm:GetCommandInvocation`, `ssm:ListCommandInvocations` (cannot be scoped) | Read the deploy result |

Not allowed directly: reading `/aeroproof/prod/env`, S3, SQS, stopping or terminating
instances, Session Manager. Starting the instance needs no KMS permission: the `aws/ebs` key
policy allows any principal in the account to use the key through EC2.

**Indirect permissions (important):** `ssm:SendCommand` runs any shell command as root on
`aeroproof-app`, and that command acts with the **instance** role. So whoever can assume this role
can, through a command, do everything the instance can: read `/aeroproof/prod/env` (including the
DB password), use the bucket and the queue, and connect to the database. In practice this role is
as powerful as the instance role plus image push. That is inherent to deploying through SSM; the
trust policy (only `main` of this repository) is what protects it.

**Command output is not private:** `ssm:GetCommandInvocation` and `ssm:ListCommandInvocations`
cannot be limited to our commands, so this role can read any SSM command output in the shared
account, and other administrators can read ours. Deploy output must never contain secrets:
[ec2/deploy.sh](ec2/deploy.sh) prints no values from `.env` and does not use `set -x`.

`ACCOUNT_ID` and `INSTANCE_ID` in the files are replaced when applied. **If the instance is
rebuilt, its ID changes: apply the inline policy again** (`put-role-policy` below) and update the
CD variable.

**Tags:** `Project=aeroproof`, `Owner=noam`

**Creation method:** AWS CLI (step 5.6).

**CLI equivalent** (from the repo root):

```bash
ACCOUNT_ID=$(aws sts get-caller-identity --query Account --output text)
INSTANCE_ID=i-09dcdf81daba8fa24
render() { sed -e "s/ACCOUNT_ID/${ACCOUNT_ID}/g" -e "s/INSTANCE_ID/${INSTANCE_ID}/g" "$1"; }

aws iam create-role --role-name aeroproof-github-cd \
  --description "GitHub Actions CD for NoamKB/AeroProof main: ECR push, start EC2, SSM deploy" \
  --assume-role-policy-document "$(render infra/iam/github-cd-trust-policy.json)" \
  --tags Key=Project,Value=aeroproof Key=Owner,Value=noam

aws iam put-role-policy --role-name aeroproof-github-cd --policy-name aeroproof-cd \
  --policy-document "$(render infra/iam/github-cd-policy.json)"
```

**Verification:**

```bash
# Stored policies match the files
diff <(aws iam get-role --role-name aeroproof-github-cd --query Role.AssumeRolePolicyDocument --output json | jq -S .) \
     <(render infra/iam/github-cd-trust-policy.json | jq -S .) && echo "trust: identical"
diff <(aws iam get-role-policy --role-name aeroproof-github-cd --policy-name aeroproof-cd --query PolicyDocument --output json | jq -S .) \
     <(render infra/iam/github-cd-policy.json | jq -S .) && echo "inline: identical"
aws iam list-attached-role-policies --role-name aeroproof-github-cd --query AttachedPolicies --output text

# Effective permissions (simulated, changes nothing)
aws iam simulate-principal-policy \
  --policy-source-arn "arn:aws:iam::${ACCOUNT_ID}:role/aeroproof-github-cd" \
  --action-names ec2:StartInstances ec2:StopInstances ssm:GetParameter \
  --resource-arns "arn:aws:ec2:eu-north-1:${ACCOUNT_ID}:instance/${INSTANCE_ID}" \
  --query 'EvaluationResults[].[EvalActionName,EvalDecision]' --output text
```

Expected: `trust: identical`, `inline: identical`, no attached policies; `StartInstances`
`allowed`, `StopInstances` and `GetParameter` `implicitDeny`. The trust policy itself is proven
by the first CD run (it can only be exercised from a GitHub Actions run on `main`).

---

## CloudFront: `aeroproof-cdn` (HTTPS in front of the app host, M9)

**Resource:** the public HTTPS entry of the app, `https://reguair.com` and `https://www.reguair.com`
(alternate domain names, since 2026-12-14, decisions R24), also reachable at the distribution's own address
`https://djlguxf66f5bg.cloudfront.net` (distribution `E3AJQ61VXBUP8A`). Browsers talk TLS to CloudFront; CloudFront talks plain HTTP to
the EC2 port 80 (the frontend). decisions.md R23.

**Region:** global (CloudFront); the origin is in `eu-north-1`.

**Configuration:**

| Setting | Value | Why |
|---|---|---|
| Alternate domain names | `reguair.com`, `www.reguair.com` | The public address (R24); Route 53 aliases point both at the distribution (next section) |
| Certificate | ACM `b50cf91e-2bd2-4c78-aee5-ce85fb95f658` (`us-east-1`), SNI only, minimum `TLSv1.2_2025` | Covers both names. The `*.cloudfront.net` address keeps CloudFront's default certificate. (M9 to 2026-12-13: default certificate only, no custom domain) |
| Viewer protocol | `redirect-to-https` | Plain HTTP gets a 301 to HTTPS |
| Origin | `ec2-13-53-103-7.eu-north-1.compute.amazonaws.com` (the Elastic IP's DNS name; CloudFront needs a name, not an IP), port 80, `http-only`, read timeout 60 s | The origin has no certificate. **This leg is not TLS-encrypted** (R23 limitation) |
| Origin custom header | `x-origin-verify: <ORIGIN_VERIFY_SECRET>` | The frontend answers 403 without it: only this distribution can use the origin. CloudFront overwrites a viewer-sent header of the same name. The value is visible to anyone who can read the distribution config in the shared account |
| Cache policy | `Managed-CachingDisabled` | Nothing is cached: every response is private or dynamic |
| Origin request policy | `Managed-AllViewer` | Forwards cookies (the session), query strings and all headers (uploads' `content-type`) |
| Response headers policy | `Managed-SecurityHeadersPolicy` | HSTS (1 year), `X-Content-Type-Options: nosniff`, `X-Frame-Options: SAMEORIGIN`, `Referrer-Policy`, `X-XSS-Protection` |
| Methods | all seven | Uploads, review, approve |
| Price class / HTTP | `PriceClass_100`, HTTP/2 and 3, IPv6 on | Cheapest edges; within the free tier for the demo |

**Tags:** `Name=aeroproof-cdn`, `Project=aeroproof`, `Owner=noam`

**Creation method:** AWS API (`CreateDistributionWithTags`, M9, 2026-12-11), the secret generated by
`secretsmanager get-random-password` (nothing stored in Secrets Manager) and written to
`/aeroproof/prod/env` (version 5) in the same step.

**CLI equivalent** (the secret never printed; `DIST_CONFIG` is a file with the settings above):

```bash
SECRET=$(aws secretsmanager get-random-password --password-length 48 --exclude-punctuation \
  --query RandomPassword --output text)
# append ORIGIN_VERIFY_SECRET=$SECRET to /aeroproof/prod/env (SSM section, "Adding keys"), then:
jq --arg s "$SECRET" '.Origins.Items[0].CustomHeaders.Items[0].HeaderValue = $s' "$DIST_CONFIG" > "$WORK/dist.json"
aws cloudfront create-distribution-with-tags --distribution-config-with-tags \
  "{\"DistributionConfig\": $(cat "$WORK/dist.json"), \"Tags\": {\"Items\": [{\"Key\":\"Project\",\"Value\":\"aeroproof\"},{\"Key\":\"Owner\",\"Value\":\"noam\"},{\"Key\":\"Name\",\"Value\":\"aeroproof-cdn\"}]}}"
unset SECRET
```

**Changing the secret:** write the new value to both places (the parameter, then
`update-distribution` with the new header), wait until the distribution is `Deployed`, then redeploy
(runbook §3). Between the two steps the site answers 403.

**Verification:**

```bash
aws cloudfront get-distribution --id E3AJQ61VXBUP8A \
  --query 'Distribution.{status:Status,domain:DomainName,viewer:DistributionConfig.DefaultCacheBehavior.ViewerProtocolPolicy,cache:DistributionConfig.DefaultCacheBehavior.CachePolicyId,origin:DistributionConfig.Origins.Items[0].CustomOriginConfig.OriginProtocolPolicy}'
bash infra/smoke.sh https://reguair.com "$(git rev-parse origin/main)" http://13.53.103.7
```

Expected: `Deployed`, `redirect-to-https`, `4135ea2d-…` (CachingDisabled), `http-only`; the smoke test
passes (it also shows the Elastic IP does not answer from the internet).

**GitHub variables (CD):** `APP_URL=https://reguair.com` (since 2026-12-14; before: the `*.cloudfront.net` address), `ORIGIN_URL=http://13.53.103.7`.

---

## Route 53 and ACM: `reguair.com` (custom domain, R24)

**Resource:** the domain `reguair.com`, registered in Route 53 in the course account, with its hosted zone
`Z0031852EQN5603ZEUPS`, and the ACM certificate that CloudFront presents for it. Created by the owner on
2026-12-14. decisions.md R24.

**Region:** Route 53 is global; the certificate is in `us-east-1` (CloudFront uses only certificates from there).

**Configuration:**

| Item | Value |
|---|---|
| Domain registration | `reguair.com`, registered 2026-12-14, expires 2027-12-14, **auto-renew off** |
| Hosted zone records | `reguair.com` and `www.reguair.com`: `A` and `AAAA` alias records to `djlguxf66f5bg.cloudfront.net`; one ACM validation `CNAME` per name (keep them: ACM renews through them) |
| Certificate | `arn:aws:acm:us-east-1:228281126655:certificate/b50cf91e-2bd2-4c78-aee5-ce85fb95f658`: Amazon-issued, RSA-2048, DNS-validated, names `reguair.com` and `www.reguair.com`, renews automatically while it is in use and the CNAMEs stay |

**Tags:** none on the hosted zone or the certificate (exception to the tag rule above, not yet fixed).

**Verification:**

```bash
aws route53 list-resource-record-sets --hosted-zone-id Z0031852EQN5603ZEUPS \
  --query "ResourceRecordSets[?Type=='A'||Type=='AAAA'].[Name,Type,AliasTarget.DNSName]" --output table
aws acm describe-certificate --region us-east-1 \
  --certificate-arn arn:aws:acm:us-east-1:228281126655:certificate/b50cf91e-2bd2-4c78-aee5-ce85fb95f658 \
  --query 'Certificate.{status:Status,names:SubjectAlternativeNames,inUse:InUseBy}'
curl -sI https://www.reguair.com | head -1
```

Expected: four alias records to `djlguxf66f5bg.cloudfront.net.`; `ISSUED`, both names, in use by the
distribution; an HTTP response line (a `307` to `/login` when signed out).

---

## CloudWatch alarm: `aeroproof-dlq-not-empty`

**Resource:** goes to `ALARM` when a job has failed all its attempts and sits in `aeroproof-jobs-dlq`.
**State only:** no SNS topic, no email (owner, 2026-12-11); the runbook (§2a, §5) reads the state.

**Region:** `eu-north-1`

**Configuration:** metric `AWS/SQS` `ApproximateNumberOfMessagesVisible`, `QueueName=aeroproof-jobs-dlq`,
statistic `Maximum`, period 60 s, 1 of 1 data points `> 0`, missing data `notBreaching` (an idle queue
sends no data), actions disabled.

**Tags:** `Project=aeroproof`, `Owner=noam`

**Creation method:** AWS API (`PutMetricAlarm`, M9).

**CLI equivalent:**

```bash
aws cloudwatch put-metric-alarm --alarm-name aeroproof-dlq-not-empty \
  --alarm-description "AeroProof: a job failed all its attempts and is in aeroproof-jobs-dlq (runbook §4)." \
  --namespace AWS/SQS --metric-name ApproximateNumberOfMessagesVisible \
  --dimensions Name=QueueName,Value=aeroproof-jobs-dlq \
  --statistic Maximum --period 60 --evaluation-periods 1 --datapoints-to-alarm 1 \
  --threshold 0 --comparison-operator GreaterThanThreshold \
  --treat-missing-data notBreaching --no-actions-enabled \
  --tags Key=Project,Value=aeroproof Key=Owner,Value=noam
```

**Verification:**

```bash
aws cloudwatch describe-alarms --alarm-names aeroproof-dlq-not-empty \
  --query 'MetricAlarms[0].[StateValue,StateReason]' --output text
```

Expected: `OK` with an empty DLQ; `ALARM` within a few minutes of a message arriving (runbook §8).

