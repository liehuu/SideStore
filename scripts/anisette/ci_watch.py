#!/usr/bin/env python
"""Poll the CI run for one commit and fetch the outcome.

Auth comes from git's credential helper (gh is not installed), and every
request goes out with --noproxy: in this environment api.github.com is only
reachable directly, while the release-asset download needs the local proxy.
The job list is checked separately from the run itself, because a run whose
conclusion is `failure` but whose /jobs total_count is 0 produced no job at
all — that is a workflow problem, not a build failure.
"""
import json
import subprocess
import sys
import time

REPO = "liehuu/SideStore"
SHA = sys.argv[1]
TIMEOUT = 1200
MAX_WAIT = 60

BAD_WORDS = ("proxy",)


def curl(url):
    out = subprocess.run(
        ["curl", "-sS", "--noproxy", "*", "-H", "Authorization: token " + token(),
         "-H", "Accept: application/vnd.github+json", url],
        capture_output=True, timeout=90)
    if out.returncode != 0:
        return None, out.stderr.decode()[:200]
    try:
        return json.loads(out.stdout.decode()), None
    except Exception as e:  # noqa: BLE001
        return None, f"{e}: {out.stdout[:200]!r}"


_token = None


def token():
    global _token
    if _token:
        return _token
    out = subprocess.run(
        ["git", "credential", "fill"],
        input="protocol=https\nhost=github.com\n\n",
        capture_output=True, text=True)
    for line in out.stdout.splitlines():
        if line.startswith("password="):
            _token = line[len("password="):]
            break
    if not _token:
        raise SystemExit("no credential token; run git credential fill manually")
    return _token


def main():
    run = None
    deadline = time.time() + TIMEOUT
    while time.time() < deadline:
        data, err = curl(f"https://api.github.com/repos/{REPO}/actions/runs?head_sha={SHA}&per_page=5")
        if err:
            print(f"api error: {err}")
        elif isinstance(data, dict) and data.get("total_count"):
            run = data["workflow_runs"][0]
            print(f"run {run['id']} status={run['status']} "
                  f"conclusion={run['conclusion']} event={run.get('event')}")
            if run["status"] == "completed":
                break
        else:
            print("no run yet for this sha")
        time.sleep(20)
    if not run:
        print("TIMEOUT: never saw a run for this sha")
        return 1

    rid = run["id"]
    jobs, err = curl(f"https://api.github.com/repos/{REPO}/actions/runs/{rid}/jobs")
    if err:
        print(f"jobs error: {err}")
    elif isinstance(jobs, dict):
        total = jobs.get("total_count", 0)
        print(f"jobs total_count={total}")
        for j in jobs.get("jobs", []):
            print(f"  job={j['name']} conclusion={j['conclusion']}")
        if total == 0:
            print("!! total_count == 0: no job was produced at all — "
                  "look at the workflow file, not the build")
    arts, err = curl(f"https://api.github.com/repos/{REPO}/actions/runs/{rid}/artifacts")
    if isinstance(arts, dict):
        for a in arts.get("artifacts", []):
            print(f"artifact: {a['name']} {a['size_in_bytes']} bytes "
                  f"expired={a.get('expired')}")
    return 0 if run["conclusion"] == "success" else 2


if __name__ == "__main__":
    sys.exit(main())