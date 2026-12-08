#!/usr/bin/env python3
"""renovate-watch.py -- say so when Renovate has stopped running.

Renovate runs from a scheduled GitHub Actions workflow in the private
repository named by "runner" in scripts/renovate-watch.json. A scheduled
workflow that GitHub does not start leaves no failed run to alert on, so
this check looks for the absence: it exits 1, and prints what is stale and
since when, when

  - the runner has no completed run of its Renovate workflow in the last
    runner_max_hours hours; or
  - a listed platform repository has had neither a pull request from a
    Renovate identity nor an update to its Dependency Dashboard issue in
    the last repo_max_days days (a repository younger than that is given
    until it is older), and is not listed under "exempt" (a
    repository name mapped to the reason it needs no Renovate activity).

  renovate-watch.py [--config FILE] [--now ISO8601]

GH_TOKEN must be set (gh is the API client). Reading the runner's runs needs
a token that can read that private repository's Actions metadata: set
RUNNER_TOKEN to it; without it the runner cannot be checked, which is
itself reported as a failure unless --skip-runner is given (the dry run on
pull requests does this, since pull requests never see secrets).
Everything else reads public repositories.
"""
import argparse
import datetime as dt
import json
import os
import pathlib
import subprocess
import sys

ROOT = pathlib.Path(__file__).resolve().parent


def parse(ts):
    return dt.datetime.strptime(ts, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=dt.timezone.utc)


def fmt(t):
    return t.strftime("%Y-%m-%d %H:%M UTC")


def gh_json(path, token=None, **params):
    env = dict(os.environ)
    if token:
        env["GH_TOKEN"] = token
    args = ["gh", "api", "-X", "GET", path]
    for k, v in params.items():
        args += ["-f", f"{k}={v}"]
    out = subprocess.run(args, capture_output=True, text=True, env=env)
    if out.returncode != 0:
        raise RuntimeError(out.stderr.strip()[:300] or "gh api failed")
    return json.loads(out.stdout)


def latest_runner_run(cfg, api, token):
    """Creation time of the newest completed run, or None."""
    data = api(f"repos/{cfg['runner']}/actions/workflows/{cfg['runner_workflow']}/runs",
               token, status="completed", per_page=20)
    runs = [r for r in data.get("workflow_runs", []) if r.get("status") == "completed"]
    return max((parse(r["created_at"]) for r in runs), default=None)


def latest_repo_activity(repo, cfg, api, now):
    """Newest Renovate pull request or Dependency Dashboard update, as (time, what).

    Lists pull requests newest first and stops once they are older than the
    limit, so a repository with many human pull requests is still read fully
    for the window that matters.
    """
    cutoff = now - dt.timedelta(days=cfg["repo_max_days"])
    found = []
    for page in range(1, 11):
        prs = api(f"repos/{repo}/pulls", None, state="all", sort="created",
                  direction="desc", per_page=100, page=page)
        for pr in prs:
            if pr["user"]["login"] in cfg["authors"]:
                found.append((parse(pr["created_at"]), "pull request"))
        if found or len(prs) < 100 or parse(prs[-1]["created_at"]) < cutoff:
            break
    issues = api(f"repos/{repo}/issues", None, state="open", sort="updated",
                 direction="desc", per_page=100)
    for item in issues:
        if "pull_request" not in item and item["title"].strip() == "Dependency Dashboard":
            found.append((parse(item["updated_at"]), "dependency dashboard"))
    return max(found, default=(None, None))


def check(cfg, now, api, runner_token, skip_runner=False):
    problems = []
    if not skip_runner:
        if not runner_token:
            problems.append(f"{cfg['runner']}: its runs cannot be read, because RUNNER_TOKEN is not set.")
        else:
            try:
                last = latest_runner_run(cfg, api, runner_token)
            except RuntimeError as e:
                problems.append(f"{cfg['runner']}: its runs cannot be read ({e}).")
            else:
                limit = dt.timedelta(hours=cfg["runner_max_hours"])
                if last is None:
                    problems.append(f"{cfg['runner']}: no completed run found.")
                elif now - last > limit:
                    problems.append(
                        f"{cfg['runner']}: no completed run since {fmt(last)} "
                        f"({(now - last).total_seconds() / 3600:.0f} hours ago; the limit is {cfg['runner_max_hours']}).")
    limit = dt.timedelta(days=cfg["repo_max_days"])
    for repo in cfg["repos"]:
        if repo in cfg.get("exempt", {}):
            continue
        try:
            last, what = latest_repo_activity(repo, cfg, api, now)
        except RuntimeError as e:
            problems.append(f"{repo}: its Renovate activity cannot be read ({e}).")
            continue
        if last is None:
            # A repository younger than the window has had no chance yet; once
            # it is older, it has never had Renovate activity since it began.
            try:
                born = parse(api(f"repos/{repo}", None)["created_at"])
            except RuntimeError as e:
                problems.append(f"{repo}: its creation date cannot be read ({e}).")
                continue
            if now - born > limit:
                problems.append(f"{repo}: no Renovate pull request or dashboard activity since it was created on {fmt(born)}.")
        elif now - last > limit:
            problems.append(f"{repo}: no Renovate activity since {fmt(last)} "
                            f"(newest was a {what}; the limit is {cfg['repo_max_days']} days).")
    return problems


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--config", default=str(ROOT / "renovate-watch.json"))
    ap.add_argument("--now")
    ap.add_argument("--skip-runner", action="store_true")
    a = ap.parse_args(argv)
    cfg = json.loads(pathlib.Path(a.config).read_text())
    now = parse(a.now) if a.now else dt.datetime.now(dt.timezone.utc)
    problems = check(cfg, now, gh_json, os.environ.get("RUNNER_TOKEN"), a.skip_runner)
    if problems:
        print("Renovate looks stalled:")
        for p in problems:
            print(f"- {p}")
        return 1
    print("Renovate is running: the runner and every listed repository are within their limits.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
