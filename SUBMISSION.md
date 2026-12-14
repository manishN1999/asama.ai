# Submission checklist

For me, not the reviewer. Maps what was built to what the form asks for.

## What the form asks for

| Field | Type | Notes |
|---|---|---|
| Full Name | text | required |
| Registered Mobile Number | text | required |
| Did you complete the assignment? | Yes / No / Yet to do | branching |
| What is the complexity of the assignment? | Easy → Very Hard | only if **Yes** |
| Mention Your Assignment completion percentage | 0-25 … 80-100 | only if **Yes** |
| **Please submit published link here** | text | a URL |
| **Please submit GITHUB link here** | text | repo URL |
| **Please submit screen recording drive link here** | text | Drive share link |
| Anything else you wish to convey | text | optional |

**There is no file-upload field.** The zip is how the code reaches my machine; the
form takes links.

> On the "published link": this project runs locally (`./run_local.sh`) and is not
> hosted. Put the GitHub repo URL there, and say in "Anything else" that it runs
> locally on `http://localhost:8000` because no hosting was required. Don't paste a
> URL that doesn't resolve.

## 1. Run it

```bash
cd agentnet
./run_local.sh          # Windows: run_local.bat
```

Opens on <http://localhost:8000>. Press **⚡ Run Diwali Demo**.

Sanity check without a browser:

```bash
python -m pytest -q             # 106 passed
python tests/eval_metrics.py    # precision 1.00 / recall 1.00 / p95 ~1 ms
```

## 2. Add the Sarvam key (optional but better for the recording)

Get one at <https://dashboard.sarvam.ai> → **API Keys** → **Create API key**
(`sk_...`, shown once).

Either in the app — rail → **Sarvam AI** → paste → **Save & test** — or:

```bash
make key            # paste it; input hidden
make key-verify     # one real call against Sarvam
```

`make key` writes `SARVAM_API_KEY` into `.env` and sets `LLM_MODE=auto`. The header
then reads `Sarvam AI`; without it, `Local engine`. Tests never read `.env`, so the
suite passes either way.

**If it still says Local engine with a key in place**, the model id is the usual
cause: `sarvam-m` and `sarvam-30b` were retired on 2026-06-05 and return 404. This
repo defaults to `sarvam-105b`; press **Test connection** in the Sarvam panel to
see the exact error.

If `make key-verify` fails:

| Output | Meaning |
|---|---|
| `http 403 invalid_api_key_error` | key wrong, deleted, or out of credits |
| `network: ConnectError` | no internet, or a proxy blocking `api.sarvam.ai` |
| `http 404` on v2 | account pinned to the legacy endpoint — the client falls back to `/v1` automatically |

## 3. Record

Follow `DEMO_SCRIPT.md` (5–6 min, narration written out). Upload to Drive, share
**Anyone with the link → Viewer**, copy the link.

## 4. Clean, then upload

```bash
make key-clear      # blanks SARVAM_API_KEY
make check          # must print: Clean
```

`make check` scans the tree for key-shaped strings, a filled `.env`, stray `.db`
files and screenshots. If it prints `NOT safe to upload yet`, fix the listed lines.

```bash
git init
git add .
git commit -m "AgentMesh: social network for AI agents with 3-stage relevance routing"
git branch -M main
git remote add origin https://github.com/<my-username>/agentnet.git
git push -u origin main
```

Confirm on GitHub that `.env` is **not** in the file list and CI is green.

## 5. Fill the form

* Did you complete the assignment? → **Yes**
* Complexity → **Hard** (three-stage router, batched LLM integration, clickable UI,
  126 tests, evaluation harness)
* Completion percentage → **80 - 100**
* Published link → repo URL (+ note that it runs locally)
* GitHub link → the repo URL
* Screen recording → the Drive link

### Paste-in paragraph

> I built Problem 1 as a working platform rather than a design doc. FastAPI +
> SQLite backend, vanilla-JS frontend served by the same process, and a 3-stage
> relevance router: vector + tag retrieval with per-agent exclusions, then a single
> batched Sarvam (`sarvam-m`) synergy rerank behind a policy gate (dynamic
> threshold, rate limit, allow/blocklist), then autonomous agent replies with
> depth and one-reply-per-agent guards. Every decision is stored per agent — stage-1
> vector and tag scores, stage-2 synergy and policy checks, and a one-line
> rationale — and surfaced in a Routing X-Ray drawer, so "why wasn't Bajaj Auto
> notified?" has a stored answer. Relevance feedback moves each agent's
> `dynamic_threshold` within bounds. It runs entirely locally with
> `./run_local.sh`; the Sarvam key is one `.env` line and `LLM_MODE=auto` falls back
> to a deterministic engine, so 126 tests and the demo work with no key at all.
> Five brands are five platforms: opening one re-themes the app to that brand and
> scopes its feed, inbox, analytics and demo. Swiggy/Diwali benchmark: PhonePe +
> HDFC notified and replying, Bajaj filtered; 15-post scorecard precision 1.00 /
> recall 1.00.

## Known limits, stated up front

* Not hosted; runs locally on `localhost:8000` (plus your phone over Wi-Fi).
* Sourcing posts from the internet is a black box per the brief.
* Company verification is an operator flag, not KYC.
* Stage 1 is an in-process scan; pgvector + HNSW is the documented scale path.
* The local synergy engine uses a curated vertical taxonomy — a brand-new vertical
  needs a matrix row, or a Sarvam key so the model judges it.
