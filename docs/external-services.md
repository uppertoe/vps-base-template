# External AWS services through CloudFormation

Each server keeps its backups and its exported audit logs in AWS, and each
organisation sends its email through Amazon SES. Three CloudFormation
templates in `cloudformation/` describe those resources, so a change to them
is planned, reviewed and recorded like any other change to the scaffold.

| Template | One stack per | What the stack holds |
|---|---|---|
| `backup.yaml` | server | The restic bucket (versioned, encrypted, private, TLS only, GOVERNANCE lock of 90 days, old versions kept 90 days) and the IAM user the server's restic uses |
| `audit.yaml` | server | The log bucket (GOVERNANCE lock of 366 days, archives expire 30 days after their lock) and the write-only IAM user the log export uses |
| `email.yaml` | organisation | The SES domain identity with DKIM and a MAIL FROM domain, a configuration set that requires TLS, and the IAM user whose key becomes the SMTP credential |

The templates replace `scripts/server/aws-backup-setup.py` and
`aws-logs-setup.py`. Those scripts stay in place, marked as superseded, until
the owner has adopted the existing buckets and users into stacks (below). A
test in CI holds the scripts and the templates to the same rights while both
exist.

## What CloudFormation does not hold

Access keys are never CloudFormation resources, because the secret would sit
in the stack's state. `scripts/rotate.sh` creates and rotates each user's key
and writes it straight into SOPS. Until rotate.sh handles the AWS keys, a new
server continues to use the setup scripts end to end and is adopted into
stacks afterwards, so nobody handles a key by hand.

The SES bounce and complaint alerts (SNS, a Lambda and an event destination
on the configuration set) and the request for SES production access remain
with `aws-ses-setup.py`. Updating the configuration set through its stack
leaves an existing event destination in place.

## Credentials

Every command in this page that talks to AWS needs temporary administrator
credentials, from an SSO session or `aws login`. `plan.sh` refuses to run as
an IAM user with a long-lived key. None of this runs in CI, which only checks
the templates offline.

## Planning and applying a change

`scripts/cfn/plan.sh` creates a change set and prints it. It never applies
anything:

```bash
bash scaffold/scripts/cfn/plan.sh backup --stack <server>-backup \
  --param BucketName=<bucket> --param UserName=<backup-user> \
  --profile <admin-sso-profile>
```

Read every line of the plan. If a line shows `Replacement` as `True` or
`Conditional`, or an action of `Remove`, plan.sh says so and exits with
status 3; do not execute that plan until you understand why. A bucket has a
fixed name, so CloudFormation cannot replace one, and the attempt fails
rather than losing data. If the plan is right, run the execute command that
plan.sh prints. If it is wrong, run the delete command instead.

After a stack has been created or imported, turn on termination protection
and set the stack policy, which refuses any update that would replace or
delete a resource. plan.sh prints both commands. Every bucket, user, policy,
identity and configuration set also carries `DeletionPolicy: Retain` and
`UpdateReplacePolicy: Retain`, so deleting a stack leaves them in place.

The outputs hold names, ARNs, the log-export URI and the DNS records for
email. They never hold a secret.

### Parameters

| Template | Parameter | Value |
|---|---|---|
| backup | `BucketName`, `UserName` | The bucket and the user, by name |
| backup | `PolicyName` | The user's inline policy, by name (default `backup-bucket-access`) |
| backup | `ObjectLock` | `Enabled` (default), or `Disabled` only for a bucket whose lock is not on yet |
| audit | `BucketName`, `UserName` | The bucket and the user, by name |
| audit | `PolicyName` | The user's inline policy, by name (default `log-archive-write-only`) |
| email | `Domain`, `MailFromSubdomain` | The sending domain, and the MAIL FROM label (default `mail`) |
| email | `ConfigurationSetName`, `UserName` | The configuration set and the SMTP user, by name |
| email | `PolicyName` | The user's inline policy, by name (default `ses-send`) |

The retention figures are fixed in the templates rather than offered as
parameters, because CloudFormation cannot do the arithmetic that ties them
together. The unit test holds the backup lock no longer than the 90-day
expiry of old versions, and the log archives' expiry at their lock plus 30
days. A privacy promise about backup copies can rest on the 90 days, so
change those figures only with the owner.

## Adopting the existing buckets and users

The buckets and users that the setup scripts made are imported into stacks,
not recreated. A resource import changes nothing in AWS: it only records the
resource in the stack. The update that follows then brings the resource to the
template's settings.

Before importing a backup bucket, turn on its Object Lock with the setup
script as docs/09 describes ("Object Lock on the backup bucket"). If that has
not happened yet, import with `--param ObjectLock=Disabled`, and turn the
lock on later through a planned update. A log bucket made by the setup script
already has its lock.

1. **Find the current names.** For each user, list its inline policies with
   `aws iam list-user-policies --user-name <user>`. The setup scripts named
   the policy `<user>-policy` unless told otherwise; the SES script named it
   `ses-send`.
2. **Fill in a copy of the import list.** Copy
   `cloudformation/import/<template>.json` to a place outside the scaffold,
   such as the private server repo, and replace each placeholder with the real
   name, using this mapping:

   | Template | Logical ID | Type | Identifier |
   |---|---|---|---|
   | backup | `BackupBucket` | `AWS::S3::Bucket` | `BucketName`: `<existing-backup-bucket>` |
   | backup | `BackupUser` | `AWS::IAM::User` | `UserName`: `<existing-backup-user>` |
   | backup | `BackupUserPolicy` | `AWS::IAM::UserPolicy` | `PolicyName`: `<existing-backup-inline-policy>`, `UserName`: `<existing-backup-user>` |
   | audit | `LogBucket` | `AWS::S3::Bucket` | `BucketName`: `<existing-log-bucket>` |
   | audit | `LogWriterUser` | `AWS::IAM::User` | `UserName`: `<existing-log-writer-user>` |
   | audit | `LogWriterPolicy` | `AWS::IAM::UserPolicy` | `PolicyName`: `<existing-log-writer-inline-policy>`, `UserName`: `<existing-log-writer-user>` |
   | email | `ConfigurationSet` | `AWS::SES::ConfigurationSet` | `Name`: `<existing-configuration-set>` |
   | email | `EmailIdentity` | `AWS::SES::EmailIdentity` | `EmailIdentity`: `<existing-domain>` |
   | email | `SenderUser` | `AWS::IAM::User` | `UserName`: `<existing-smtp-user>` |
   | email | `SenderPolicy` | `AWS::IAM::UserPolicy` | `PolicyName`: `<existing-smtp-inline-policy>`, `UserName`: `<existing-smtp-user>` |

3. **Plan the import.** Pass the same names as parameters, with `PolicyName`
   set to the existing inline policy's name so that the template replaces
   that policy rather than adding a second one:

   ```bash
   bash scaffold/scripts/cfn/plan.sh backup --stack <server>-backup \
     --import <filled-copy>/backup.json \
     --param BucketName=<existing-backup-bucket> \
     --param UserName=<existing-backup-user> \
     --param PolicyName=<existing-backup-inline-policy> \
     --profile <admin-sso-profile>
   ```

   plan.sh builds the import template from the full one, keeping only the
   listed resources, because an import may hold nothing else. The plan should
   show one `Import` line for each listed resource and nothing more. If
   CloudFormation refuses to import an inline policy, remove that entry from
   the list and plan again; the update in step 5 then writes the policy under
   the same name, which replaces it.
4. **Execute the import,** then turn on termination protection and set the
   stack policy with the commands plan.sh prints.
5. **Plan the first update** with the same command, less `--import`. Expect
   the bucket policy that denies requests without TLS to be added, and the
   bucket and the inline policy to be modified, each with `Replacement`
   `False`. Expect no other change to the existing keys, which the import and
   the update leave as they are. Execute the update once the plan reads as
   expected.
6. **Check for drift** with
   `aws cloudformation detect-stack-drift --stack-name <stack>`, then
   `aws cloudformation describe-stack-resource-drifts --stack-name <stack>`.
   Every resource should read `IN_SYNC`.
7. **Run the functional test** below for that stack.

Once every bucket and user has been adopted, the setup scripts can be removed
from the scaffold.

## Functional test (design)

A stack whose status reads `UPDATE_COMPLETE` shows only that CloudFormation
finished, not that a server can write its backups. `scripts/cfn/verify.sh`
is planned to test what each server and the gateway actually do, using their
own keys. It is a design only and has not been written or run. The keys come
from SOPS through `sops exec-env`, so a key never reaches a file, the command
line or the output. The admin checks use the operator's temporary
credentials.

For a backup stack, verify.sh would do the following with the server's key:

- write an object under `backups/.verify/`, read it back and delete it;
- list that object's versions and read the version the delete left behind,
  which is what the quarterly version drill needs;
- confirm that deleting that version, and changing the bucket's versioning,
  are refused with AccessDenied;
- confirm that a request over plain HTTP is refused.

For an audit stack, verify.sh would do the following:

- with the log writer's key, write an object under `logs/.verify/`;
- with the same key, confirm that reading, listing and deleting that object
  are each refused with AccessDenied;
- with the operator's credentials, confirm that the object carries a
  GOVERNANCE retention date about 366 days away, and that deleting its
  version without the bypass header is refused.

The test object then stays until the lifecycle rule expires it, as any log
archive does.

For an email stack, verify.sh would do the following with the SMTP
credential:

- send a message from `verify@<domain>` to the SES mailbox simulator, which
  accepts it without affecting the sender's reputation;
- confirm that a message from an address at any other domain is refused;
- with the operator's credentials, confirm that the identity's DKIM status
  reads `SUCCESS` and that the identity is verified for sending.

For every stack, verify.sh would also run drift detection and fail on any
resource that is not `IN_SYNC`. It would print one line per check, never a
key, and exit non-zero on any failure. In time it becomes
`backbar services verify`, beside `plan` and `apply`.

## Checks in CI

`scripts/cfn/check.sh` runs offline, needs no AWS credentials, and is what
CI's CloudFormation job runs:

- `cfn-lint` (pinned in `scripts/cfn/requirements.txt`) checks each template
  against CloudFormation's own resource schemas;
- `cfn-guard` (pinned by version and checksum in CI) checks the rules in
  `cloudformation/rules/security.guard`: public access blocked, TLS only,
  encryption, versioning, Retain on every bucket and user, GOVERNANCE locks,
  no wildcard action or resource, no right to delete a version, change a lock
  or bypass governance, a log writer that can only write, and no
  `AWS::IAM::AccessKey` anywhere;
- `cfn-guard test` runs the cases in `security_tests.yaml`, each a small
  template that breaks one rule, so that a rule which stopped refusing would
  fail CI;
- `cloudformation/tests/test_templates.py` parses the templates and holds
  each IAM policy to exactly the intended actions, resources and conditions,
  the retention figures to each other, and the setup scripts' policies to the
  templates'.

To run the checks locally, install the pinned tools and run the script:

```bash
pip install -r scripts/cfn/requirements.txt
brew install cloudformation-guard   # or the release CI pins
bash scripts/cfn/check.sh
```
