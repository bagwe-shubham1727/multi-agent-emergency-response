"""Seeds the web app's stores from the recorded results: metrics into Neon, event logs into Blob.

Run from the repository root after pulling the Vercel env::

    npx vercel env pull .env.local
    set -a; source .env.local; set +a
    PYTHONPATH=. .venv/bin/python scripts/seed_store.py [--dry-run]

Idempotent: a run whose row already has an ``events_url`` is not uploaded again.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
from pathlib import Path

from emergency_sim.evaluation.runner import METRICS_FILE, read_result, run_id
from server.store import RunStore

ROOTS = (Path("results/runs"), Path("results_llm/runs"))


def upload(path: Path, pathname: str) -> str:
    """Uploads one event log with the Vercel CLI and returns its public URL.

    The CLI reads ``BLOB_READ_WRITE_TOKEN`` from the inherited environment, so the token never
    appears on a command line (where ``ps`` would show it).
    """
    proc = subprocess.run(
        ["npx", "vercel", "blob", "put", str(path), "--pathname", pathname, "--access", "public",
         "--content-type", "application/x-ndjson", "--force"],
        capture_output=True, text=True, check=True,
    )
    out = proc.stdout + proc.stderr  # the CLI prints its "Success! <url>" line on stderr
    match = re.search(r"https://\S+\.blob\.vercel-storage\.com/\S+", out)
    if match is None:
        raise RuntimeError(f"no blob URL in CLI output for {path}: {out!r}")
    return match.group(0)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--dry-run", action="store_true", help="list what would be seeded, touch nothing")
    args = parser.parse_args()

    files = sorted(f for root in ROOTS for f in root.rglob(METRICS_FILE))
    if not files:
        raise SystemExit("no metrics.json under results/runs or results_llm/runs; run from the repo root")
    store = RunStore(os.environ.get("DATABASE_URL", ""))
    if not args.dry_run:
        if not (store.url and os.environ.get("BLOB_READ_WRITE_TOKEN")):
            raise SystemExit("DATABASE_URL and BLOB_READ_WRITE_TOKEN must be set (see the docstring)")
        store.migrate()

    uploaded = rows = 0
    for f in files:
        result = read_result(f)
        label = json.loads(f.read_text(encoding="utf-8"))["backend_label"]
        rid = run_id(result.spec, label)
        events_url = None if args.dry_run else (store.get(rid) or {}).get("events_url")
        if result.log_path is not None and events_url is None:
            events_url = "(upload)" if args.dry_run else upload(result.log_path, f"events/{rid}.jsonl")
            uploaded += 1
        row = {"run_id": rid, "scenario": result.spec.scenario, "condition": result.spec.condition.value,
               "backend": label, "seed": result.spec.seed, "repeat": result.spec.repeat, "source": "recorded",
               "metrics": result.metrics.model_dump(mode="json"), "events_url": events_url}
        if not args.dry_run:
            store.save(row, overwrite=True)
        rows += 1
        print(f"{rid}  events={'yes' if events_url else 'no'}", flush=True)
    print(f"{rows} runs, {uploaded} event logs uploaded{' (dry run)' if args.dry_run else ''}")


if __name__ == "__main__":
    main()
