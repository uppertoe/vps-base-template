#!/usr/bin/env python3
"""Offline checks on the CloudFormation templates, run by scripts/cfn/check.sh
and CI's CloudFormation job:

    python3 cloudformation/tests/test_templates.py

Parses each template and holds the properties a reviewer would otherwise have
to read for: each IAM policy grants exactly the intended actions on exactly
the intended resources, the retention figures agree with each other, every
bucket is TLS-only, and nothing creates or outputs a secret. While the
Python setup scripts remain, it also compares their policies with the
templates', so the two cannot drift apart. Needs PyYAML; no network and no
AWS credentials.
"""
from __future__ import annotations

import importlib.util
import json
import re
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts" / "cfn"))
import cfn_yaml  # noqa: E402

TEMPLATES = {name: ROOT / "cloudformation" / f"{name}.yaml" for name in ("backup", "audit", "email")}
BUCKET = "example-bucket"

# What each user may do: Sid -> (actions, resources, condition). Resources are
# written as the template's own expressions, so the test reads them the way
# CloudFormation will resolve them.
BACKUP_RIGHTS = {
    "BackupBucketObjects": ({"s3:GetObject", "s3:PutObject", "s3:DeleteObject"},
                            [{"Fn::Sub": "${BackupBucket.Arn}/backups/*"}], None),
    "BackupBucketList": ({"s3:ListBucket", "s3:GetBucketLocation"},
                         [{"Fn::GetAtt": ["BackupBucket", "Arn"]}],
                         {"StringLike": {"s3:prefix": "backups/*"}}),
    "BackupVersionsRead": ({"s3:GetObjectVersion"},
                           [{"Fn::Sub": "${BackupBucket.Arn}/backups/*"}], None),
    "BackupVersionsList": ({"s3:ListBucketVersions"},
                           [{"Fn::GetAtt": ["BackupBucket", "Arn"]}],
                           {"StringLike": {"s3:prefix": "backups/*"}}),
}
LOG_WRITER_RIGHTS = {
    "LogArchiveWriteOnly": ({"s3:PutObject"}, [{"Fn::Sub": "${LogBucket.Arn}/logs/*"}], None),
}
SENDER_RIGHTS = {
    "SendAsDomainOnly": (
        {"ses:SendRawEmail", "ses:SendEmail"},
        [{"Fn::Sub": "arn:${AWS::Partition}:ses:${AWS::Region}:${AWS::AccountId}:identity/${EmailIdentity}"},
         {"Fn::Sub": "arn:${AWS::Partition}:ses:${AWS::Region}:${AWS::AccountId}:configuration-set/${ConfigurationSet}"}],
        {"StringLike": {"ses:FromAddress": {"Fn::Sub": "*@${Domain}"}}},
    ),
}

STATEFUL = {"AWS::S3::Bucket", "AWS::IAM::User", "AWS::IAM::UserPolicy",
            "AWS::SES::EmailIdentity", "AWS::SES::ConfigurationSet"}
ALLOWED_TYPES = STATEFUL | {"AWS::S3::BucketPolicy"}


def load(name: str) -> dict:
    return cfn_yaml.load(str(TEMPLATES[name]))


def statements(template: dict, logical: str) -> dict:
    body = template["Resources"][logical]
    assert body["Type"] == "AWS::IAM::UserPolicy", logical
    return {s["Sid"]: s for s in body["Properties"]["PolicyDocument"]["Statement"]}


def load_script(name: str):
    path = ROOT / "scripts" / "server" / name
    spec = importlib.util.spec_from_file_location(name.replace("-", "_").removesuffix(".py"), path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def resolve(value, bucket_logical: str) -> str:
    """Turn the template's ARN expression for a bucket into the literal ARN
    the setup scripts write, for comparison."""
    arn = f"arn:aws:s3:::{BUCKET}"
    if value == {"Fn::GetAtt": [bucket_logical, "Arn"]}:
        return arn
    if isinstance(value, dict) and "Fn::Sub" in value:
        return value["Fn::Sub"].replace("${" + bucket_logical + ".Arn}", arn)
    raise AssertionError(f"unexpected resource expression {value!r}")


def as_list(value) -> list:
    return value if isinstance(value, list) else [value]


class PolicyRights(unittest.TestCase):
    def assert_rights(self, template: dict, logical: str, expected: dict) -> None:
        got = statements(template, logical)
        self.assertEqual(set(got), set(expected), f"{logical}: statement ids")
        for sid, (actions, resources, condition) in expected.items():
            stmt = got[sid]
            self.assertEqual(stmt["Effect"], "Allow", sid)
            self.assertIsInstance(stmt["Action"], list, f"{sid}: actions are a list")
            self.assertEqual(len(stmt["Action"]), len(set(stmt["Action"])), f"{sid}: no repeated action")
            self.assertEqual(set(stmt["Action"]), actions, f"{sid}: actions")
            self.assertEqual(stmt["Resource"], resources, f"{sid}: resources")
            self.assertEqual(stmt.get("Condition"), condition, f"{sid}: condition")
            self.assertFalse({"NotAction", "NotResource", "Principal"} & set(stmt), sid)

    def test_backup_user(self):
        self.assert_rights(load("backup"), "BackupUserPolicy", BACKUP_RIGHTS)

    def test_log_writer(self):
        self.assert_rights(load("audit"), "LogWriterPolicy", LOG_WRITER_RIGHTS)

    def test_sender(self):
        self.assert_rights(load("email"), "SenderPolicy", SENDER_RIGHTS)

    def test_no_wildcard_or_forbidden_action_anywhere(self):
        forbidden = {"s3:BypassGovernanceRetention", "s3:DeleteObjectVersion",
                     "s3:PutBucketObjectLockConfiguration", "s3:PutObjectRetention",
                     "s3:PutObjectLegalHold", "s3:PutBucketVersioning",
                     "s3:PutLifecycleConfiguration", "s3:PutBucketPolicy"}
        for name in TEMPLATES:
            template = load(name)
            for logical, body in template["Resources"].items():
                if body["Type"] != "AWS::IAM::UserPolicy":
                    continue
                for stmt in body["Properties"]["PolicyDocument"]["Statement"]:
                    for action in stmt["Action"]:
                        self.assertNotIn("*", action, f"{name}/{logical}")
                        self.assertNotIn(action, forbidden, f"{name}/{logical}")
                    for resource in stmt["Resource"]:
                        self.assertNotEqual(resource, "*", f"{name}/{logical}")

    def test_policies_attach_to_the_templates_own_user(self):
        for name, (policy, user) in {"backup": ("BackupUserPolicy", "BackupUser"),
                                     "audit": ("LogWriterPolicy", "LogWriterUser"),
                                     "email": ("SenderPolicy", "SenderUser")}.items():
            template = load(name)
            self.assertEqual(template["Resources"][policy]["Properties"]["UserName"], {"Ref": user}, name)
            users = [k for k, v in template["Resources"].items() if v["Type"] == "AWS::IAM::User"]
            self.assertEqual(users, [user], f"{name}: one user only")


class AgreesWithTheSetupScripts(unittest.TestCase):
    """While the setup scripts remain (until the owner's import), the
    templates grant what the scripts grant. The backup template also carries
    the version-read rights of the Object Lock round two; once that change
    has merged, the two match exactly."""

    def compare(self, script_policy: dict, template: dict, logical: str, bucket_logical: str,
                template_only: set[str]) -> None:
        script = {s["Sid"]: s for s in script_policy["Statement"]}
        ours = statements(template, logical)
        self.assertLessEqual(set(ours) - set(script), template_only)
        self.assertLessEqual(set(script), set(ours), "the script grants a statement the template lacks")
        for sid, stmt in script.items():
            self.assertEqual(set(as_list(stmt["Action"])), set(ours[sid]["Action"]), sid)
            self.assertEqual(as_list(stmt["Resource"]),
                             [resolve(r, bucket_logical) for r in ours[sid]["Resource"]], sid)
            self.assertEqual(stmt.get("Condition"), ours[sid].get("Condition"), sid)

    def test_backup_script(self):
        script = load_script("aws-backup-setup.py")
        self.compare(script.backup_policy(BUCKET), load("backup"), "BackupUserPolicy", "BackupBucket",
                     {"BackupVersionsRead", "BackupVersionsList"})
        if hasattr(script, "NONCURRENT_DAYS"):
            self.assertEqual(script.NONCURRENT_DAYS, 90)

    def test_logs_script(self):
        script = load_script("aws-logs-setup.py")
        self.compare(script.logs_policy(BUCKET), load("audit"), "LogWriterPolicy", "LogBucket", set())


class Buckets(unittest.TestCase):
    def bucket(self, name: str, logical: str) -> dict:
        return load(name)["Resources"][logical]["Properties"]

    def test_backup_lock_never_outlasts_the_noncurrent_expiry(self):
        props = self.bucket("backup", "BackupBucket")
        rules = {r["Id"]: r for r in props["LifecycleConfiguration"]["Rules"]}
        noncurrent = rules["expire-old-noncurrent-versions"]["NoncurrentVersionExpiration"]["NoncurrentDays"]
        self.assertEqual(noncurrent, 90, "the noncurrent expiry is 90 days")
        cond, lock, absent = props["ObjectLockConfiguration"]["Fn::If"]
        self.assertEqual(cond, "LockOn")
        self.assertEqual(absent, {"Ref": "AWS::NoValue"})
        self.assertEqual(lock["Rule"]["DefaultRetention"]["Mode"], "GOVERNANCE")
        self.assertLessEqual(lock["Rule"]["DefaultRetention"]["Days"], noncurrent)
        self.assertEqual(props["ObjectLockEnabled"], {"Fn::If": ["LockOn", True, {"Ref": "AWS::NoValue"}]})
        params = load("backup")["Parameters"]["ObjectLock"]
        self.assertEqual(params["Default"], "Enabled")
        self.assertEqual(rules["expire-incomplete-multipart"]["AbortIncompleteMultipartUpload"],
                         {"DaysAfterInitiation": 7})
        self.assertNotIn("ExpirationInDays", rules["expire-old-noncurrent-versions"],
                         "current backup objects never expire by lifecycle")

    def test_log_archives_expire_thirty_days_after_their_lock(self):
        props = self.bucket("audit", "LogBucket")
        self.assertIs(props["ObjectLockEnabled"], True)
        retention = props["ObjectLockConfiguration"]["Rule"]["DefaultRetention"]
        self.assertEqual(retention["Mode"], "GOVERNANCE")
        self.assertGreaterEqual(retention["Days"], 366, "ISM-1988: twelve months")
        rules = {r["Id"]: r for r in props["LifecycleConfiguration"]["Rules"]}
        after = rules["expire-after-lock"]
        self.assertEqual(after["Prefix"], "logs/")
        self.assertEqual(after["ExpirationInDays"], retention["Days"] + 30)
        self.assertEqual(after["NoncurrentVersionExpiration"]["NoncurrentDays"], retention["Days"] + 30)

    def test_every_bucket_is_private_encrypted_versioned_and_tls_only(self):
        for name in ("backup", "audit"):
            resources = load(name)["Resources"]
            for logical, body in resources.items():
                if body["Type"] != "AWS::S3::Bucket":
                    continue
                props = body["Properties"]
                self.assertEqual(props["VersioningConfiguration"], {"Status": "Enabled"}, logical)
                self.assertEqual(set(props["PublicAccessBlockConfiguration"].values()), {True}, logical)
                self.assertEqual(len(props["PublicAccessBlockConfiguration"]), 4, logical)
                sse = props["BucketEncryption"]["ServerSideEncryptionConfiguration"][0]
                self.assertEqual(sse["ServerSideEncryptionByDefault"]["SSEAlgorithm"], "AES256", logical)
                self.assertNotIn("AccessControl", props, logical)
                policies = [b for b in resources.values() if b["Type"] == "AWS::S3::BucketPolicy"
                            and b["Properties"]["Bucket"] == {"Ref": logical}]
                self.assertEqual(len(policies), 1, f"{logical} has one bucket policy")
                (deny,) = policies[0]["Properties"]["PolicyDocument"]["Statement"]
                self.assertEqual(deny["Effect"], "Deny")
                self.assertEqual(deny["Principal"], "*")
                self.assertEqual(deny["Action"], "s3:*")
                self.assertEqual(deny["Condition"], {"Bool": {"aws:SecureTransport": "false"}})
                self.assertEqual(deny["Resource"], [{"Fn::GetAtt": [logical, "Arn"]},
                                                    {"Fn::Sub": "${" + logical + ".Arn}/*"}])


class Email(unittest.TestCase):
    def test_identity_signs_with_dkim_and_uses_the_configuration_set(self):
        resources = load("email")["Resources"]
        identity = resources["EmailIdentity"]["Properties"]
        self.assertEqual(identity["EmailIdentity"], {"Ref": "Domain"})
        self.assertIs(identity["DkimAttributes"]["SigningEnabled"], True)
        self.assertEqual(identity["DkimSigningAttributes"]["NextSigningKeyLength"], "RSA_2048_BIT")
        self.assertEqual(identity["ConfigurationSetAttributes"]["ConfigurationSetName"],
                         {"Ref": "ConfigurationSet"})
        config = resources["ConfigurationSet"]["Properties"]
        self.assertEqual(config["DeliveryOptions"]["TlsPolicy"], "REQUIRE")
        self.assertEqual(set(config["SuppressionOptions"]["SuppressedReasons"]), {"BOUNCE", "COMPLAINT"})


class NoSecretsAndRetain(unittest.TestCase):
    def test_types_retain_and_no_keys(self):
        for name in TEMPLATES:
            text = TEMPLATES[name].read_text()
            self.assertNotIn("AWS::IAM::AccessKey", text, name)
            self.assertNotIn("LoginProfile", text, name)
            for logical, body in load(name)["Resources"].items():
                self.assertIn(body["Type"], ALLOWED_TYPES, f"{name}/{logical}")
                if body["Type"] in STATEFUL:
                    self.assertEqual(body.get("DeletionPolicy"), "Retain", f"{name}/{logical}")
                    self.assertEqual(body.get("UpdateReplacePolicy"), "Retain", f"{name}/{logical}")
                self.assertNotIn("Policies", body.get("Properties", {}), f"{name}/{logical}")
                self.assertNotIn("ManagedPolicyArns", body.get("Properties", {}), f"{name}/{logical}")

    def test_outputs_hold_names_arns_and_dns_records_only(self):
        secretish = re.compile(r"secret|password|token|credential|accesskey", re.I)
        # The DKIM tokens are the public names and values of DNS records.
        public_attributes = {"Arn"} | {f"DkimDNSToken{part}{n}" for part in ("Name", "Value") for n in (1, 2, 3)}

        def attributes(value):
            if isinstance(value, dict):
                for k, v in value.items():
                    if k == "Fn::GetAtt":
                        yield v[1]
                    else:
                        yield from attributes(v)
            elif isinstance(value, list):
                for v in value:
                    yield from attributes(v)

        for name in TEMPLATES:
            outputs = load(name)["Outputs"]
            for key, out in outputs.items():
                self.assertNotRegex(key, secretish, f"{name}: output {key}")
                self.assertLessEqual(set(attributes(out["Value"])), public_attributes, f"{name}: output {key}")
                self.assertNotIn("Export", out, f"{name}: output {key} is not exported")

    def test_no_real_identifiers(self):
        for path in list(TEMPLATES.values()) + sorted((ROOT / "cloudformation" / "import").glob("*.json")):
            text = path.read_text()
            self.assertIsNone(re.search(r"\b\d{12}\b", text), f"{path.name} holds an account id")
            self.assertIsNone(re.search(r"[\w.+-]+@[\w-]+\.[\w.]+", text), f"{path.name} holds an email address")


class ImportTemplates(unittest.TestCase):
    """The example import lists match the templates, and the import template
    holds only the imported resources (CloudFormation's rule)."""

    def test_examples(self):
        spec = importlib.util.spec_from_file_location("import_template", ROOT / "scripts" / "cfn" / "import-template.py")
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        for name in TEMPLATES:
            wanted = json.loads((ROOT / "cloudformation" / "import" / f"{name}.json").read_text())
            built = module.build(load(name), wanted)
            self.assertEqual(set(built["Resources"]), {w["LogicalResourceId"] for w in wanted}, name)
            self.assertNotIn("Outputs", built, name)
            stateful = {k for k, v in load(name)["Resources"].items() if v["Type"] in STATEFUL}
            self.assertEqual(set(built["Resources"]), stateful, f"{name}: every stateful resource is adopted")
            for entry in wanted:
                for value in entry["ResourceIdentifier"].values():
                    self.assertRegex(value, r"^<[a-z0-9-]+>$", f"{name}: identifiers are placeholders")

    def test_refuses_a_partial_import_that_leaves_a_reference_behind(self):
        spec = importlib.util.spec_from_file_location("import_template", ROOT / "scripts" / "cfn" / "import-template.py")
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        wanted = [{"ResourceType": "AWS::IAM::UserPolicy", "LogicalResourceId": "BackupUserPolicy",
                   "ResourceIdentifier": {"PolicyName": "<p>", "UserName": "<u>"}}]
        with self.assertRaises(SystemExit):
            module.build(load("backup"), wanted)


if __name__ == "__main__":
    unittest.main(verbosity=2)
