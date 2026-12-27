"""Local transport and GitHub fixture for the Cedar Almanac example."""

import json
import os
from pathlib import Path
import shlex
import subprocess
import sys


REMOTE = Path(os.environ["FIXTURE_REMOTE"])


def remote_commit(branch):
    return subprocess.check_output(
        ["git", "--git-dir", str(REMOTE), "rev-parse", f"refs/heads/{branch}"], text=True,
    ).strip()


def github(args):
    assert args[:4] == ["api", "--hostname", "github.com", "--method"], args
    method, endpoint, *flags = args[4:]
    assert endpoint in {"repos/example/cedar-almanac/pulls", "repos/example/cedar-almanac/pulls/17"}, args
    path = Path(os.environ["FIXTURE_PR"])
    with path.with_suffix(".log").open("a", encoding="utf-8") as log:
        log.write(f"{method} {endpoint}\n")

    if method == "POST":
        assert flags == ["--input", "-"], flags
        assert not path.exists()
        data = json.load(sys.stdin)
        assert set(data) == {"title", "body", "head", "base"}, data
        assert data["title"] == "Add frost dates", data
        assert data["body"] == "Records the first frost date.\n", data
        path.write_text(json.dumps(data), encoding="utf-8")
    elif not path.exists():
        assert method == "GET" and not endpoint.endswith("/17")
        assert flags == [
            "-f", "state=open", "-f", "head=example:feature/frost-dates",
            "-f", "base=release/stable", "-f", "per_page=100",
        ], flags
        print("[]")
        return

    data = json.loads(path.read_text(encoding="utf-8"))
    head_repo = os.environ.get("FIXTURE_PR_HEAD_REPO", "Example/Cedar-Almanac")
    result = {
        "state": "open",
        "number": 17,
        "head": {"ref": data["head"], "sha": remote_commit(data["head"]), "repo": {"full_name": head_repo}},
        "base": {
            "ref": data["base"],
            "sha": os.environ.get("FIXTURE_PR_BASE_SHA") or remote_commit(data["base"]),
            "repo": {"full_name": "Example/Cedar-Almanac"},
        },
    }
    print(json.dumps([result] if method == "GET" and not endpoint.endswith("/17") else result))


def ssh(args):
    program, repo = shlex.split(args[-1])
    assert repo == "Example/Cedar-Almanac.git", args
    assert "git@github.com" in args, args
    assert program in {"git-upload-pack", "git-receive-pack"}, args
    os.execvp(program, [program, str(REMOTE)])


if __name__ == "__main__":
    service, *args = sys.argv[1:]
    {"gh": github, "ssh": ssh}[service](args)
