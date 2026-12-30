"""Runs inside a throwaway sandbox container: unpacks the candidate files, runs pytest and bandit, prints JSON.

The candidate code is untrusted. It shares a process with its own tests, so these results are evidence for a
human reviewer, not proof; deployment is separately gated on a vetted build with the same code fingerprint.
"""

import base64
import json
import os
import subprocess
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

WORK = Path("/tmp/work")  # noqa: S108 - a tmpfs private to this container


def run(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run(args, cwd=WORK, capture_output=True, text=True, timeout=40, check=False)


def tests() -> dict:
    try:
        done = run(sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", "--junitxml=/tmp/report.xml", ".")
    except subprocess.TimeoutExpired:
        return {"ok": False, "total": 0, "passed": 0, "failed": 0, "cases": [], "output": "Tests timed out"}
    cases = []
    try:
        for case in ET.parse("/tmp/report.xml").iter("testcase"):  # noqa: S314 - written by pytest in this container
            failure = case.find("failure")
            if failure is None:
                failure = case.find("error")
            cases.append({"name": case.get("name"), "passed": failure is None,
                          "message": None if failure is None else (failure.get("message") or "")[:400]})
    except (OSError, ET.ParseError):
        pass
    passed = sum(c["passed"] for c in cases)
    return {"ok": done.returncode == 0 and bool(cases), "total": len(cases), "passed": passed,
            "failed": len(cases) - passed, "cases": cases, "output": (done.stdout + done.stderr)[-4000:]}


def security(names: list[str]) -> dict:
    targets = [n for n in names if not n.startswith("test_")]
    try:
        done = run("bandit", "-f", "json", "-q", *targets)
        report = json.loads(done.stdout)
    except (subprocess.TimeoutExpired, ValueError):
        return {"ran": False, "issues": []}
    return {"ran": True, "issues": [{"id": i["test_id"], "severity": i["issue_severity"].lower(),
                                     "text": i["issue_text"], "line": i["line_number"]} for i in report["results"]]}


def main() -> None:
    files = json.loads(base64.b64decode(os.environ.pop("SANDBOX_FILES")))
    WORK.mkdir(parents=True)
    for name, content in files.items():
        (WORK / name).write_text(content, encoding="utf-8")
    result = {"tests": tests(), "security": security(list(files))}
    print("\nSANDBOX_RESULT " + json.dumps(result))


if __name__ == "__main__":
    main()
