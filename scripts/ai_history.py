"""Save cue reservations before publishing, including when jobs finish concurrently."""
import argparse
import json
import subprocess
import time
from pathlib import Path

from scripts.ai_quality import same_cue


def reserve(directory, run_id):
    pending = list(directory.glob("*.json"))
    new_files = set(git(directory, "ls-files", "--others", "--exclude-standard").stdout.splitlines())
    records = {p.name: p.read_text() for p in pending if p.name in new_files}
    if not records:
        raise RuntimeError("No new cue reservations to publish")
    for attempt in range(5):
        git(directory, "fetch", "origin", "refs/heads/ai-cue-history")
        untracked = set(git(directory, "ls-files", "--others", "--exclude-standard").stdout.splitlines())
        for name in records.keys() & untracked:
            (directory / name).unlink()
        git(directory, "checkout", "--detach", "FETCH_HEAD")
        current = [json.loads(p.read_text()) for p in directory.glob("*.json")]
        all_cues = [cue for row in current for cue in row["cues"]]
        for name, content in records.items():
            row = json.loads(content)
            destination = directory / name
            if destination.exists() and row in current and row.get("run_id") == run_id:
                continue
            if destination.exists() or any(same_cue(cue, old) for cue in row["cues"] for old in all_cues):
                raise RuntimeError("A cue was reserved by another run. Generate a replacement before publishing.")
            destination.write_text(content)
            git(directory, "add", "--", name)
            all_cues.extend(row["cues"])
        if not git(directory, "diff", "--cached", "--name-only").stdout.strip():
            return
        git(directory, "-c", "user.name=github-actions", "-c",
            "user.email=41898282+github-actions[bot]@users.noreply.github.com",
            "commit", "-m", f"Record AI cues for run {run_id}")
        result = git(directory, "push", "origin", "HEAD:ai-cue-history", check=False)
        if result.returncode == 0:
            return
        if not any(reason in result.stderr for reason in ("fetch first", "non-fast-forward",
                                                            "cannot lock ref")):
            raise RuntimeError(result.stderr.strip())
        time.sleep(attempt + 1)
    raise RuntimeError("Cue history kept changing. Re-run publication to try again.")


def git(directory, *args, check=True):
    return subprocess.run(["git", "-C", str(directory), *args], check=check,
                          text=True, capture_output=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("history", type=Path)
    parser.add_argument("run_id")
    args = parser.parse_args()
    reserve(args.history, args.run_id)
