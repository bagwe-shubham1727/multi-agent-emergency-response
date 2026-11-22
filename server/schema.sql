-- One row per run: the recorded evaluation runs (seeded by scripts/seed_store.py)
-- and live offline runs started from the site (cached, since offline runs are deterministic).
create table if not exists runs (
    run_id     text primary key,
    scenario   text not null,
    condition  text not null,
    backend    text not null,
    seed       integer not null,
    repeat     integer not null default 0,
    source     text not null check (source in ('recorded', 'live')),
    metrics    jsonb not null,
    events_url text,
    created_at timestamptz not null default now()
);
create index if not exists runs_filter on runs (scenario, condition, backend);
