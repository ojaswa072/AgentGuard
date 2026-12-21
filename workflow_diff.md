# Workflow Diff Log

> Append-only. One entry per completed feature. Never edit existing entries. See `implementation.md` Section 3 for the full protocol.

---

## [2026-10-26 21:00] phase-0-scaffold: initial repository and foundational files

**What changed:**
- Initialized Git repository at `D:\AgentGuard\`
- Created full directory scaffold: `backend/{agent,providers,tracing,evaluation,failure,api,db,tests}`, `frontend/`, `dataset/`, `scripts/`, `docs/`
- Created `.gitignore`, `.env.example`, `docker-compose.yml`
- Created `backend/Dockerfile`, `backend/requirements.txt`, `frontend/Dockerfile`
- Created `README.md`, `docs/blueprint.md`, `implementation.md`, `agentcontext.md`
- Created `IMPLEMENTATION_PLAN.md`, `ISSUES_BACKLOG.md` (see Phase 3 & 4 output)

**Why:**
- Phase 0 foundational scaffold — required before any implementation begins per `implementation.md` Phase 0 spec.
- All structural decisions documented in ADRs in `agentcontext.md`.

**Tests:**
- Added: none yet — no application code exists yet
- Status: n/a

**Self-review notes:**
- Gemini dependency is NOT imported unconditionally — commented out in `requirements.txt` per ADR-001
- torch pinned to CPU build to stay within 4 GB VRAM budget (embedding runs on CPU only)
- `.env` is gitignored; `.env.example` committed with all required keys

**Commit:** `a926673` — `feat(scaffold): initialize AgentGuard evaluation repository and project baseline`

## [2026-12-21 16.40] phase-0: Project Setup

**What changed:**
- Updated `docker-compose.yml` so `backend` sets `OLLAMA_BASE_URL: http://host.docker.internal:11434` directly instead of inheriting host `localhost` from `.env`.
- Updated `backend/Dockerfile`: added BuildKit cache mount + `--default-timeout=300 --retries 10` for `pip install`; deferred build-time `all-MiniLM-L6-v2` pre-download to Phase 4 (persistent `hf_cache` volume already mounted).
- Created `backend/db/config.py` (Pydantic `Settings` loading root `.env` with `extra="ignore"`), `backend/db/session.py` (lazy async SQLAlchemy engine/session factory + `check_db_connection`), and `backend/api/main.py` (FastAPI app with lifespan cleanup and `GET /health`).
- Updated `agentcontext.md`: checked off Phase 0, replaced example blocker with 4 real entries (`OLLAMA_FLASH_ATTENTION=0`, deferred HF pre-download, port 5432/8000 stack conflict, unpinned transitive deps), updated Environment & Dependency versions table, and updated Section 5 Session Handoff Note (including College Policy Handbook domain choice).

**Why:**
- Establishes the runnable local foundation (Postgres + pgvector, FastAPI skeleton, container-to-host Ollama connectivity) required by `implementation.md` Phase 0 before writing the Phase 1 Reference Agent.

**Tests:**
- Added: none (Phase 0 uses manual smoke checks per `implementation.md`).
- Status: manual verification passing -- `agentguard_db` healthy on `5432`, `GET /health` returned `200 OK` (`database: connected`, `ollama_model: phi4-mini`), container-to-host Ollama `/api/tags` returned `200` (`phi4-mini:latest`), Hugging Face HEAD probe returned `200`, Ollama plain + JSON smoke tests passed earlier, `pgvector` extension `1.0.0` confirmed available in Postgres.

**Self-review notes:**
- `.env.example` present; `.env` and `.env.*` gitignored; no hardcoded paths or secrets. `docker-compose.yml` lines 7 and 25 contain standard local fallback `${POSTGRES_PASSWORD:-agentguard}`.
- `agentcontext.md` Section 4 updated to distinguish Postgres `vector` extension (`1.0.0`) from Python `pgvector` client package (`0.3.6`), and container Python (`3.11.x`) from host Python (`3.13.9`).

**Commit:** `b004bf4` -- `phase-0: complete project setup (compose, fastapi health, db config)`
