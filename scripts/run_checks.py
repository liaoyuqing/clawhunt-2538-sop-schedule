"""Produce the evidence under docs/checks.

Runs the acceptance suites one file at a time so each log answers one AC, plus
the full suite, and writes a machine readable matrix. Requires
SOP_TEST_DATABASE_URL, exactly like the tests themselves.
"""

from __future__ import annotations

import os
import platform
import re
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CHECKS = ROOT / "docs" / "checks"

SUITES = [
    ("ac1-frozen-time", "tests/test_ac1_frozen_time.py", "AC1 frozen clock: a due template creates instances for eligible objects"),
    ("ac2-concurrent-workers", "tests/test_ac2_concurrent_workers.py", "AC2 two workers on the same batch run it once"),
    ("ac3-dry-run", "tests/test_ac3_dry_run.py", "AC3 dry-run list equals the created set"),
    ("ac4-dedupe", "tests/test_ac4_dedupe.py", "AC4 no re-trigger inside the dedupe window"),
    ("unit-schedule-registry", "tests/test_schedule.py tests/test_registry.py tests/test_scan_queries.py", "cron, presets, registry, scan predicates"),
    ("api-contract", "tests/test_api.py", "HTTP contract, 422 refusal path, dry-run endpoint"),
]

RESULT = re.compile(r"^(?P<node>tests/\S+::\S+)\s+(?P<outcome>PASSED|FAILED|ERROR|SKIPPED)", re.MULTILINE)


def run(args: list[str], log: Path) -> tuple[int, str]:
    env = dict(os.environ)
    env.setdefault("PYTHONIOENCODING", "utf-8")
    proc = subprocess.run(args, cwd=str(ROOT), capture_output=True, text=True, env=env)
    body = proc.stdout + proc.stderr
    log.write_text(body, encoding="utf-8")
    return proc.returncode, body


def main() -> int:
    CHECKS.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

    env_lines = [
        "checked_at " + stamp,
        "python " + platform.python_version(),
        "platform " + platform.platform(),
        "postgres " + postgres_version(),
        "database " + masked(os.environ.get("SOP_TEST_DATABASE_URL", "")),
    ]
    (CHECKS / "environment.log").write_text("\n".join(env_lines) + "\n", encoding="utf-8")

    matrix: list[str] = ["ac,suite,test,expected,observed,log"]
    failures = 0

    for slug, targets, purpose in SUITES:
        log = CHECKS / (slug + ".log")
        args = [sys.executable, "-m", "pytest", "-v", "--no-header", "-p", "no:cacheprovider", *targets.split()]
        code, body = run(args, log)
        if code != 0:
            failures += 1
        for match in RESULT.finditer(body):
            matrix.append(
                ",".join(
                    [
                        slug.split("-")[0].upper() if slug.startswith("ac") else "support",
                        slug,
                        match.group("node").split("::")[-1],
                        "PASSED",
                        match.group("outcome"),
                        "docs/checks/" + slug + ".log",
                    ]
                )
            )
        print("%-28s exit=%d  %s" % (slug, code, purpose))

    log = CHECKS / "pytest.log"
    code, _ = run([sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider"], log)
    if code != 0:
        failures += 1
    print("%-28s exit=%d  full suite" % ("pytest", code))

    (CHECKS / "ac-matrix.log").write_text("\n".join(matrix) + "\n", encoding="utf-8")
    print("matrix rows:", len(matrix) - 1, "failing suites:", failures)
    return 1 if failures else 0


def postgres_version() -> str:
    try:
        import psycopg
        from sqlalchemy.engine import make_url

        url = make_url(os.environ["SOP_TEST_DATABASE_URL"])
        with psycopg.connect(
            host=url.host, port=url.port or 5432, user=url.username,
            password=url.password, dbname=url.database, connect_timeout=10,
        ) as conn:
            with conn.cursor() as cur:
                cur.execute("select version()")
                return str(cur.fetchone()[0]).split(" on ")[0]
    except Exception as exc:  # pragma: no cover - reported, never fatal
        return "unavailable (" + exc.__class__.__name__ + ")"


def masked(url: str) -> str:
    return re.sub(r"//[^@]+@", "//<credentials>@", url) if url else "unset"


if __name__ == "__main__":
    raise SystemExit(main())
