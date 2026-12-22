# AgentGuard — Agent Context (Persistent Tracking File)

> Read this file at the **start of every session**, before touching code. Update it at the end of every completed feature, per `implementation.md` Section 3. This file is the single source of truth for "where are we right now" — do not trust memory of a prior session over what's written here.

---

## 1. Project Current State

**Version:** 0.1.0 (pre-implementation)
**Active phase:** Phase 2 — Tracing Infrastructure (Phase 1 complete)
**Last updated:** 2026-12-22
**Last updated by:** Phase 2 Issue #10 complete (GitHub #11) on `phase-2-tracing`

### Milestone Checklist

- [x] Phase 0 — Project setup (repo scaffold, Docker Compose, FastAPI skeleton, Ollama smoke test)
- [x] Phase 1 — Reference agent (ReAct loop, 3 tools, provider interface)
- [ ] Phase 2 — Tracing infrastructure (runs/spans persisted, `GET /runs/{id}`)
- [ ] Phase 3 — Deterministic evaluators (Task Success, Retrieval Relevance, Tool Correctness)
- [ ] Phase 4 — Benchmark + real retrieval (corpus seeded, 40–50 items labeled, pgvector search live)
- [ ] Phase 5 — Groundedness judge + human calibration (agreement rate computed and recorded)
- [ ] Phase 6 — Failure injection (tool failure, retrieval failure, baseline-vs-failure comparison)
- [ ] Phase 7 — Repeated execution / Reliability Analyzer (k=2 consistency scoring)
- [ ] Phase 8 — Minimal dashboard (Runs, Trace Detail, Metrics, Failure Experiment views)
- [ ] Phase 9 — Integration, hardening, final freeze (`p0-frozen` tag)

### Gate Status

| Gate | Target | Status |
|---|---|---|
| Gate 1 — Agent runs locally | End of Phase 1 | Passed (2026-12-22) |
| Gate 2 — Tracing works | End of Phase 2 | Not started |
| Gate 3 — Deterministic evaluation works | End of Phase 3 | Not started |
| Gate 4 — Groundedness judge works (calibrated) | End of Phase 5 | Not started |
| Gate 5 — Failure injection works | End of Phase 6 | Not started |
| Gate 6 — Dashboard works | End of Phase 8 | Not started |
| Gate 7 — P0 complete | End of Phase 9 | Not started |

---

## 2. Active Architecture Decisions (ADRs)

These are locked. Do not silently deviate from them mid-implementation — if one turns out to be wrong, log it under Known Blockers (Section 3) and raise it explicitly; don't route around it in code.

| ID | Decision | Rationale (short) |
|---|---|---|
| ADR-001 | Ollama is the default/primary LLM provider. Gemini is optional, config-driven, never load-bearing for P0. | No quota ceiling; guarantees the benchmark run completes regardless of external service availability or model-name churn. |
| ADR-002 | The agent loop is hand-written (custom ReAct loop), not built on LangGraph or any agent framework. | Every line of agent decision logic must be something the team wrote and can explain/defend. |
| ADR-003 | PostgreSQL + pgvector is the only data store. No separate vector database. | One service to run/secure/demo at this corpus scale (80–150 docs); unjustified complexity otherwise. |
| ADR-004 | No `users` table, no `agents` table in the schema. | Single-user local tool (no auth in scope); one fully-owned reference agent (not a pluggable multi-agent platform). |
| ADR-005 | Repeated-execution baseline is k=2. k=3 is a P1 upgrade only, not default. | Conservative baseline given local-model runtime cost; k=2 produces a meaningful consistency signal without multiplying benchmark run time. |
| ADR-006 | All failure injection happens through exactly one wrapper point: `FailureInjector` around `ToolExecutor`/`LLMProvider`. No scattered failure-simulation conditionals elsewhere. | Keeps failure injection auditable, testable, and reversible via a single config flag. |
| ADR-007 | A composite reliability score, if built at all, is optional, explicitly weighted, and documented as a project-defined summary — it never replaces the per-metric Reliability Profile. | Prevents the single-score-as-truth failure mode; methodologically transparent and defensible. |
| ADR-008 | Benchmark floor is 40–50 hand-labeled items, single authored domain (not scraped). Growth beyond this is P1. | Labeling time is the most commonly underestimated part of this kind of project. |
| ADR-009 | Trace spans use `gen_ai.*`-style attribute naming (OTel-GenAI-inspired) stored in our own Postgres schema. No real OpenTelemetry Collector/Grafana stack deployed. | Naming-convention portability without operational overhead. |
| ADR-010 | No message broker or task queue. Batch benchmark runs execute as in-process `asyncio` background tasks, polled by the frontend. | Unjustified infrastructure for a single-user tool at this run volume. |
| ADR-011 | Schema Option A choices over `docs/blueprint.md` §4.1: `evaluations.score` is `FLOAT NULL`; `runs.condition` is derived via `COALESCE(failure_config->>'mode', 'normal')` (no `condition` column). | Keeps unscored `ambiguous`/`conflicting` `task_success` rows explicitly auditable as `score=None` with rationale (Issue #14) while preserving a single source of truth for run condition without column drift (Issues #12/#25). |

**To add a new ADR:** append a new row with the next ID, one-line decision, one-line rationale. Never delete or renumber existing ADRs, even if later superseded — mark superseded ADRs' rationale with `[SUPERSEDED BY ADR-0XX]` instead of removing.

---

## 3. Known Blockers / Technical Debt

Running log. Add an entry the moment something is discovered — don't wait until end of session.

**Format:**
```
### [OPEN|RESOLVED] <short title>
- Discovered: <date>, during <phase>
- Impact: <what it blocks or degrades>
- Notes: <detail>
- Resolution (if RESOLVED): <what fixed it, commit hash>
```

### [OPEN] RTX 2050 CUDA / Flash Attention workaround
- Discovered: 2026-12-21, during Phase 0
- Impact: Ollama CUDA initialization fails with Flash Attention enabled on the 4 GB RTX 2050.
- Notes: `OLLAMA_FLASH_ATTENTION=0` is set globally on Windows host so `phi4-mini` runs reliably. Ollama stays on host (not containerized).

### [OPEN] Build-time embedding pre-download deferred in backend/Dockerfile
- Discovered: 2026-12-21, during Phase 0
- Impact: `all-MiniLM-L6-v2` is not baked into the image yet; Phase 4 will download it once into the persistent `agentguard_hf_cache` volume.
- Notes: Initial build hit a `ReadTimeoutError` from `files.pythonhosted.org` (fixed with BuildKit cache mount + `--default-timeout=300 --retries 10`). Step 7 then stalled past 15 minutes (likely `hf-xet-1.8.2`). HF HTTP probe returned 200; test `HF_HUB_DISABLE_XET=1` when downloading in Phase 4.

### [OPEN] Local host port conflict with another Docker stack
- Discovered: 2026-12-21, during Phase 0
- Impact: `postgres-db` (port 5432) and `app` (port 8000) auto-start with Docker Desktop and block AgentGuard ports (plus `presidio-analyzer` / `presidio-anonymizer` use memory).
- Notes: Stopped non-destructively via `docker stop postgres-db app presidio-analyzer presidio-anonymizer`. Restart when needed or remap AgentGuard host ports if running both stacks together.

### [OPEN] Unpinned transitive Python dependencies in backend/requirements.txt
- Discovered: 2026-12-21, during Phase 0
- Impact: Unbounded transitive installs pulled newer releases (e.g., `numpy-2.4.6`, `transformers-4.57.6`, `hf-xet-1.8.2`) alongside `sentence-transformers==3.3.1`.
- Notes: Confirm compatibility during Phase 4 embedding setup; also clean up duplicate `httpx==0.28.1` line if tidying requirements later.

---

## 4. Environment & Dependency State

Pin exact versions here as soon as they're installed in Phase 0 — an agent picking up a later session must reproduce the exact environment.

| Component | Target version (pin exactly in Phase 0) |
|---|---|
| Python | 3.11.x (container) / 3.13.9 (Windows host) |
| FastAPI | 0.115.6 |
| SQLAlchemy | 2.0.36 (async) |
| asyncpg | 0.30.0 |
| Alembic | 1.14.0 |
| PostgreSQL | 15.x (Docker pgvector/pgvector:pg15) / psql 18.7 (host) |
| pgvector extension | 1.0.0 (enabled via `0001_initial_schema`) / 0.3.6 (Python pkg) |
| sentence-transformers | 3.3.1 |
| torch | 2.5.1+cpu |
| httpx | 0.28.1 |
| Ollama | phi4-mini (`phi4-mini:latest`, ID `78fad5d182a7`, 3.8B, `Q4_K_M`, 2.5 GB) |
| google-generativeai | **do not pin in advance** — check live Gemini docs at time of P1 start |
| Node.js | 20.x LTS (target) / v24.14.0 (Windows host) |
| Docker | 29.2.1 (host) |
| React | 18.x |
| Vite | pin exact once installed |
| Tailwind CSS | pin exact once installed |
| Recharts | pin exact once installed |
| pytest | 8.3.4 |
| pytest-asyncio | 0.24.0 |

**Rule:** once a version is pinned, do not silently upgrade mid-project. If an upgrade is genuinely needed, log it as a new ADR (Section 2) and update this table in the same commit.

---

## 5. Session Handoff Note

*(Fill this in at the end of every session so the next session — human or agent — can resume without re-reading the whole history.)*

**Last session ended at:** Phase 2 Issue #10 complete (backlog #10 / GitHub #11) on `phase-2-tracing` (`a439456`, branched from `main` at `c8b60a0`). All 5 ORM models + async Alembic migration `0001_initial_schema` applied (`63/63` tests passing, `ruff check .` clean, `compare_metadata` `DIFFS: []`).
**Next task to pick up:** Phase 2 Issue #11 (`TraceCollector` + optional injection into `backend/agent/runtime.py`, GitHub #12), then Issue #12 (Runs API endpoints + router registration in `backend/api/main.py`, GitHub #13).
**Anything mid-flight / uncommitted:** `phase-2-tracing` in progress (6 linear commits planned; no merge commits). Phase 2 & Gate 2 remain unchecked/open until manual verification passes. Locked schema decisions recorded in ADR-011 (`evaluations.score` nullable; `runs.condition` derived via `COALESCE(failure_config->>'mode', 'normal')`). `agentguard_db` was restarted after stopping conflicting `postgres-db` so it rejoined `agentguard_default` on `5432`. Note: `settings.database_url` may be `str | sqlalchemy.engine.URL` (pass directly to SQLAlchemy in Alembic/`seed_db.py`). `ollama_timeout_seconds` defaults to `30.0` (adjustable via `OLLAMA_TIMEOUT_SECONDS` in `.env` / Compose). `OllamaProvider` supports `json_mode=True` (`format: "json"`), used by `scripts/run_agent.py`, Phase 2 `POST /runs`, and reusable by Phase 5's `GroundednessEvaluator`. Benchmark domain locked to College Policy Handbook (solo build; friend assisting on Q001-Q015 calibration and Q016-Q050 labeling once Phase 4 docs exist). Verify `docs/blueprint.md` Section 4.1 DDL vs benchmark JSON schema and ADR-003 corpus size before Phase 4. Note: `docs/blueprint.md` Section 2.3 is Trace Entity Relationships; canonical `AgentContext` fields are in `ISSUES_BACKLOG.md` Issue #6.
