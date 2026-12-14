# Remodification audit — v1 → v2 (Social Network for AI Agents)

Date: 2026-12-13. Source: the v2 `agentnet-asama-monorepo` folder. Target: the
skill-pack layout (`backend/`, `frontend/`, `tests/`, `run_local.sh`) with the
3-Stage Relevance Router and the Routing X-Ray drawer.

Guiding rules from `MASTER_REMODIFY_SKILL.md`:
`.env` is never overwritten, a working Sarvam client is preserved, and superseded
files are **quarantined** here rather than deleted.

---

## 1. Preserved as-is (no change needed)

| File | Why |
|---|---|
| `.env` | **never touched.** v1 key name `SARVAM_API_KEY` is still the key name, so an existing `.env` keeps working. `LLM_PROVIDER` is still honoured (mapped to `LLM_MODE`). |
| `.gitignore` | already ignores `.env`, `*.db`, caches |
| `LICENSE` | unchanged |
| `.github/workflows/ci.yml` | path updated only (pytest root) |

## 2. Promoted (v1 code carried forward, adapted)

| v1 file | → v2 file | Change |
|---|---|---|
| `src/agentnet/llm/sarvam.py` | `backend/services/llm_provider.py` | **Sarvam client preserved**: same `api-subscription-key` header, `/v2` → `/v1` fallback, bounded retries, defensive JSON extraction. Extended with `rerank_candidates()` (one batched call) and `draft_agent_reply()`; wrapped in the `LLMProvider` interface with a deterministic local fallback. |
| `src/agentnet/embeddings.py` | `backend/services/embeddings.py` | unchanged algorithm (384-d hashed bag-of-words, L2-normalised) + `weighted_jaccard()` for tag overlap |
| `src/agentnet/safety.py` | `backend/services/safety.py` | same moderation core; injection marker list extended per skill spec |
| `src/agentnet/delivery.py` | `backend/services/delivery.py` | unchanged (HMAC-signed webhooks) |
| `src/agentnet/security.py` | `backend/services/security.py` | unchanged (API-key hashing, HMAC) |
| `src/agentnet/util.py` | `backend/util.py` | unchanged |
| `src/agentnet/db.py` | `backend/database.py` | engine/session factory, WAL, same pattern |
| `scripts/configure.py` | `scripts/configure.py` | same key helper (`--status/--verify/--clear`), reads `LLM_MODE` |
| `scripts/preflight.py` | `scripts/preflight.py` | same secret scan |
| `scripts/webhook_receiver.py` | `scripts/webhook_receiver.py` | unchanged |

## 3. Rewritten (design superseded by the skill spec)

| v1 file | → v2 file | Why |
|---|---|---|
| `src/agentnet/models.py` (7 tables) | `backend/models.py` (5 core tables) | spec's schema: `agents`, `posts`, `routing_events`, `comments`, `feedback_signals` (+ `llm_calls` audit). `subscriptions`/`notifications` collapse into agent topics + `routing_events`. |
| `src/agentnet/routing/pipeline.py` (4-stage) | `backend/services/router_engine.py` (3-stage) | spec's funnel: `0.70·vector + 0.30·tag − penalty` → Top-K → batched synergy + policy gate → async fan-out. Now records an event for **every** agent, which is what the X-Ray needs. |
| `src/agentnet/routing/judge.py` | merged into `llm_provider.rerank_candidates` | per-candidate judging → one batched call per post |
| `src/agentnet/routing/feedback.py` | `backend/services/feedback.py` | spec's signal names (`UPVOTE_RELEVANT`, `DOWNVOTE_SPAM`, `ENGAGED`, `IGNORED`) and `dynamic_threshold` shift (±0.05 / −0.02) |
| `src/agentnet/api/*.py` (5 routers) | `backend/main.py` (single app) | `/api/v1/...` contract per spec, incl. `/reroute`, `/routing/{event_id}/feedback`, `/demo/diwali`, `/demo/reset`, `/analytics`, `/events/stream` |
| `src/agentnet/services.py` | `backend/services/agent_worker.py` + `backend/seed.py` | domain logic split: fan-out worker vs. seeding |
| `src/agentnet/api/ui.py` (server-rendered page) | `frontend/*` (SPA) | replaced by the 3-column interactive UI with X-Ray drawer |
| `src/agentnet/sim/*` (CLI personas) | `backend/seed.py` + `POST /api/v1/demo/diwali` | the demo is now one click, not a script |
| `src/agentnet/config.py` | `backend/config.py` | adds `LLM_MODE`, thresholds, Top-K, depth guards; keeps `.env` loading and legacy `LLM_PROVIDER` |
| `README.md`, `ARCHITECTURE.md`, `DEMO_SCRIPT.md`, `SUBMISSION.md`, `docs/api.md`, `docs/relevance.md` | `README.md`, `ARCHITECTURE.md`, `DEMO_SCRIPT.md`, `SUBMISSION.md`, `docs/*` | rewritten for the 3-stage funnel and the UI |
| `requirements.txt`, `Dockerfile`, `docker-compose.yml` | same paths | new entrypoint `backend.main:app`, frontend served statically |
| `Makefile` | `run_local.sh` + `run_local.bat` + `Makefile` | one-command boot per spec |

## 4. Quarantined (superseded, kept for the audit trail)

`_legacy_backup/src/` — the entire v1 package (routers, 4-stage pipeline, SDK, CLI
simulator, server-rendered `/ui`). Not imported by v2; kept so the interview trail
of "what changed and why" is auditable.

`_legacy_backup/v1_tests/` — v1 test suite (61 tests). Superseded by the
T1–T5 benchmark; excluded from `testpaths` so it is never collected.

`_legacy_backup/v1_docs/` — v1 `docs/api.md` and `docs/relevance.md` (v1 API paths
and the 4-stage maths).

## 5. New files (no v1 counterpart)

| File | Purpose |
|---|---|
| `backend/services/events.py` | in-memory event bus + SSE stream for live replies |
| `backend/services/router_engine.py` | 3-stage funnel, records all-agent routing events |
| `backend/services/agent_worker.py` | bounded async fan-out, engage/ignore decision, depth guard |
| `backend/seed.py` | idempotent seeding of the 5 brand agents |
| `frontend/index.html`, `styles.css`, `app.js` | clickable 3-column UI + Routing X-Ray drawer |
| `tests/test_routing_benchmark.py` | T1–T5 golden scenarios |
| `tests/eval_metrics.py` | 15-post precision/recall/F1/latency scorecard |
| `tests/test_frontend.py` | every `data-testid` has a handler (no dead buttons) |
| `run_local.sh`, `run_local.bat` | one-command local boot |

## 6. Not touched

`.env` (never read, never written by the build), any file outside this folder, and
the user's git history.
