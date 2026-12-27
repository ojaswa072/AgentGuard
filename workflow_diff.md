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

## [2026-12-21 17:41] phase-0: close backlog Issues #1–#4 gaps

**What changed:**
- Issue #1 (`docker-compose.yml`): replaced `:-agentguard` fallbacks on `POSTGRES_USER`, `POSTGRES_PASSWORD`, `POSTGRES_DB`, healthcheck, and `DATABASE_URL` with `:?... is required in .env`; kept `OLLAMA_BASE_URL: http://host.docker.internal:11434`.
- Issue #2 (`backend/db/config.py`, `backend/tests/unit/test_config.py`): removed defaults from `database_url`, `ollama_base_url`, and `ollama_model` so missing env/`.env` raises Pydantic `ValidationError` listing missing fields.
- Issue #3 (`backend/api/main.py`, `backend/Dockerfile`, `backend/tests/unit/test_health.py`): refactored to `create_app()` factory (updated Dockerfile CMD to `uvicorn api.main:create_app --factory`), added `CORSMiddleware` allowing `http://localhost:5173`, preserved DB health check (`status: "ok"` + `database`/`ollama_model`, `503` on DB failure), and added `test_health.py` covering `/health`, DB failure, CORS, `/docs`, and `<3s` startup.
- Issue #4 (`scripts/smoke_ollama.py`): added stdlib + `httpx` CLI script with `--model`/`--base-url` (defaults from `.env`), calling `/api/chat` directly, validating the `{"action": "tool|answer", "tool": "...", "args": {}, "answer": "..."}` JSON schema with `json.loads()` in `try/except`, printing `[PASS]`/`[FAIL]`, and exiting `1` on failure.
- Updated `agentcontext.md`: pinned `phi4-mini:latest` metadata (`78fad5d182a7`, `3.8B`, `Q4_K_M`, `2.5 GB`) in Section 4 and updated Section 5 Session Handoff Note.
- Updated `ISSUES_BACKLOG.md`: checked off all acceptance criteria for Issues #1–#4.

**Why:**
- Ensures every Phase 0 acceptance criterion in `ISSUES_BACKLOG.md` is verified with executable evidence before pushing `main` and starting Phase 1.

**Tests:**
- Added: `backend/tests/unit/test_config.py` (2 tests), `backend/tests/unit/test_health.py` (5 tests).
- Status: all passing — `pytest tests/unit/ -v` (`7 passed in 1.65s`); `ruff check api db tests` (`All checks passed!`); `docker compose --env-file NUL config` fails loudly with exit `1`; `docker compose down -v` and `docker compose up -d --build postgres backend` succeeded; `pg_isready -U agentguard` accepting connections; `GET /health` returned `200` with `CORS=http://localhost:5173`; `GET /docs` returned `200`; `python scripts/smoke_ollama.py` printed `[PASS] plain prompt` and `[PASS] JSON prompt` (exit `0`); invalid model returned `[FAIL]` (exit `1`).

**Self-review notes:**
- Each issue was committed on its own `issue-N-short-name` branch and merged into `main` with `--no-ff`.
- No `os.getenv()` / `os.environ` calls found anywhere in `backend/`.
- `/health` retains `database` and `ollama_model` alongside `status: "ok"` (preserving Phase 0's live DB connectivity check and `503` degraded behavior).
- `agentcontext.md` updated as noted above.

**Commit:** `5d684dd` (Issue #1), `4c8a93a` (Issue #2), `84c47f8` (Issue #3), `5d2c7df` (Issue #4)

## [2026-12-21 18:06] phase-0: commit hash mapping correction for linear PR branch

**What changed:**
- Append-only hash correction for the two entries above after replaying commits linearly onto `origin/main` (`45aec04`) to satisfy the `main` branch linear-history ruleset:
  - Phase 0 setup commit: `b004bf4` → `14de4aa`
  - Phase 0 workflow_diff commit: `7f1264e` → `8f2d9a2`
  - Issue #1 (`docker-compose.yml`): `5d684dd` → `1e2aa68`
  - Issue #2 (`backend/db/config.py`, `test_config.py`): `4c8a93a` → `b439e5c`
  - Issue #3 (`backend/api/main.py`, `backend/Dockerfile`, `test_health.py`): `84c47f8` → `e456279`
  - Issue #4 (`scripts/smoke_ollama.py`): `5d2c7df` → `e8354b8`

**Why:**
- Preserves accurate, traceable commit references in the append-only log without modifying earlier entries.

**Tests:**
- Added: none (documentation correction only).
- Status: n/a.

**Self-review notes:**
- Earlier entries remain untouched per `implementation.md` Section 3.

**Commit:** pending (included in CodeRabbit review-fixes commit on `phase-0-issues-1-4`)

## [2026-12-21 19:16] phase-0: address CodeRabbit PR review findings

**What changed:**
- `README.md`: updated local startup command to `uvicorn api.main:create_app --factory --reload`.
- `backend/db/session.py` & `backend/tests/unit/test_health.py`: normalized `asyncpg.PostgresError` in `check_db_connection()` to SQLAlchemy `OperationalError` so driver errors follow the `503` JSON path; added `test_health_asyncpg_auth_error_returns_503`.
- `docker-compose.yml` & `.env.example`: replaced hardcoded container Ollama URL with `${OLLAMA_CONTAINER_BASE_URL:-http://host.docker.internal:11434}`, documented separately from host-side `OLLAMA_BASE_URL`.
- `scripts/smoke_ollama.py`: enforced `str` checks on `tool` and `answer` and added `_validate_calculator_dispatch()` verifying `action == "tool"`, `tool == "calculator"`, and non-empty string `args.expression`.
- `ISSUES_BACKLOG.md`: clarified Issue #14 (`evaluations.score` nullability/omission), Issue #15 (3-way empty retrieval/label handling), Issue #22 (unified `calibration_labels.csv` schema + adjudication rule), Issue #23 (ripgrep `-g "*.py"` + injection symbols), Issue #25 (`pass^k` requires all `k` trials to succeed; `condition` schema options), and Issue #33 (moved `git tag p0-frozen` to Issue #34 only).

**Why:**
- Fixes valid correctness, contract, and documentation issues flagged by CodeRabbit on the `phase-0-issues-1-4` PR.

**Tests:**
- Added: `test_health_asyncpg_auth_error_returns_503` (in `backend/tests/unit/test_health.py`).
- Status: all passing — `pytest tests/unit/ -v` (`8 passed in 1.67s`), `ruff check api db tests` (`All checks passed!`), `docker compose config` default + override verified, live `GET /health` `200`, `scripts/smoke_ollama.py` negative checks (5/5) + live run (`[PASS]`, exit `0`).

**Self-review notes:**
- Skipped unauthenticated `/health` DB-engine isolation finding (single-user localhost tool with no auth per ADR-004).
- Earlier append-only log entry left untouched; its commit hash correction is recorded in `7cc33ca`.

**Commit:** `7cc33ca` — `phase-0: address CodeRabbit PR review findings`

## [2026-12-21 19:16] phase-0: build DB URL via SQLAlchemy URL.create

**What changed:**
- `docker-compose.yml`: removed raw `DATABASE_URL` interpolation from `backend`; passed `POSTGRES_USER`, `POSTGRES_PASSWORD`, `POSTGRES_DB`, `POSTGRES_HOST=postgres`, and `POSTGRES_PORT=5432` separately.
- `backend/db/config.py`: changed `database_url` to `str | URL` (with `arbitrary_types_allowed=True`) and added `@model_validator(mode="before")` (`_build_database_url`) constructing `URL.create(drivername="postgresql+asyncpg", ...)` when `DATABASE_URL` is absent and all four required `POSTGRES_*` vars are set.
- `backend/db/session.py`: passed `settings.database_url` directly to `create_async_engine(...)`.
- `backend/tests/unit/test_config.py`: cleared `POSTGRES_*` vars in `test_settings_raises_without_required_env` and added `test_settings_encodes_special_chars_in_password` (`p@ss:w/ord#%?`).

**Why:**
- Prevents passwords containing URL delimiters (such as `@`, `:`, `/`, `#`, `%`, `?`) from being mis-parsed by SQLAlchemy when PostgreSQL receives the literal password.

**Tests:**
- Added: `test_settings_encodes_special_chars_in_password` (in `backend/tests/unit/test_config.py`).
- Status: all passing — `pytest tests/unit/ -v` (`9 passed in 1.64s`), `ruff check api db tests` (`All checks passed!`), `docker compose config --quiet` (exit `0`), recreated `agentguard_backend` env verified (no `DATABASE_URL`, separate `POSTGRES_*` vars), live `GET /health` returned `200` (`database: connected`).

**Self-review notes:**
- `agentcontext.md` Section 5 updated to note `settings.database_url` may be `str | sqlalchemy.engine.URL` for downstream consumers (Alembic, `seed_db.py`).

**Commit:** `276df36` — `phase-0: build DB URL via SQLAlchemy URL.create from separate env vars`

## [2026-12-22 12:17] phase-1: LLMProvider ABC, OllamaProvider, and GeminiProvider stub (backlog #5 / GitHub #6)

**What changed:**
- Added `backend/providers/base.py` (`ProviderError(RuntimeError)`, `LLMProvider(ABC)` with `@abstractmethod complete(messages: list[dict[str, str]]) -> str`).
- Added `backend/providers/ollama.py` (`OllamaProvider` using sync `httpx.Client` POST to `/api/chat`, wrapping `httpx.HTTPError`, malformed JSON/keys, and non-`str` content into `ProviderError`, plus `close()`).
- Added `backend/providers/gemini.py` (`GeminiProvider` P1 stub raising `NotImplementedError("GeminiProvider is a P1 feature")`).
- Added `backend/providers/__init__.py` exports and `backend/tests/unit/test_providers.py` (5 mocked-HTTP unit tests via `httpx.MockTransport`).
- Minimal Phase 0 file updates for configurable timeout: `backend/db/config.py` (`ollama_timeout_seconds: float = 30.0`), `docker-compose.yml` (`OLLAMA_TIMEOUT_SECONDS: ${OLLAMA_TIMEOUT_SECONDS:-30}`), `.env.example` (`OLLAMA_TIMEOUT_SECONDS=30`).
- Updated `ISSUES_BACKLOG.md` (checked off Issue #5) and `agentcontext.md` (Section 1 date/byline + Section 5 handoff note).

**Why:**
- Satisfies ADR-001 and backlog Issue #5 (GitHub Issue #6): isolates all LLM provider calls behind `LLMProvider` so the Phase 1 ReAct loop never imports a specific SDK or HTTP client directly.

**Tests:**
- Added: `backend/tests/unit/test_providers.py` (5 tests).
- Status: all passing — `pytest /tmp/pr_review/backend/tests/unit/ -v` (`14 passed in 1.36s`), `ruff check` (`All checks passed!`), `docker compose config --quiet` (exit `0`).

**Self-review notes:**
- Contributor PR from `pandeyprincekumar307-sketch:p1/issue-6-llm-provider`, squash-merged to `main` as `e4c5ea3`.
- Optional follow-up nits noted in PR review (non-blocking): `Field(default=30.0, gt=0)` on `ollama_timeout_seconds`, `_env_file=None` in the `test_providers.py` fixture, and test cases for non-string `message.content`, invalid JSON, and `ConnectError`.
- Phase 0 PR #25 was previously squash-merged to `main` as `017e571` (matching local `phase-0-issues-1-4` byte-for-byte).

**Commit:** `e4c5ea3` — `phase-1: add LLMProvider ABC, OllamaProvider, and GeminiProvider stub — closes #6`

## [2026-12-22 12:26] phase-1: AgentContext per-run state dataclass (backlog #6 / GitHub #7)

**What changed:**
- Added `backend/agent/context.py` (`AgentState` Literal and `@dataclass AgentContext` with exact 10 fields and `field(default_factory=list)` for mutable lists).
- Added `backend/tests/unit/test_context.py` (7 unit tests covering field contract, defaults, type hints, mutable-default isolation, valid states, and `failure_config`).
- Updated `ISSUES_BACKLOG.md` (checked off Issue #6) and `agentcontext.md` (Section 1 + Section 5 handoff note).

**Why:**
- Satisfies ADR-002 and backlog Issue #6 (GitHub Issue #7): provides an isolated mutable container per agent run holding doc IDs/scores rather than full document text.

**Tests:**
- Added: `backend/tests/unit/test_context.py` (7 tests).
- Status: all passing — `pytest /tmp/pr7_review/backend/tests/unit/ -v` (`16 passed in 1.39s` on `9b5a8c9` prior to merge), `ruff check` (`All checks passed!`), `git diff --check` clean.

**Self-review notes:**
- Contributor PR from `pandeyprincekumar307-sketch:p1/issue-7-agent-context`, squash-merged to `main` as `c8bf43c`.
- Zero overlap with earlier-phase files or `e4c5ea3`.

**Commit:** `c8bf43c` — `phase-1: add AgentContext per-run state dataclass — closes #7`

## [2026-12-22 12:30] phase-1: three agent tools — Calculator, Lookup, Search stub (backlog #7 / GitHub #8)

**What changed:**
- Added `backend/agent/tools/base.py` (`ToolError` and `Tool` protocol: `name`, `description`, `run(**kwargs) -> Any`).
- Added `backend/agent/tools/calculator.py` (`CalculatorTool` using `ast.parse(mode="eval")` + `ast.NodeVisitor`, supporting `+`, `-`, `*`, `/`, `**`, unary `-`; rejects booleans, non-numeric constants, unsafe AST nodes, `abs(exponent) > 1000`, complex roots, and maps division-by-zero including `0 ** -1` to `ToolError("division_by_zero")`).
- Added `backend/agent/tools/lookup.py` (`LookupTool` copying mapping entries at init; returns `None` for missing keys).
- Added `backend/agent/tools/search.py` (`SearchTool` stub returning `[]`, marked for Phase 4 Issue #17 pgvector replacement).
- Updated `backend/agent/tools/__init__.py` exports and added `backend/tests/unit/test_tools.py` (20 test cases).

**Why:**
- Satisfies backlog Issue #7 (GitHub Issue #8) with minimal, safe tool implementations (no `eval()`/`exec()`).

**Tests:**
- Added: `backend/tests/unit/test_tools.py` (20 tests).
- Status: all passing — `pytest tests/unit/ -v` (`45 passed in 5.34s`), `ruff check .` (`All checks passed!`).

**Self-review notes:**
- Caught and handled `0 ** -1` (`ZeroDivisionError`) and `(-2) ** 0.5` (`complex` result) in `_SafeEval.visit_BinOp`.
- No earlier-phase files touched.

**Commit:** `3b71113` — `phase-1: add Tool protocol, CalculatorTool, LookupTool, and SearchTool stub — closes #8`

## [2026-12-22 12:30] phase-1: ToolExecutor and ToolResult (backlog #8 / GitHub #9)

**What changed:**
- Added `backend/agent/executor.py` (`ToolResult` TypedDict and `ToolExecutor` accepting a `dict[str, Tool]` copied at construction; returns `{"success": False, "output": None, "error": "unknown_tool"}` on missing tools, wraps exceptions into `ToolResult`, and marks the Phase 6 ADR-006 `FailureInjector` boundary).
- Added `backend/tests/unit/test_executor.py` (4 unit tests covering valid dispatch, unknown tool, tool/kwarg/div-zero error wrapping, and registry copy isolation).
- Updated `ISSUES_BACKLOG.md` (checked off Issues #7 and #8) and `agentcontext.md` (Section 1 + Section 5 handoff note).

**Why:**
- Satisfies ADR-006 and backlog Issue #8 (GitHub Issue #9): single tool-dispatch boundary that keeps tool failures from crashing the agent loop.

**Tests:**
- Added: `backend/tests/unit/test_executor.py` (4 tests).
- Status: all passing — `pytest tests/unit/ -v` (`45 passed in 5.34s`), `ruff check .` (`All checks passed!`).

**Self-review notes:**
- No speculative failure-injection code added — Phase 6 wires `FailureInjector` directly at the single return boundary in `ToolExecutor.run()`.
- Note: if merging as a single PR with squash-merge, both `closes #8` and `closes #9` should be preserved in the PR body/commit message.

**Commit:** `40c856f` — `phase-1: add ToolExecutor and ToolResult — closes #9`

## [2026-12-22 13:10] phase-1: type Tool.run as gradual read-only callable (CodeRabbit review)

**What changed:**
- `backend/agent/tools/base.py`: changed `Tool.run` from `def run(self, **kwargs: Any) -> Any: ...` to `@property def run(self) -> Callable[..., Any]: ...` so concrete tools (`CalculatorTool`, `LookupTool`, `SearchTool`, `_FailingTool`) satisfy `Tool` under PEP 544 strict type checkers without changing runtime call signatures or adding adapters.

**Why:**
- Resolves CodeRabbit's mypy compatibility finding for `ToolExecutor` registries in `backend/tests/unit/test_executor.py`.

**Tests:**
- Added: none (existing 45 unit tests cover runtime behavior).
- Status: all passing — `pytest tests/unit/ -v` (`45 passed in 2.64s`), `ruff check .` (`All checks passed!`). Note: `mypy`/`pyright` are not installed in the container, so static compatibility is based on PEP 544 semantics rather than a local `mypy` run.

**Self-review notes:**
- `@property` is read-only/covariant (unlike a bare `run: Callable[..., Any]` attribute, which mypy treats as invariant/settable).

**Commit:** included in CodeRabbit follow-up commit on `phase-1-tools-and-executor`

## [2026-12-22 13:32] phase-1: AgentRuntime ReAct loop and run_agent CLI (backlog #9 / GitHub #10)

**What changed:**
- Added `backend/agent/runtime.py` (`AgentRunResult`, bounded `AgentRuntime` `for`-loop ReAct runtime with `max_steps >= 1`, strict JSON decision parser via `json.loads()` with up to 2 retries per step, non-crashing tool-error feedback and `ProviderError` handling, ID/score-only `context.retrieved_doc_ids` recording with numeric-score guard, and bounded message-history window under 1024 tokens).
- Added `scripts/run_agent.py` (`--question`, `--provider ollama|gemini`, `--max-steps`; prints step trace, terminal `status`, `steps_used`, `final_answer`; closes `OllamaProvider` in `finally`; catches `NotImplementedError` for `--provider gemini`).
- Added `backend/tests/unit/test_runtime.py` (9 unit tests covering tool→answer, `max_steps_exceeded`, tool-error continuation, parse-error retry recovery, exhausted retries, `ProviderError`, ID/score-only tracking with bad score guard, `max_steps < 1`, and prompt history bounding).
- Updated `ISSUES_BACKLOG.md` (checked off Issue #9) and `agentcontext.md` (Gate 1 set to awaiting user manual verification; Section 1 + Section 5 updated; Phase 1 checkbox left unchecked pending user verification).

**Why:**
- Satisfies ADR-002 and backlog Issue #9 (GitHub Issue #10): delivers the hand-written bounded ReAct agent and CLI needed for Gate 1 manual verification.

**Tests:**
- Added: `backend/tests/unit/test_runtime.py` (9 tests).
- Status: all passing — `pytest tests/unit/ -v` (`54 passed in 3.13s`), `ruff check .` and `ruff check scripts/run_agent.py` (`All checks passed!`), `--provider gemini` exits cleanly with `status: error`.
- Live smoke test against host `phi4-mini` (after clarifying `"action"` must literally be `"tool"` or `"answer"`): Q1 calculator (`48.0`, 2 steps, 0 parse errors), Q2 lookup (`30 September`, 2 steps, 0 parse errors), Q3 search stub (`[]` → honest abstention, 2 steps, 0 parse errors).

**Self-review notes:**
- Initial live run revealed `phi4-mini` emitted `"action": "lookup"` and `"action": "search"`; updated `_SYSTEM_PROMPT` and `_RETRY_PROMPT` with explicit tool-call examples, eliminating all parse errors on re-run.
- Line-by-line review also added the numeric-score guard in `_record_retrieval_refs` and `NotImplementedError` handling in `scripts/run_agent.py`.
- No earlier-phase files touched. Phase 1 stays unchecked until user completes Gate 1 manual verification.

**Commit:** `f44503a` — `phase-1: add AgentRuntime ReAct loop and run_agent CLI — closes #10`

## [2026-12-22 13:45] phase-1: add optional json_mode to OllamaProvider (Gate 1 follow-up)

**What changed:**
- `backend/providers/ollama.py`: added optional keyword-only `json_mode: bool = False` to `OllamaProvider.__init__`; sends `"format": "json"` in `/api/chat` payload when enabled (default `False` keeps existing callers/tests unchanged).
- `scripts/run_agent.py`: enabled `json_mode=True` on `OllamaProvider`.
- `backend/tests/unit/test_providers.py`: added `test_ollama_provider_sends_format_json_when_json_mode_enabled`.

**Why:**
- User's live Gate 1 verification showed `phi4-mini` returned plain prose (`"I'm sorry, but I can't assist with that."`) on `"What is the Wi-Fi password?"`, exhausting all 3 parse retries. Enabling Ollama's native `format: "json"` ensures valid JSON output (including safe refusals) while preserving `AgentRuntime`'s retry/validation for semantic schema errors.

**Tests:**
- Added: `test_ollama_provider_sends_format_json_when_json_mode_enabled` (in `backend/tests/unit/test_providers.py`).
- Status: all passing — `pytest tests/unit/ -v` (`55 passed in 2.92s`), `ruff check .` and `ruff check scripts/run_agent.py` (`All checks passed!`).
- Live re-run of user's 3 Gate 1 questions (0 parse errors, 0 retries, 16s total): Q1 `(15 + 5) * 3` → `60.0` (2 steps, `completed`), Q2 `late_fee` → `50 USD` (2 steps, `completed`), Q3 `Wi-Fi password` → JSON refusal (1 step, `completed`).

**Self-review notes:**
- Minimal edit to earlier backlog #5 file (`backend/providers/ollama.py`) approved explicitly by user (Option 1).
- Phase 1 checkbox & Gate 1 remain open until user re-runs and confirms Manual Verification Steps.

**Commit:** included in `json_mode` follow-up commit on `phase-1-agent-runtime`

## [2026-12-22 13:48] phase-1: Gate 1 manual verification passed

**What changed:**
- Updated `agentcontext.md`: checked off Phase 1, marked Gate 1 `Passed (2026-12-22)`, advanced active phase to Phase 2 — Tracing Infrastructure, and updated Section 5 Session Handoff Note (also noting `OllamaProvider(json_mode=True)` for Phase 5).
- Records commit hash `a3a0af8` for the `json_mode` follow-up entry above (without editing prior entries).

**Why:**
- User executed all 3 Gate 1 manual verification questions via `scripts/run_agent.py` against live host `phi4-mini`:
  - `(15 + 5) * 3` → `calculator` → `60.0` (`completed`, 2 steps, 0 parse errors)
  - `late_fee` → `lookup` → `50 USD` (`completed`, 2 steps, 0 parse errors)
  - `Wi-Fi password` → JSON refusal (`completed`, 1 step, 0 parse errors)

**Tests:**
- Added: none (documentation closure only).
- Status: Gate 1 manual verification passed; unit suite remains `55 passed in 2.92s`, `ruff check` clean.

**Self-review notes:**
- Phase 1 complete and ready for PR push/merge (`phase-1-agent-runtime`, `closes #10`).

**Commit:** `a3a0af8` (`json_mode` code), plus this docs closure commit on `phase-1-agent-runtime`

## [2026-12-22 15:05] phase-1: address CodeRabbit PR review findings

**What changed:**
- `backend/agent/runtime.py`:
  - Extracted `_extract_retrieval_refs()` and `_redact_for_record()`; kept raw search text in a local `prompt_history` list used solely for provider calls while `context.tool_results`, `context.messages`, and `steps` retain only `{"id", "score"}` references (no full document text).
  - Replaced char-only trimming with conservative token-aware budgeting (`_MAX_PROMPT_TOKENS = 1024`, ~3 chars/token + 4 framing tokens/message) covering `_SYSTEM_PROMPT`, anchored `task_message` (`history[0]`), newest/recent turns, and optional `retry_hint`, truncating even an oversized single question when needed.
  - Caught `RecursionError` alongside `(json.JSONDecodeError, ValueError)` in `_decide()` so deeply nested JSON follows the `parse_error` retry and terminal `status="error"` path.
- `scripts/run_agent.py`: rendered step events and `final_answer` via `json.dumps(..., ensure_ascii=True)` so model-authored newlines or terminal control sequences cannot spoof CLI status lines or alter terminal state.
- `backend/tests/unit/test_runtime.py`: updated search-retention test to verify full body reaches the model prompt while staying absent from `context.messages`, `context.tool_results`, and `steps`; added `test_runtime_handles_deeply_nested_json_as_parse_error`, `test_runtime_keeps_prompt_within_token_budget_and_preserves_task`, and `test_runtime_truncates_oversized_single_question_to_token_budget`.

**Why:**
- Fixes all 5 valid CodeRabbit findings (search content retention, 1024-token full-request budgeting, task-message anchoring during trimming, `RecursionError` handling, and CLI output escaping).

**Tests:**
- Added: 3 new unit tests in `backend/tests/unit/test_runtime.py` (+ strengthened search-retention assertions).
- Status: all passing — `pytest tests/unit/ -v` (`57 passed in 2.89s`), `ruff check .` and `ruff check scripts/run_agent.py` (`All checks passed!`), live `scripts/run_agent.py` smoke run completed cleanly with JSON-escaped output (note: `phi4-mini` dropped parentheses in its expression argument `"15 + 5 * 3"` → `30.0`, which is model behavior rather than runtime/calculator behavior).

**Self-review notes:**
- Zero new Python dependencies added (stdlib conservative token estimator instead of `tiktoken`, respecting version pinning).
- No earlier-phase files touched.

**Commit:** included in CodeRabbit follow-up commit on `phase-1-agent-runtime`


## [2026-12-22 15:32] phase-2: SQLAlchemy ORM models + initial Alembic migration (backlog #10 / GitHub #11)

**What changed:**
- Added `backend/db/models.py`: SQLAlchemy 2.0 ORM models `Document`, `BenchmarkItem`, `Run`, `Span`, and `Evaluation` (no `users`/`agents` tables per ADR-004). Maps `Document.doc_metadata` to DB column `"metadata"` (`DeclarativeBase.metadata` is reserved), `Document.embedding` to `Vector(384)` with `ivfflat` (`vector_cosine_ops`), UUID PKs via `gen_random_uuid()`, DB-level `CheckConstraint`s for `benchmark_items.category`, `runs.status`, and `spans.span_type`, cascade deletes (`ondelete="CASCADE"` + `passive_deletes=True`), `evaluations.score` as `FLOAT NULL` (ADR-011), and no redundant `runs.condition` column (derived via `COALESCE(failure_config->>'mode', 'normal')`, ADR-011).
- Added `backend/db/migrations/{alembic.ini,env.py,script.py.mako,versions/0001_initial_schema.py}`: async Alembic setup passing `settings.database_url` directly to `create_async_engine()` (preserving `str | sqlalchemy.engine.URL` and rendering password unmasked only in offline `--sql` mode). `upgrade()` runs `CREATE EXTENSION IF NOT EXISTS vector` and creates all 5 tables + 4 indexes; `downgrade()` drops indexes/tables in reverse FK order while keeping the `vector` extension installed.
- Added `backend/tests/integration/test_models.py`: 6 integration tests using a per-test `NullPool` engine and rolled-back outer transaction with savepoints covering tables/indexes/`evaluations.score` nullability, full 5-model round-trip (including 384-dim vector + `COALESCE(failure_config->>'mode', 'normal')`), all 3 `CheckConstraint` rejections, and `ON DELETE CASCADE` across root+child spans and evaluations.
- Updated `ISSUES_BACKLOG.md` (checked off Issue #10), `agentcontext.md` (added ADR-011, updated Section 1 byline and Section 5 handoff note; Phase 2 and Gate 2 remain unchecked/open).

**Why:**
- Establishes the persistent PostgreSQL + pgvector schema required by `docs/blueprint.md` §4.1 and Phase 2 tracing (`TraceCollector`, Runs API), locking the two Option A schema decisions explicitly in ADR-011.

**Tests:**
- Added: `backend/tests/integration/test_models.py` (6 tests).
- Status: all passing — `alembic -c db/migrations/alembic.ini upgrade head` → `downgrade -1` → `upgrade head` → `current` (`0001_initial_schema (head)`), offline `--sql` generation verified (`OFFLINE_OK`), `compare_metadata` drift check returned `DIFFS: []`, `pytest -v` (`63 passed in 3.96s`), `ruff check .` (`All checks passed!`), live `GET /health` `200`, zero leaked rows across all 5 tables, and zero `os.getenv`/`os.environ` calls in `backend/`.

**Self-review notes:**
- During verification, `agentguard_backend` initially failed DNS lookup for `postgres` because `agentguard_db` had detached from `agentguard_default` (`Networks: {}`) while `postgres-db` held host port `5432`. Resolved with user approval via `docker stop postgres-db` + `docker compose up -d postgres` (`docker-compose.yml` untouched).
- `downgrade()` leaves the `vector` extension installed intentionally (idempotent `CREATE EXTENSION IF NOT EXISTS vector` on re-upgrade) to avoid dropping a database-level capability.
- Phase 4 note: `ivfflat` index builds cleanly on an empty table; run `ANALYZE documents;` after seeding 80–150 docs if recall tuning is needed.
- No earlier-phase files touched. `agentcontext.md` updated as noted above (ADR-011 + Section 1/5).

**Commit:** `a439456` — `phase-2: add ORM models and initial Alembic migration — closes #11`

## [2026-12-22 15:36] phase-2: TraceCollector + AgentRuntime tracing wiring (backlog #11 / GitHub #12)

**What changed:**
- Added `backend/tracing/collector.py` and exported `TraceCollector` in `backend/tracing/__init__.py`: `start_run()` commits a `Run` row with `status="running"` (client-assigned `uuid4` + UTC `started_at`) and buffers the root `agent_run` span; `add_span()` buffers child spans (`llm_call`, `retrieval`, `tool_call` only) with `parent_span_id` locked structurally to `agent_run` (one level of nesting); `set_root_attributes()` attaches validated metadata (e.g., `final_answer`); `close(status)` writes all buffered spans + updates `Run.status`, `Run.ended_at`, and `agent_run.ended_at` in one transaction with rollback on commit error and idempotent repeat calls.
- Enforced strict JSONB-safe attribute validation/copying (`_validate_json_value`): allows only `None`, `bool`, `int`, finite `float`, `str`, `list`, and `dict[str, ...]` — rejects SDK/ORM/arbitrary objects, `NaN`/`Inf`, and non-string keys with `TypeError`.
- Edited Phase 1 `backend/agent/runtime.py` (+91/-5 lines, user-approved): added optional `collector: TraceCollector | None = None` (`TYPE_CHECKING` import only — no runtime SQLAlchemy dependency), reusing existing `_message_tokens()` and `_estimate_tokens()` for `gen_ai.prompt.tokens` and `gen_ai.completion.tokens`. Emits `llm_call` spans (including `parse_error`, `ProviderError`, and re-raised unexpected exceptions), `retrieval` spans (`gen_ai.retrieval.query`, `gen_ai.retrieval.doc_ids`, `gen_ai.retrieval.scores` — zero raw search text), and `tool_call` spans (`gen_ai.tool.name`, `arguments`, `success`, `output`, `error`).
- Added `backend/tests/unit/test_collector.py` (12 test cases using mock `AsyncSession`).
- Updated `ISSUES_BACKLOG.md` (checked off Issue #11) and `agentcontext.md` (Section 1 byline + Section 5 handoff note; Phase 2 & Gate 2 remain unchecked/open).

**Why:**
- Satisfies ADR-002, ADR-009, and backlog Issue #11 (GitHub #12): captures structured single-level execution traces in memory without per-step DB round-trips, persisting `status="error"` safely via `try/finally` on crashes.

**Tests:**
- Added: `backend/tests/unit/test_collector.py` (12 tests covering start/buffer/single-flush, crash `try/finally` → `status="error"`, idempotency & lifecycle validation, non-JSON/non-finite rejection, mutable dict copy isolation, commit rollback, `gen_ai.*` attributes + `parse_error` + search redaction, and `ProviderError` span).
- Status: all passing — `pytest -v` (`75 passed in 4.23s`), `ruff check .` (`All checks passed!`).

**Self-review notes:**
- Line-by-line review of `runtime.py` consolidated the 4 duplicated `llm_call` span attribute dicts into a single `llm_attrs` dict (trimmed 31 lines) and skipped token counting when `self._collector is None`.
- Existing Phase 1 unit tests passed unchanged with `collector=None` default.
- Earlier-phase file touched (user-approved): `backend/agent/runtime.py`.

**Commit:** `df3d588` — `phase-2: add TraceCollector and wire optional tracing into AgentRuntime — closes #12`

## [2026-12-22 15:40] phase-2: Runs API endpoints + async background execution (backlog #12 / GitHub #13)

**What changed:**
- Added `backend/api/schemas.py`: Pydantic v2 models `CreateRunRequest`, `CreateRunResponse`, `SpanResponse`, `RunSummaryResponse`, `RunListResponse`, and `RunDetailResponse` (plus `RunCondition` / `RunStatus` literals).
- Added `backend/api/routers/runs.py`:
  - `POST /runs` (`201`): verifies `benchmark_item_id` exists (`404` before creating a run), creates `Run(status="running")` via `TraceCollector(db).start_run(...)`, schedules `_execute_run` in `fastapi.BackgroundTasks` (ADR-010), and returns `{"run_id": "...", "status": "running"}` immediately.
  - `_execute_run`: opens a fresh `AsyncSession` via `get_session_factory()` (never reuses request-scoped `Depends(get_db)`), binds the run via `TraceCollector.attach_run(run)`, builds `OllamaProvider(run_settings, json_mode=True)` (respecting optional `model_name` override), runs sync `AgentRuntime.run()` via `await asyncio.to_thread(...)` so the event loop stays responsive, closes the provider and calls `collector.close(final_status)` in `finally` (defaulting to `"error"` on unhandled exceptions).
  - `GET /runs`: paginated (`page_size` default `20`, max `100`), optional `condition` filter using `COALESCE(failure_config->>'mode', 'normal')` (ADR-011) and optional `status` filter, deterministic ordering (`started_at DESC, id DESC`).
  - `GET /runs/{run_id}`: returns run detail with spans ordered by `started_at ASC, id ASC`; `404 {"detail": "run not found"}` on missing UUID (`422` on malformed UUID).
- Updated `backend/tracing/collector.py` (+9/-3 lines): extracted `attach_run(run)` from `start_run()` so background tasks bind an already-committed `Run` to a fresh collector/session without duplicating root-span setup.
- Edited Phase 0 `backend/api/main.py` (+3 lines, user-approved): registered `runs_router` at prefix `/runs`.
- Added `backend/tests/integration/test_runs_api.py`: 6 integration tests with mocked LLM provider and per-test engine disposal + row cleanup.
- Updated `ISSUES_BACKLOG.md` (checked off Issue #12) and `agentcontext.md` (Section 1/5 updated; **Phase 2 & Gate 2 intentionally left unchecked/open** awaiting manual verification).

**Why:**
- Satisfies ADR-010, ADR-011, `docs/blueprint.md` §4.2, and backlog Issue #12 (GitHub #13): exposes non-blocking run creation and trace inspection over the Phase 2 tracing stack.

**Tests:**
- Added: `backend/tests/integration/test_runs_api.py` (6 tests covering missing benchmark item `404`, background execution + `asyncio.to_thread` + ordered spans + child `parent_span_id`, background crash → `status="error"` + provider `close()`, pagination + `COALESCE` condition/status filters + `page_size=101` `422`, missing UUID `404` + invalid UUID `422`, and `OllamaProvider(json_mode=True)`).
- Status: all passing — `pytest -v` (`81 passed in 5.13s`), `ruff check .` (`All checks passed!`), live OpenAPI paths `['/health', '/runs', '/runs/{run_id}']`, live `GET /health` `200`, and `0` leaked rows in `benchmark_items`/`runs`/`spans`.

**Self-review notes:**
- `_execute_run` never holds a reference to `Depends(get_db)`; `add_span` runs pure in-memory inside the worker thread before `asyncio.to_thread()` returns, so there is zero cross-thread `AsyncSession` access.
- `LookupTool({})` is used in `runs.py` (no hardcoded fake policy data prior to Phase 4 corpus seeding); `SearchTool` remains the Phase 1 stub until Phase 4.
- Earlier-phase file touched (user-approved): `backend/api/main.py`; Issue #11 helper extracted: `TraceCollector.attach_run()`.

**Commit:** `a4b312a` — `phase-2: add Runs API endpoints and async background execution — closes #13`

## [2026-12-22 15:45] phase-2: Gate 2 manual verification passed

**What changed:**
- Updated `agentcontext.md`: checked off Phase 2, marked Gate 2 `Passed (2026-12-22)`, advanced active phase to Phase 3 — Deterministic Evaluators, and updated Section 5 Session Handoff Note (referencing commit `2249428` for the Issue #12 docs commit).
- Cleaned up the manual verification test rows (`DELETE FROM runs; DELETE FROM benchmark_items;` → `0` items, `0` runs, `0` spans).

**Why:**
- Ojaswa manually verified Gate 2 end-to-end against live host Ollama (`phi4-mini`) via `POST /runs`, `GET /runs/{id}`, and direct `psql` counts:
  - Run `944be0cb-d577-412b-834a-57d91418ad9f`: `POST /runs` returned immediately with `status: "running"` (did not block `GET /runs`).
  - Completed in ~15s with `status: "completed"` and `final_answer: "The result of (15 + 5) * 3 is 60."`.
  - Span hierarchy verified 1-level deep with strictly ordered timestamps: `agent_run` root (`parent_span_id: null`) → `llm_call` step 1 (`242/27` tokens) → `tool_call` `calculator` (`output: 60.0`) → `llm_call` step 2 (`302/23` tokens).
  - DB counts matched: `runs=1`, `spans: agent_run=1, llm_call=2, tool_call=1`.

**Tests:**
- Added: none (documentation closure + manual test-row cleanup only).
- Status: Gate 2 manual verification passed; automated suite remains `81 passed in 7.71s`, `ruff check .` clean, DB clean (`0` rows).

**Self-review notes:**
- Phase 2 complete and ready to push/PR (`phase-2-tracing`, closes GitHub #11, #12, #13). Strictly linear history preserved (7 commits total including this Gate 2 closure commit; no merge commits).

**Commit:** pending (this Gate 2 closure docs commit on `phase-2-tracing`)

## [2026-12-22 16:37] phase-2: address CodeRabbit PR review findings

**What changed:**
- `backend/agent/runtime.py`: added `_has_non_finite_float()` and guarded `_extract_retrieval_refs()` with `math.isfinite()`; non-search tool outputs containing `NaN`/`Inf` (including nested lists/tuples/dicts) are converted into `{"success": False, "output": None, "error": "non_finite_result"}` before span recording so the model handles the tool failure normally.
- `backend/api/routers/runs.py`:
  - Ended the read transaction opened by `session.get(Run, run_id)` with `await session.commit()` before `await asyncio.to_thread(runtime.run, ...)` (relying on `expire_on_commit=False`).
  - Isolated `provider.close()` in its own `try/except` inside an inner `finally` so a provider cleanup error never skips `collector.close(final_status)`.
  - Added fallback `UPDATE runs SET status='error', ended_at=... WHERE id=:id AND status='running'` when `collector.close()` raises.
  - Added `reconcile_stale_runs()` to mark abandoned `running` rows as `error` on process startup (ADR-010 single-process local scope).
  - Added in-process single-run admission guard (`_MAX_CONCURRENT_RUNS = 1`, reserved synchronously before any `await`, returning `429`) so repeated `POST /runs` calls cannot pile up against host Ollama.
- `backend/api/main.py` (Phase 0): called `reconcile_stale_runs()` on startup inside `lifespan` (catching `SQLAlchemyError`/`OSError` so startup stays resilient).
- `backend/api/schemas.py`: enforced PostgreSQL signed 32-bit `INTEGER` bounds (`-2_147_483_648..2_147_483_647`) on `benchmark_item_id` and `0..2_147_483_647` on `trial_index`.
- `backend/db/models.py`: changed `Run.spans` and `Run.evaluations` relationships to `passive_deletes="all"`.
- `docker-compose.yml` (Phase 0): bound backend port to loopback only (`127.0.0.1:${BACKEND_PORT:-8000}:8000`) to enforce ADR-004's local-only boundary for direct API clients.
- Tests: added `test_runtime_converts_non_finite_tool_output_to_failure` (`test_runtime.py`), loaded both `spans` and `evaluations` via `selectinload` in `test_delete_run_cascades_to_spans_and_evaluations` (`test_models.py`), and switched `test_runs_api.py` to a per-test disposable PostgreSQL schema using `schema_translate_map={None: schema}` plus tests for int32 bounds, `in_transaction() == False` during inference, `provider.close()` error isolation, `collector.close()` fallback `error` update, `429` concurrency guard, and `reconcile_stale_runs()`.

**Why:**
- Fixes all 6 valid inline CodeRabbit findings and mitigates all 3 architecture findings minimally within ADR-004 and ADR-010 constraints.

**Tests:**
- Added: 8 new tests across `test_runtime.py` (+1), `test_models.py` (extended cascade test), and `test_runs_api.py` (+7 new/expanded).
- Status: all passing — `pytest -v` (`89 passed in 11.92s`), `ruff check .` (`All checks passed!`), `docker compose config --quiet` passed, `agentguard_backend` recreated bound to `127.0.0.1:8000->8000/tcp`, live `GET http://127.0.0.1:8000/health` returned `200`, `0` leftover `test_runs_*` schemas, `0` rows in `public.{benchmark_items,runs,spans}`.

**Self-review notes:**
- Initial isolated-schema attempt using `search_path="<schema>,public"` let `Base.metadata.create_all(checkfirst=True)` see `public` tables and write into `public` (caught by `assert 9 == 4`). Cleaned up those 12 items / 9 runs and switched to `execution_options={"schema_translate_map": {None: schema}}`, which qualifies every table explicitly.
- Durable cross-restart job replay / answer recovery remains intentionally out of scope per ADR-010 (no broker/queue); `reconcile_stale_runs()` + fallback status update close the stuck-`running` gap.
- `docker-compose.yml` Postgres port `5432` was left untouched to keep changes minimal (backend API finding targeted port `8000`).
- Earlier-phase files modified: `backend/api/main.py` (+7), `backend/agent/runtime.py` (+16/-1), `docker-compose.yml` (+2/-1).

**Commit:** pending (CodeRabbit review-fixes commit on `phase-2-tracing`)

## [2026-12-22 16:59] phase-2: reject U+0000 in JSONB attributes and retry stale-run reconciliation

**What changed:**
- `backend/tracing/collector.py`: updated `_validate_json_value()` to reject `U+0000` (`"\x00"`) in both string values and dict keys with `ValueError` before buffering (covers `start_run()`, `add_span()`, and `set_root_attributes()`).
- `backend/api/routers/runs.py`: added `_stale_runs_reconciled`, `reset_reconciliation_state()`, and `_ensure_reconciled(*, max_active=0)` so if startup reconciliation fails while Postgres is unavailable, the next `/runs` request (`POST`, `GET /runs`, or `GET /runs/{id}`) retries automatically until it succeeds (zero overhead once reconciled).
- `backend/api/main.py` (Phase 0): reset `_stale_runs_reconciled` on startup and noted retry in warning log.
- Tests: added 3 parametrized `U+0000` cases in `backend/tests/unit/test_collector.py` (`test_add_span_rejects_nul_bytes_and_allows_error_close`) and `test_reconcile_stale_runs_retries_on_request_after_failure` in `backend/tests/integration/test_runs_api.py`.

**Why:**
- Addresses CodeRabbit's remaining inline (`U+0000` JSONB rejection) and startup-reconciliation retry findings on `phase-2-tracing`.

**Tests:**
- Added: 4 tests (`test_collector.py` +3, `test_runs_api.py` +1).
- Status: all passing — `pytest -v` (`93 passed in 11.08s`, including collector, runtime, model, and Runs API tests against PostgreSQL), `ruff check .` (`All checks passed!`), `agentguard_backend` confirmed bound to `127.0.0.1:8000->8000/tcp`, `0` leftover `test_runs_*` schemas, `0` rows in `public.runs`.

**Self-review notes:**
- Durable trace replay after a failed `close()` DB commit and multi-worker admission coordination remain intentionally out of scope per ADR-004 / ADR-010 (single-user local tool, single `uvicorn` worker in `backend/Dockerfile`; fallback `UPDATE runs SET status='error'` guarantees no row stays stuck at `running`).
- Earlier-phase file touched: `backend/api/main.py` (+3/-2).

**Commit:** pending (follow-up review-fixes commit on `phase-2-tracing`)

## [2026-12-25 23:47] phase-3: Evaluator ABC, EvaluatorEngine, and TaskEvaluator (merged #13/#14)

**What changed:**
- Merged PR #31 (`1935dc9`, backlog #13 / GitHub #14): async `Evaluator` ABC with optional `judge_model`, idempotent `EvaluatorEngine` using PostgreSQL `INSERT ... ON CONFLICT ON CONSTRAINT uq_evaluations_run_metric DO UPDATE ... RETURNING` + batch dedup + `session.expunge()`, `0002_evals_unique_run_metric` migration, `Run.spans` `order_by="Span.started_at, Span.id"`, and normal-path `\x00`/`math.isfinite()` validation.
- Merged PR #37 (`67e4f4e`, backlog #14 / GitHub #15): `normalize_text()` (ASCII + Unicode punctuation removal in `backend/evaluation/utils.py`), async `TaskEvaluator` (exact normalized match, word-boundary abstention check preserving punctuation boundaries, exact `ambiguous`/`conflicting` `score=None` rationale, root-span-only `final_answer` extraction).
- Updated `ISSUES_BACKLOG.md` (checked off #13 with `async def` alignment and #14).

**Why:**
- Establishes the shared async evaluation interface, idempotent persistence, and deterministic task-success scoring.

**Tests:**
- Status: all passing — verified in `phase-3-latency-and-evaluations-api` full run (`163 passed in 15.54s`, `ruff check .` clean).

**Self-review notes:**
- Both PRs merged cleanly onto `main` after review and Docker verification.

**Commit:** `1935dc9` (backlog #13 / GitHub #14), `67e4f4e` (backlog #14 / GitHub #15)

## [2026-12-25 23:47] phase-3: LatencyEvaluator and evaluations API endpoints (backlog #16 / GitHub #17)

**What changed:**
- Added `backend/evaluation/latency.py` (`LatencyEvaluator`: `score` = total run duration ms clamped `>= 0.0`, JSON rationale `{"llm_ms", "retrieval_ms", "tool_ms"}` ignoring `agent_run` and unfinished child spans, `0.0` + `"run still in progress"` when `run.ended_at is None`).
- Re-exported `LatencyEvaluator` in `backend/evaluation/__init__.py`.
- Added `EvaluationResponse` in `backend/api/schemas.py` matching `docs/blueprint.md` §4.2.
- Added `backend/api/routers/evaluations.py` (`POST /runs/{run_id}/evaluate` returning `200`, `404` on missing run, `409` on running run; `GET /runs/{run_id}/evaluations` returning `200 []` when unevaluated or sorted by `metric_name ASC`, `404` on missing run). `_default_evaluators()` wires `[TaskEvaluator(), LatencyEvaluator()]` until Issue #15 merges.
- Registered `evaluations_router` in `backend/api/main.py` (+2 lines).
- Added `backend/tests/unit/test_latency_evaluator.py` (4 tests) and `backend/tests/integration/test_evaluations_api.py` (2 schema-isolated Postgres tests covering idempotent re-evaluation, JSON breakdown, `[]`, `409`, `404`, and `422`).
- Updated `ISSUES_BACKLOG.md` (checked off #16) and `agentcontext.md` (Section 1/5; Phase 3 & Gate 3 remain open).

**Why:**
- Satisfies backlog Issue #16 (GitHub Issue #17) with minimal, zero-bloat code and full real-Postgres integration coverage.

**Tests:**
- Added: 4 unit tests + 2 integration tests.
- Status: all passing — `alembic upgrade head` (`0002_evals_unique_run_metric (head)`), `pytest -v` (`163 passed in 15.54s`), `ruff check .` (`All checks passed!`), live OpenAPI routes verified, `0` leaked rows across all 5 app tables.

**Self-review notes:**
- Earlier-phase file touched: `backend/api/main.py` (+2 lines to mount `evaluations_router` at `/runs`).
- Issue #15 (`RetrievalEvaluator` + `ToolEvaluator`) intentionally omitted (PR still has merge conflicts); add both to `_default_evaluators()` in `backend/api/routers/evaluations.py` once merged.

**Commit:** `9985f3a` — `phase-3: add LatencyEvaluator and evaluations API endpoints — closes #17`

## [2026-12-26 19:10] phase-3: wire RetrievalEvaluator and ToolEvaluator after Issue #15 merge

**What changed:**
- Merged PR for backlog #15 / GitHub #16 (`8574be3`): async `RetrievalEvaluator`, async `ToolEvaluator`, and `runtime.py` `+1` line adding `"arguments": args` to `retrieval` spans.
- Rebased `phase-3-latency-and-evaluations-api` onto `origin/main` (`8574be3`), resolving the export merge conflict in `backend/evaluation/__init__.py` to export all 4 evaluators (`LatencyEvaluator`, `RetrievalEvaluator`, `TaskEvaluator`, `ToolEvaluator`).
- Updated `backend/api/routers/evaluations.py` (`_default_evaluators()`) to wire `[TaskEvaluator(), RetrievalEvaluator(), ToolEvaluator(), LatencyEvaluator()]`.
- Expanded `backend/tests/integration/test_evaluations_api.py` to populate `expected_tool="search"`, `relevant_doc_ids=[4, 9]`, and span attributes matching `runtime.py`, asserting all 4 metrics (`task_success=1.0`, `retrieval_relevance=0.5`, `tool_correctness=1.0`, `latency_ms=1620.0`) and idempotent 4-row persistence.
- Updated `ISSUES_BACKLOG.md` (checked off #15 and aligned spec attribute keys with `runtime.py`) and `agentcontext.md` (Gate 3 set to awaiting user manual verification; Phase 3 checkbox left open).

**Why:**
- Completes the full Phase 3 deterministic evaluation pipeline (all 4 evaluators wired behind `POST /runs/{run_id}/evaluate`) ready for Gate 3 manual verification.

**Tests:**
- Status: all passing — `pytest -v` (`202 passed in 15.27s`), `ruff check .` (`All checks passed!`), `alembic current` (`0002_evals_unique_run_metric (head)`), `0` leaked rows across all 5 app tables.

**Self-review notes:**
- Phase 3 and Gate 3 remain open until user runs the 3-fixture Gate 3 manual verification.

**Commit:** `8574be3` (merged Issue #15 / GitHub #16), plus wiring commit on `phase-3-latency-and-evaluations-api`

## [2026-12-26 21:11] phase-3: return score=None for recovery-derived error latency (CodeRabbit review)

**What changed:**
- `backend/evaluation/latency.py`: checks whether a completed root `agent_run` span (`parent_span_id is None`, `ended_at is not None`) exists; when `run.status == "error"` and no completed root span survived (startup reconciliation / fallback `UPDATE`), returns `score=None` with rationale `"latency unavailable: run ended via recovery without completed agent_run span"` instead of publishing intervening downtime as measured `latency_ms`.
- `backend/tests/unit/test_latency_evaluator.py`: added `test_latency_reconciled_error_run_without_root_span_returns_none`.
- `backend/tests/integration/test_evaluations_api.py`: added `test_evaluate_recovered_error_run_marks_latency_unavailable` verifying both `POST /evaluate` and `GET /evaluations`.

**Why:**
- Fixes CodeRabbit's minor architecture finding so recovery timestamps never pollute measured run latency metrics (`latency_ms`) — zero schema migration or `runs.py` edits required (leverages ADR-011 nullable `evaluations.score`).

**Tests:**
- Added: 1 unit test + 1 integration test.
- Status: all passing — `pytest -v` (`204 passed in 17.37s`), `ruff check .` (`All checks passed!`), `alembic current` (`0002_evals_unique_run_metric (head)`), `0` leaked DB rows.

**Self-review notes:**
- Preserves synthetic `max_steps_exceeded` zero-span handling and real traced `error` runs (which do have a completed root `agent_run` span).

**Commit:** included in CodeRabbit follow-up commit on `phase-3-latency-and-evaluations-api`

## [2026-12-27 14:23] phase-3: Gate 3 manual verification passed

**What changed:**
- Updated `agentcontext.md`: checked off Phase 3, marked Gate 3 `Passed (2026-12-27)`, advanced Active Phase to Phase 4 — Benchmark & Real Retrieval, and updated Section 5 Session Handoff Note.
- Records squash-merge commit `951e8b3` on `main` (includes recovery-latency fix `331cf8a`).

**Why:**
- User executed all 3 Gate 3 fixture traces (+ bonus recovered-error run) against live `POST /runs/{id}/evaluate` and confirmed every score matched hand calculation:
  - Fixture 1 (Clean pass): `task_success=1.0`, `retrieval_relevance=1.0`, `tool_correctness=1.0`, `latency_ms=1620.0` (`{"llm_ms": 1200.0, "retrieval_ms": 340.0, "tool_ms": 80.0}`)
  - Fixture 2 (Tool failure): `task_success=0.0`, `retrieval_relevance=0.0`, `tool_correctness=1.0`, `latency_ms=1000.0` (`{"llm_ms": 900.0, "retrieval_ms": 0.0, "tool_ms": 100.0}`)
  - Fixture 3 (Wrong tool): `task_success=1.0`, `retrieval_relevance=0.5`, `tool_correctness=0.5`, `latency_ms=1200.0` (`{"llm_ms": 800.0, "retrieval_ms": 400.0, "tool_ms": 0.0}`)
  - Bonus 4 (Recovered error): `task_success=0.0`, `retrieval_relevance=0.0`, `tool_correctness=0.0`, `latency_ms=null` (`"latency unavailable: run ended via recovery without completed agent_run span"`)
  - Idempotency: repeat `POST /evaluate` on Fixture 1 kept exactly `4` rows per `run_id` (`16` total).
- Fixture rows (`benchmark_item=9001`, 4 runs, spans, evaluations) cleaned up to `0`.

**Tests:**
- Added: none (documentation closure only).
- Status: Gate 3 manual verification passed; suite remains `204 passed in 17.37s`, `ruff check .` clean, `alembic current = 0002_evals_unique_run_metric (head)`.

**Self-review notes:**
- Phase 3 complete. Ready to begin Phase 4 — Benchmark & Real Retrieval.

**Commit:** `951e8b3` (merged PR #17), plus this Gate 3 docs commit on `docs/phase-3-gate-3-passed`


## [2026-12-27 22:22] phase-4: replace SearchTool stub with pgvector cosine search (backlog #17 / GitHub #18)

**What changed:**
- `backend/agent/tools/search.py` (edited in place, +82/-4 lines): replaced stub with real async PostgreSQL + pgvector cosine similarity search (`1.0 - Document.embedding.cosine_distance(query_vec)`, deterministic `ORDER BY distance, Document.id`, `LIMIT top_k`), lazy `@lru_cache(maxsize=2)` `SentenceTransformer` loader, `Settings.embedding_model` / `embedding_dim` / `retrieval_top_k` config, empty/non-string query and `top_k < 1` guards, dimension mismatch check, non-finite score guard (`0.0` for `NaN`/`Inf` such as zero vectors), and disposable `NullPool` engine inside `asyncio.run(...)` so worker-thread sync calls (`ToolExecutor` / `AgentRuntime`) never reuse a cross-loop pool.
- `backend/tests/integration/test_search_tool.py` (new): schema-isolated Postgres + pgvector integration tests using real `all-MiniLM-L6-v2` embeddings verifying top-k ranking, exact `{"id", "title", "content", "score"}` contract, `top_k` override, `ToolExecutor` integration, `lru_cache` single load (`misses == 1`, `hits >= 2`), empty table, and zero-vector finite score (`0.0`).
- Updated Phase 1 unit tests that previously depended on the deleted stub behavior: `backend/tests/unit/test_tools.py` (replaced stub test with input-validation, caching, and dim-mismatch unit test), `backend/tests/unit/test_executor.py` (uses `_StubSearchTool`), and `backend/tests/unit/test_runtime.py` (defaults `_make_executor` to `_EmptySearchTool`).
- Cherry-picked Gate 3 docs commit `3cc5a2c` (`docs/phase-3-gate-3-passed`) as `3b90d8a` onto `phase-4-search-tool` to batch with Issue #17.
- Updated `ISSUES_BACKLOG.md` (checked off #17) and `agentcontext.md` (Section 1/3/5; Phase 4 remains open).

**Why:**
- Satisfies backlog Issue #17 (GitHub Issue #18): enables real semantic retrieval over pgvector without changing `Tool`, `ToolExecutor`, `AgentRuntime`, or `runs.py`.

**Tests:**
- Added: `backend/tests/integration/test_search_tool.py` (2 tests) + updated `test_search_tool_validates_inputs_and_uses_cached_model` in `test_tools.py`.
- Status: all passing — `HF_HUB_DISABLE_XET=1` cached `sentence-transformers/all-MiniLM-L6-v2` in `agentguard_hf_cache` (`(384,) float32`, `st 3.3.1`, `np 2.4.6`, `tf 4.57.6`, `torch 2.5.1+cpu`), `pytest -v` (`206 passed in 34.20s`), `ruff check .` (`All checks passed!`), `0` leaked rows across all 5 app tables, zero `os.getenv`/`os.environ` matches in `backend/`.

**Self-review notes:**
- Earlier-phase files touched: `backend/agent/tools/search.py` (explicit Issue #17 target) and Phase 1 unit tests (`test_tools.py`, `test_executor.py`, `test_runtime.py`) that asserted the old stub output `[]`. Zero other earlier-phase production files touched.
- Pre-existing `pytest_asyncio` warning (`asyncio_default_fixture_loop_scope` unset) left untouched.

**Commit:** `6a61b97` — `phase-4: replace SearchTool stub with pgvector cosine search — closes #18`
