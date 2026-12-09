#!/usr/bin/env python3
"""Tests for review/tiers.py and review/run-review.

Run: python3 review/tests/test_review.py

Nothing here reaches the network or spends model usage. A fake GitHub
(fake_github.py) answers on a local port, a fake `claude` script stands in for
the model, and the repository under review is a local bare git repository.
"""

from __future__ import annotations

import base64
import importlib.machinery
import importlib.util
import json
import os
import shutil
import subprocess
import sys
import tempfile
import textwrap
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
REVIEW = os.path.dirname(HERE)
sys.path.insert(0, HERE)
sys.path.insert(0, REVIEW)

import tiers  # noqa: E402
from fake_github import APP_ID, FakeGitHub  # noqa: E402

loader = importlib.machinery.SourceFileLoader("run_review", os.path.join(REVIEW, "run-review"))
spec = importlib.util.spec_from_loader("run_review", loader)
rr = importlib.util.module_from_spec(spec)
loader.exec_module(rr)


def load_json(path):
    with open(path) as f:
        return json.load(f)


def load_text(path):
    with open(path) as f:
        return f.read()


def write(path, text):
    with open(path, "w") as f:
        f.write(text)


def block(obj) -> str:
    return "Some reasoning.\n\n```review-verdict\n" + json.dumps(obj) + "\n```\n"


MERGE = {"verdict": "merge", "summary": "Ran go test; nothing failed.", "findings": []}
FINDING = {"file": "internal/session/csrf.go", "line": 88, "title": "Empty token accepted",
           "command": "go test ./internal/session -run TestEmpty", "observed": "FAIL: accepted"}
FIX = {"verdict": "fix-first", "summary": "One proven defect.", "findings": [FINDING]}


class TierMatching(unittest.TestCase):
    def test_glob_semantics(self):
        cases = [
            ("ansible/**", "ansible/roles/x/tasks/main.yml", True),
            ("ansible/**", "ansible", False),
            ("ansible/", "ansible/site.yml", True),
            ("a/**/b.go", "a/b.go", True),
            ("a/**/b.go", "a/x/y/b.go", True),
            ("a/**/b.go", "a/x/y/c.go", False),
            ("**/session.go", "internal/session/session.go", True),
            ("**/session.go", "session.go", True),
            ("internal/session/*.go", "internal/session/csrf.go", True),
            ("internal/session/*.go", "internal/session/sub/x.go", False),
            ("Dockerfile", "Dockerfile", True),
            ("Dockerfile", "app/Dockerfile", False),
            ("deploy?.sh", "deploy1.sh", True),
            ("deploy?.sh", "deploy12.sh", False),
            ("**", "anything/at/all", True),
            ("a.b", "aXb", False),
        ]
        for pattern, path, want in cases:
            with self.subTest(pattern=pattern, path=path):
                self.assertEqual(tiers.matches([pattern], path), want)

    def test_classify_first_and_second(self):
        pats = ["internal/session/**", "deployd/**"]
        self.assertEqual(tiers.classify(pats, ["README.md", "docs/a.md"]), ("first", []))
        tier, hit = tiers.classify(pats, ["README.md", "deployd/main.go"])
        self.assertEqual((tier, hit), ("second", ["deployd/main.go"]))

    def test_floor_cannot_be_switched_off(self):
        # Even a file that lists nothing relevant treats these as second tier.
        for path in (".backbar/review-tiers", ".github/workflows/ci.yml", ".github/CODEOWNERS"):
            self.assertEqual(tiers.classify(["x/**"], [path])[0], "second", path)

    def test_validator_refuses_bad_lines(self):
        bad = {
            "/abs/path": "starts with /",
            "!negated/**": "negation",
            "a/**b": "whole path segment",
            "a b": "whitespace",
            "a/../b": ". or ..",
            "a//b": "empty path segment",
            "a/[x]": "bracket",
            "a\\b": "backslash",
        }
        for line, word in bad.items():
            with self.subTest(line=line):
                problems = tiers.validate(line + "\n")
                self.assertEqual(len(problems), 1, problems)
                self.assertIn(word, problems[0])

    def test_validator_refuses_empty_and_duplicate(self):
        self.assertTrue(tiers.validate("# only a comment\n\n"))
        dup = tiers.validate("a/**\nb/**\na/**\n")
        self.assertEqual(len(dup), 1)
        self.assertIn("repeats line 1", dup[0])

    def test_validator_accepts_comments_and_blank_lines(self):
        self.assertEqual(tiers.validate("# why\n\ndeployd/**\n  internal/*.go  \n"), [])

    def test_validator_with_root_refuses_a_pattern_that_matches_nothing(self):
        root = tempfile.mkdtemp()
        os.makedirs(os.path.join(root, "src"))
        write(os.path.join(root, "src", "a.go"), "")
        self.assertEqual(tiers.validate("src/**\n", root), [])
        dead = tiers.validate("src/**\ngone/**\n", root)
        self.assertEqual(len(dead), 1)
        self.assertIn("matches no file", dead[0])

    def test_cli_exit_codes_and_classify(self):
        d = tempfile.mkdtemp()
        good, bad = os.path.join(d, "good"), os.path.join(d, "bad")
        write(good, "deployd/**\n")
        write(bad, "!x\n")
        self.assertEqual(tiers.main(["tiers.py", good]), 0)
        self.assertEqual(tiers.main(["tiers.py", bad]), 1)
        self.assertEqual(tiers.main(["tiers.py", os.path.join(d, "missing")]), 1)


class VerdictParsing(unittest.TestCase):
    def test_merge_and_fix_first_parse(self):
        self.assertEqual(rr.parse_verdict(block(MERGE))["verdict"], "merge")
        v = rr.parse_verdict(block(FIX))
        self.assertEqual(v["findings"][0]["line"], 88)

    def fails(self, text, word=""):
        with self.assertRaises(rr.Incomplete) as cm:
            rr.parse_verdict(text)
        self.assertIn(word, str(cm.exception))

    def test_missing_verdict_fails_closed(self):
        self.fails("I looked and it seems fine. Merge.", "no review-verdict block")
        self.fails("", "no review-verdict block")
        self.fails("VERDICT: merge", "no review-verdict block")

    def test_malformed_verdict_fails_closed(self):
        self.fails("```review-verdict\n{not json\n```", "not valid JSON")
        self.fails("```review-verdict\n[1, 2]\n```", "not a JSON object")
        self.fails(block({"verdict": "approve", "findings": []}), "neither merge nor fix-first")
        self.fails(block({"verdict": "merge"}), "findings is not a list")
        self.fails("```review-verdict\n" + json.dumps(MERGE) + "\n", "no review-verdict block")  # unterminated

    def test_two_blocks_fail_closed(self):
        self.fails(block(FIX) + block(MERGE), "more than one")

    def test_merge_with_a_finding_fails_closed(self):
        self.fails(block({"verdict": "merge", "findings": [FINDING]}), "merge but findings")

    def test_fix_first_needs_a_finding(self):
        self.fails(block({"verdict": "fix-first", "findings": []}), "no finding")

    def test_each_finding_needs_file_line_and_proof(self):
        for key in ("file", "title", "command", "observed"):
            bad = {k: v for k, v in FINDING.items() if k != key}
            with self.subTest(missing=key):
                self.fails(block({"verdict": "fix-first", "findings": [bad]}), key)
        for line in (0, -3, "88", None, True, 1.5):
            with self.subTest(line=line):
                self.fails(block({"verdict": "fix-first", "findings": [{**FINDING, "line": line}]}), "line")
        self.fails(block({"verdict": "fix-first", "findings": [{**FINDING, "command": "  "}]}), "command")

    def test_extract_text_reads_the_json_result_and_fails_on_error(self):
        self.assertEqual(rr.extract_text(json.dumps({"type": "result", "subtype": "success", "result": "hi"})), "hi")
        self.assertEqual(rr.extract_text("plain text"), "plain text")
        for obj in ({"subtype": "error_max_turns", "result": "x"}, {"is_error": True, "result": "x"},
                    {"subtype": "success"}):
            with self.assertRaises(rr.Incomplete):
                rr.extract_text(json.dumps(obj))


class ApiKeyRefusal(unittest.TestCase):
    OK = {"CLAUDE_CODE_OAUTH_TOKEN": "sk-ant-oat-fake"}

    def test_clean_environment_returns_the_token(self):
        self.assertEqual(rr.guard_environment(self.OK), "sk-ant-oat-fake")

    def test_api_key_is_refused_even_when_empty(self):
        for value in ("sk-ant-api03-real", ""):
            with self.subTest(value=value), self.assertRaises(rr.ReviewError) as cm:
                rr.guard_environment({**self.OK, "ANTHROPIC_API_KEY": value})
            self.assertIn("ANTHROPIC_API_KEY", str(cm.exception))
            self.assertNotIn("sk-ant-api03-real", str(cm.exception))

    def test_other_billing_routes_are_refused(self):
        for env in ({"ANTHROPIC_AUTH_TOKEN": "x"}, {"CLAUDE_CODE_USE_BEDROCK": "1"}, {"CLAUDE_CODE_USE_VERTEX": "true"}):
            with self.subTest(env=env), self.assertRaises(rr.ReviewError):
                rr.guard_environment({**self.OK, **env})
        rr.guard_environment({**self.OK, "CLAUDE_CODE_USE_BEDROCK": "0"})

    def test_missing_oauth_token_is_refused(self):
        with self.assertRaises(rr.ReviewError):
            rr.guard_environment({})

    def test_main_refuses_before_any_network_or_model_run(self):
        fake = FakeGitHub()
        url = fake.start()
        try:
            marker = os.path.join(tempfile.mkdtemp(), "ran")
            claude = FakeClaude.script(marker=marker)
            code = rr.main(["--api-url", url, "--claude", claude, "o/r", "1"],
                           env={**self.OK, "ANTHROPIC_API_KEY": "sk-ant-api03-real"})
            self.assertEqual(code, 2)
            self.assertEqual(fake.requests, [])
            self.assertFalse(os.path.exists(marker))
        finally:
            fake.stop()


class FakeClaude:
    """Writes a fake `claude` script. It records how it was called, then answers as told."""

    @staticmethod
    def script(reply="", marker=None, mode="reply", exit_code=0):
        d = tempfile.mkdtemp()
        path = os.path.join(d, "claude")
        marker = marker or os.path.join(d, "called.json")
        with open(path, "w") as f:
            f.write(textwrap.dedent(f"""\
                #!{sys.executable}
                import json, os, subprocess, sys, time
                stdin = sys.stdin.read()
                head = subprocess.run(["git", "rev-parse", "HEAD"], capture_output=True, text=True).stdout.strip()
                remotes = subprocess.run(["git", "remote"], capture_output=True, text=True).stdout.strip()
                json.dump({{"argv": sys.argv[1:], "cwd": os.getcwd(), "stdin": stdin, "head": head,
                           "remotes": remotes, "env": dict(os.environ)}}, open({marker!r}, "w"))
                if {mode!r} == "hang":
                    time.sleep(60)
                sys.stdout.write(json.dumps({{"type": "result", "subtype": "success", "is_error": False,
                                             "result": {reply!r}}}))
                sys.exit({exit_code})
            """))
        os.chmod(path, 0o755)
        return path


def git(*args, cwd, env=None):
    subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True,
                   env={**os.environ, "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.org",
                        "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@example.org", **(env or {})})


def git_out(*args, cwd):
    return subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True, text=True).stdout.strip()


class EndToEnd(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.root = tempfile.mkdtemp()
        key = os.path.join(cls.root, "app.pem")
        subprocess.run(["openssl", "genrsa", "-out", key, "2048"], check=True, capture_output=True)
        cls.pem = load_text(key)
        subprocess.run(["openssl", "rsa", "-in", key, "-pubout", "-out", os.path.join(cls.root, "app.pub")],
                       check=True, capture_output=True)
        # A repository with a base commit and three descendants, served from a local bare repo.
        work = os.path.join(cls.root, "work")
        os.makedirs(work)
        git("init", "-q", "-b", "main", cwd=work)
        write(os.path.join(work, "README.md"), "one\n")
        git("add", ".", cwd=work)
        git("commit", "-qm", "base", cwd=work)
        cls.base = git_out("rev-parse", "HEAD", cwd=work)
        cls.heads = []
        for i in range(1, 5):
            write(os.path.join(work, "README.md"), f"v{i}\n")
            git("commit", "-qam", f"c{i}", cwd=work)
            cls.heads.append(git_out("rev-parse", "HEAD", cwd=work))
        bare = os.path.join(cls.root, "git", "o", "r.git")
        os.makedirs(os.path.dirname(bare))
        git("clone", "-q", "--bare", work, bare, cwd=cls.root)
        git("config", "uploadpack.allowAnySHA1InWant", "true", cwd=bare)

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.root, ignore_errors=True)

    def env(self, **extra):
        return {"CLAUDE_CODE_OAUTH_TOKEN": "sk-ant-oat-fake", "REVIEW_APP_ID": str(APP_ID),
                "REVIEW_APP_PRIVATE_KEY": self.pem, **extra}

    def run_review(self, fake, claude, number=1, extra=(), env=None):
        url = fake.start()
        self.addCleanup(fake.stop)
        return rr.main(["--api-url", url, "--git-base", os.path.join(self.root, "git"), "--claude", claude,
                        *extra, "o/r", str(number)], env=env or self.env())

    def pr(self, head=None, files=("internal/session/csrf.go",), commits=None, **more):
        head = head or self.heads[0]
        return {"head_sha": head, "base_sha": self.base, "files": list(files),
                "commits": commits if commits is not None else [head], **more}

    TIERS = "internal/session/**\ndeployd/**\n"

    def fake(self, prs, **kw):
        return FakeGitHub(prs=prs, tier_files=kw.pop("tier_files", {self.base: self.TIERS}), **kw)

    # -- first tier
    def test_first_tier_posts_success_without_running_the_model(self):
        called = os.path.join(self.root, "never-1.json")
        claude = FakeClaude.script(marker=called)
        fake = self.fake({1: self.pr(files=["README.md", "docs/x.md"])})
        self.assertEqual(self.run_review(fake, claude), 0)
        posts = fake.posted()
        self.assertEqual(len(posts), 1)
        body = posts[0]["body"]
        self.assertEqual((body["name"], body["head_sha"], body["conclusion"]),
                         ("independent-review", self.heads[0], "success"))
        self.assertEqual(body["output"]["summary"], "first tier: no review needed")
        self.assertFalse(os.path.exists(called))

    def test_the_tier_file_is_read_from_the_base_commit_not_the_head(self):
        # The head version of the file (served for the head sha) lists nothing, but it must not be read.
        fake = self.fake({1: self.pr()}, tier_files={self.base: self.TIERS, self.heads[0]: "docs/**\n"})
        claude = FakeClaude.script(reply=block(MERGE))
        self.run_review(fake, claude)
        reads = [r for r in fake.requests if "/contents/" in r["path"]]
        self.assertEqual([r["query"]["ref"] for r in reads], [[self.base]])
        self.assertEqual(fake.posted()[-1]["body"]["output"]["title"], "Merge")

    def test_a_missing_or_invalid_tier_file_makes_everything_second_tier(self):
        for tier_files in ({}, {self.base: "!bad\n"}):
            with self.subTest(tier_files=tier_files):
                fake = self.fake({1: self.pr(files=["README.md"])}, tier_files=tier_files)
                claude = FakeClaude.script(reply=block(MERGE))
                self.run_review(fake, claude)
                self.assertEqual(fake.posted()[0]["body"]["status"], "in_progress")

    def test_changing_the_tier_file_is_always_second_tier(self):
        fake = self.fake({1: self.pr(files=[".backbar/review-tiers"])}, tier_files={self.base: self.TIERS})
        self.run_review(fake, FakeClaude.script(reply=block(MERGE)))
        self.assertEqual(fake.posted()[0]["body"]["status"], "in_progress")

    def test_a_rename_out_of_a_second_tier_path_is_second_tier(self):
        files = [{"filename": "docs/csrf.go", "previous_filename": "internal/session/csrf.go"}]
        fake = self.fake({1: self.pr(files=files)})
        self.run_review(fake, FakeClaude.script(reply=block(MERGE)))
        self.assertEqual(fake.posted()[0]["body"]["status"], "in_progress")

    # -- second tier
    def test_merge_verdict_posts_success_on_the_head_sha(self):
        claude = FakeClaude.script(reply=block(MERGE))
        fake = self.fake({1: self.pr()})
        self.assertEqual(self.run_review(fake, claude), 0)
        start, end = fake.posted()
        self.assertEqual((start["method"], start["body"]["status"], start["body"]["head_sha"]),
                         ("POST", "in_progress", self.heads[0]))
        self.assertEqual(end["method"], "PATCH")
        self.assertEqual(end["body"]["conclusion"], "success")
        self.assertEqual(end["body"]["output"]["title"], "Merge")

    def test_fix_first_posts_failure_with_file_and_line(self):
        claude = FakeClaude.script(reply=block(FIX))
        fake = self.fake({1: self.pr()})
        self.run_review(fake, claude)
        end = fake.posted()[-1]["body"]
        self.assertEqual(end["conclusion"], "failure")
        self.assertTrue(end["output"]["title"].startswith("Fix first"))
        note = end["output"]["annotations"][0]
        self.assertEqual((note["path"], note["start_line"]), ("internal/session/csrf.go", 88))
        self.assertIn("go test ./internal/session -run TestEmpty", end["output"]["text"])
        self.assertIn("csrf.go:88", end["output"]["text"])

    def test_no_verdict_or_a_malformed_verdict_posts_failure_never_success(self):
        for reply in ("Looks good to me, merge it.", "```review-verdict\n{oops\n```", block({"verdict": "merge"})):
            with self.subTest(reply=reply[:30]):
                fake = self.fake({1: self.pr()})
                self.run_review(fake, FakeClaude.script(reply=reply))
                conclusions = [p["body"].get("conclusion") for p in fake.posted()]
                self.assertEqual(conclusions[-1], "failure")
                self.assertNotIn("success", conclusions)
                self.assertEqual(fake.posted()[-1]["body"]["output"]["title"], "Review did not complete")

    def test_a_nonzero_exit_and_a_timeout_post_failure(self):
        fake = self.fake({1: self.pr()})
        self.run_review(fake, FakeClaude.script(reply=block(MERGE), exit_code=3))
        self.assertEqual(fake.posted()[-1]["body"]["conclusion"], "failure")
        fake = self.fake({1: self.pr()})
        self.run_review(fake, FakeClaude.script(mode="hang"), extra=("--timeout", "1"))
        last = fake.posted()[-1]["body"]
        self.assertEqual(last["conclusion"], "failure")
        self.assertIn("1 second limit", last["output"]["summary"])

    def test_draft_and_closed_pull_requests_post_nothing(self):
        for more in ({"draft": True}, {"state": "closed"}):
            fake = self.fake({1: self.pr(**more)})
            self.run_review(fake, FakeClaude.script(reply=block(MERGE)))
            self.assertEqual(fake.posted(), [])

    # -- SHA pinning
    def test_the_check_is_posted_on_the_sha_that_was_reviewed_even_if_the_head_moves(self):
        called = os.path.join(self.root, "pin.json")
        claude = FakeClaude.script(reply=block(MERGE), marker=called)
        fake = self.fake({1: self.pr()}, move_head_after={1: (1, self.heads[1])})
        self.run_review(fake, claude)
        posted_shas = {p["body"]["head_sha"] for p in fake.posted() if "head_sha" in p["body"]}
        self.assertEqual(posted_shas, {self.heads[0]})
        for p in fake.posted():
            if p["method"] == "PATCH":
                self.assertEqual(p["path"].split("/")[-1], str(fake.runs[-1]["id"]))
        self.assertEqual([r["head_sha"] for r in fake.runs], [self.heads[0]])
        seen = load_json(called)
        self.assertEqual(seen["head"], self.heads[0], "the model saw exactly the pinned commit")
        self.assertNotEqual(self.heads[0], self.heads[1])
        self.assertIn(self.heads[0], seen["stdin"])
        self.assertNotIn(self.heads[1], seen["stdin"])

    def test_a_new_push_has_no_check_so_poll_reviews_it_again(self):
        # The earlier result is attached to the old sha only; the new head starts with none.
        fake = self.fake({1: self.pr(head=self.heads[1])},
                         check_runs=[{"sha": self.heads[0], "conclusion": "success", "title": "Merge"}])
        self.assertTrue(rr.needs_review(rr.GitHub(fake.start()), "o/r", self.heads[1], APP_ID, 60, {}))
        self.addCleanup(fake.stop)
        self.assertFalse(rr.needs_review(rr.GitHub(fake.server and f"http://127.0.0.1:{fake.server.server_address[1]}"),
                                         "o/r", self.heads[0], APP_ID, 60, {}))

    # -- what the model is given
    def test_the_model_run_is_scoped_cheap_and_credentialed_only_by_the_oauth_token(self):
        called = os.path.join(self.root, "scope.json")
        claude = FakeClaude.script(reply=block(MERGE), marker=called)
        fake = self.fake({1: self.pr()})
        self.run_review(fake, claude, env=self.env(REVIEW_EXTRA_TOOLS="Bash(make lint:*)"))
        seen = load_json(called)
        argv = seen["argv"]
        self.assertEqual(argv[argv.index("--max-turns") + 1], "40")
        self.assertEqual(argv[argv.index("--permission-mode") + 1], "dontAsk")
        allowed = argv[argv.index("--allowedTools") + 1].split(",")
        denied = argv[argv.index("--disallowedTools") + 1].split(",")
        for tool in ("Edit", "Write", "WebFetch"):
            self.assertNotIn(tool, allowed)
            self.assertIn(tool, denied)
        self.assertIn("Bash(make lint:*)", allowed)
        self.assertIn("user", argv[argv.index("--setting-sources") + 1])
        self.assertIn("Independent review procedure", argv[argv.index("--append-system-prompt") + 1])
        env = seen["env"]
        self.assertEqual(env["CLAUDE_CODE_OAUTH_TOKEN"], "sk-ant-oat-fake")
        self.assertEqual(env["CLAUDE_CODE_SUBPROCESS_ENV_SCRUB"], "1")
        for name in ("REVIEW_APP_PRIVATE_KEY", "REVIEW_APP_ID", "ANTHROPIC_API_KEY"):
            self.assertNotIn(name, env)
        self.assertNotEqual(env["HOME"], os.environ.get("HOME"))
        self.assertEqual(seen["remotes"], "", "the checkout keeps no remote and no token")
        self.assertNotIn("ghs_faketoken", json.dumps(seen))
        self.assertNotIn("author", seen["stdin"].lower().replace("author's", ""))
        self.assertIn(f"git diff {self.base}...{self.heads[0]}", seen["stdin"])

    def test_the_check_is_signed_in_as_the_app(self):
        claude = FakeClaude.script(reply=block(MERGE))
        fake = self.fake({1: self.pr(files=["README.md"])})
        self.run_review(fake, claude)
        app_calls = [r for r in fake.requests if r["path"] in ("/repos/o/r/installation", "/app/installations/99/access_tokens")]
        self.assertEqual(len(app_calls), 2)
        jwt = app_calls[0]["auth"].split(" ", 1)[1]
        head, claims, sig = jwt.split(".")
        pad = lambda s: s + "=" * (-len(s) % 4)  # noqa: E731
        self.assertEqual(json.loads(base64.urlsafe_b64decode(pad(claims)))["iss"], str(APP_ID))
        sigfile = os.path.join(self.root, "sig.bin")
        with open(sigfile, "wb") as f:
            f.write(base64.urlsafe_b64decode(pad(sig)))
        ok = subprocess.run(["openssl", "dgst", "-sha256", "-verify", os.path.join(self.root, "app.pub"),
                             "-signature", sigfile], input=f"{head}.{claims}".encode(), capture_output=True)
        self.assertEqual(ok.returncode, 0, ok.stderr)
        narrowed = app_calls[1]["body"]
        self.assertEqual(narrowed["permissions"],
                         {"checks": "write", "pull_requests": "read", "contents": "read", "metadata": "read"})
        self.assertEqual(fake.posted()[0]["auth"], "Bearer ghs_faketoken")

    # -- rounds and re-review
    def test_a_re_review_is_given_the_earlier_findings_to_re_run(self):
        called = os.path.join(self.root, "rereview.json")
        claude = FakeClaude.script(reply=block(MERGE), marker=called)
        fake = self.fake({1: self.pr(head=self.heads[1], commits=[self.heads[0], self.heads[1]])},
                         check_runs=[{"sha": self.heads[0], "title": "Fix first: 1 finding", "text": "PROOF-OF-EARLIER-FINDING"}])
        self.run_review(fake, claude)
        self.assertIn("PROOF-OF-EARLIER-FINDING", load_json(called)["stdin"])

    def test_after_three_fix_first_rounds_the_pull_request_goes_to_the_owner(self):
        called = os.path.join(self.root, "never-2.json")
        claude = FakeClaude.script(reply=block(MERGE), marker=called)
        runs = [{"sha": s, "title": "Fix first: 1 finding", "text": "x"} for s in self.heads[:3]]
        fake = self.fake({1: self.pr(head=self.heads[3], commits=self.heads)}, check_runs=runs)
        self.run_review(fake, claude)
        last = fake.posted()[-1]["body"]
        self.assertEqual((last["conclusion"], last["output"]["title"]), ("failure", "Escalated to the owner"))
        self.assertEqual(last["head_sha"], self.heads[3])
        self.assertFalse(os.path.exists(called), "no model run is spent once the pull request is escalated")

    def test_two_earlier_rounds_still_get_a_review(self):
        claude = FakeClaude.script(reply=block(MERGE))
        runs = [{"sha": s, "title": "Fix first: 1 finding", "text": "x"} for s in self.heads[:2]]
        fake = self.fake({1: self.pr(head=self.heads[2], commits=self.heads[:3])}, check_runs=runs)
        self.run_review(fake, claude)
        self.assertEqual(fake.posted()[-1]["body"]["conclusion"], "success")

    def test_another_apps_check_is_not_counted(self):
        claude = FakeClaude.script(reply=block(MERGE))
        runs = [{"sha": s, "title": "Fix first: 1 finding", "app_id": 7} for s in self.heads[:3]]
        fake = self.fake({1: self.pr(head=self.heads[3], commits=self.heads)}, check_runs=runs)
        self.run_review(fake, claude)
        self.assertEqual(fake.posted()[-1]["body"]["output"]["title"], "Merge")

    # -- poll mode
    def test_poll_once_reviews_only_what_has_no_check_yet(self):
        called = os.path.join(self.root, "poll.json")
        claude = FakeClaude.script(reply=block(MERGE), marker=called)
        prs = {1: self.pr(head=self.heads[0]), 2: self.pr(head=self.heads[1]), 3: self.pr(head=self.heads[2], draft=True)}
        fake = self.fake(prs, check_runs=[{"sha": self.heads[0], "conclusion": "success", "title": "Merge"}])
        url = fake.start()
        self.addCleanup(fake.stop)
        code = rr.main(["--poll", "--once", "--api-url", url, "--git-base", os.path.join(self.root, "git"),
                        "--claude", claude, "o/r"], env=self.env())
        self.assertEqual(code, 0)
        shas = {p["body"]["head_sha"] for p in fake.posted() if p["method"] == "POST"}
        self.assertEqual(shas, {self.heads[1]})

    def test_poll_skips_a_review_another_runner_has_just_started(self):
        fake = self.fake({1: self.pr()},
                         check_runs=[{"sha": self.heads[0], "status": "in_progress", "conclusion": None,
                                      "started_at": rr.now_iso()}])
        gh = rr.GitHub(fake.start())
        self.addCleanup(fake.stop)
        self.assertFalse(rr.needs_review(gh, "o/r", self.heads[0], APP_ID, 1200, {}))


class ManifestAndPrompt(unittest.TestCase):
    def test_the_manifest_asks_for_the_four_minimal_permissions_and_no_events(self):
        manifest = load_json(os.path.join(REVIEW, "app-manifest.json"))
        self.assertEqual(manifest["default_permissions"],
                         {"checks": "write", "pull_requests": "read", "contents": "read", "metadata": "read"})
        self.assertEqual(manifest["default_events"], [])
        self.assertFalse(manifest["public"])
        self.assertFalse(manifest["hook_attributes"]["active"])

    def test_create_app_page_carries_the_manifest(self):
        loader = importlib.machinery.SourceFileLoader("create_app", os.path.join(REVIEW, "create-app"))
        mod = importlib.util.module_from_spec(importlib.util.spec_from_loader("create_app", loader))
        loader.exec_module(mod)
        manifest = mod.load_manifest()
        page = mod.form_page(manifest, None, "abc")
        self.assertIn("https://github.com/settings/apps/new?state=abc", page)
        self.assertIn("&quot;checks&quot;: &quot;write&quot;", page)
        self.assertIn("organizations/acme/settings/apps/new", mod.form_page(manifest, "acme", "abc"))

    def test_the_prompt_is_versioned_and_states_the_method(self):
        text, version = rr.read_prompt()
        self.assertEqual(version, "1")
        for phrase in ("honest but mistaken", "contains a hostile author", "review-verdict", "fix-first",
                       "run each earlier proof again", "After three fix-first verdicts"):
            self.assertIn(phrase, text.replace("\n", " ").replace("  ", " "))


if __name__ == "__main__":
    unittest.main()
