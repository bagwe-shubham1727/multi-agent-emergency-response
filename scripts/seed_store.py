"""Seeds the web app's stores from the recorded results: metrics into Neon, event logs into Blob.

Run from the repository root after pulling the Vercel env::

    npx vercel env pull .env.local
    set -a; source .env.local; set +a
    PYTHONPATH=. .venv/bin/python scripts/seed_store.py [--dry-run]

Idempotent: each log is stored under a name that includes its content hash, so an unchanged log is not
uploaded again, while a changed log gets a new URL (no stale CDN copy) and its old blob is deleted.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import subprocess
from pathlib import Path

from emergency_sim.evaluation.runner import METRICS_FILE, read_result, run_id
from server.store import RunStore

ROOTS = (Path("results/runs"), Path("results_llm/runs"))
VERCEL_CLI = "vercel@65.15.0"  # pinned: the blob commands' flags and output format change between releases


def blob_cli(*args: str) -> str:
    """Runs ``vercel blob`` with the read-write token; returns stdout+stderr.

    ``vercel env pull`` also writes ``VERCEL_OIDC_TOKEN``, and the CLI refuses an OIDC token without
    ``BLOB_STORE_ID``, so both are dropped. The CLI reads ``BLOB_READ_WRITE_TOKEN`` from the environment,
    so the token never appears on a command line (where ``ps`` would show it).
    """
    env = {k: v for k, v in os.environ.items() if k not in ("VERCEL_OIDC_TOKEN", "BLOB_STORE_ID")}
    proc = subprocess.run(["npx", "--yes", VERCEL_CLI, "blob", *args], capture_output=True, text=True, env=env,
                          timeout=300)
    out = proc.stdout + proc.stderr  # the CLI prints its "Success! <url>" line on stderr
    if proc.returncode:
        raise RuntimeError(f"vercel blob {args[0]} failed: {out.strip().splitlines()[-1:]}")
    return out


def upload(path: Path, pathname: str) -> str:
    """Uploads one event log and returns its public URL."""
    out = blob_cli("put", str(path), "--pathname", pathname, "--access", "public",
                   "--content-type", "application/x-ndjson", "--force")
    match = re.search(r"https://\S+\.blob\.vercel-storage\.com/\S+", out)
    if match is None:
        raise RuntimeError(f"no blob URL in CLI output for {path}: {out!r}")
    return match.group(0)


def blob_pathname(rid: str, log: Path) -> str:
    """Content-addressed pathname, so a regenerated log never reuses a URL a CDN may have cached."""
    return f"events/{rid}-{hashlib.sha256(log.read_bytes()).hexdigest()[:12]}.jsonl"


def delete(url: str) -> None:
    blob_cli("delete", url)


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
        # Live rows cache visitor runs computed by older code; drop them so they are recomputed.
        print(f"dropped {store.delete_live()} cached live runs", flush=True)

    uploaded = rows = 0
    for f in files:
        result = read_result(f)
        label = json.loads(f.read_text(encoding="utf-8"))["backend_label"]
        rid = run_id(result.spec, label)
        old_url = (store.get(rid) or {}).get("events_url") if store.url else None
        events_url = None  # a run that kept no log must not keep pointing at an old one
        if result.log_path is not None:
            events_url = old_url
            pathname = blob_pathname(rid, result.log_path)
            if not (old_url and old_url.split("?")[0].endswith("/" + pathname)):
                events_url = "(upload)" if args.dry_run else upload(result.log_path, pathname)
                uploaded += 1
        row = {"run_id": rid, "scenario": result.spec.scenario, "condition": result.spec.condition.value,
               "backend": label, "seed": result.spec.seed, "repeat": result.spec.repeat, "source": "recorded",
               "metrics": result.metrics.model_dump(mode="json"), "events_url": events_url}
        if not args.dry_run:
            store.save(row, overwrite=True)
            if old_url and old_url != events_url:  # only after the row points at the new blob
                delete(old_url)
        rows += 1
        print(f"{rid}  events={'yes' if events_url else 'no'}", flush=True)
    print(f"{rows} runs, {uploaded} event logs uploaded{' (dry run)' if args.dry_run else ''}")


if __name__ == "__main__":
    main()
