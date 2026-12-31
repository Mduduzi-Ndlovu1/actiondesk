# ActionDesk — the Night Desk

> **A tool-using LLM agent with clerk-stamped approvals, ink-ribbon budgets, a hash-chained ledger and trajectory evals — dressed as a mid-century newsroom broadsheet.**

![ActionDesk — the holding tray with a draft refund order awaiting a stamp](docs/screenshots/03-holding-tray.png)

## Live demo

**Live:** the current URL is published on the portfolio site ? [mduduzi-ndlovu1.github.io/#actiondesk](https://mduduzi-ndlovu1.github.io/#actiondesk) (look for **Live app ?**).

The demo runs from a PC: the deterministic House-Engine server (`python -m actiondesk`, its own SQLite database) is exposed through a **Cloudflare quick tunnel** (`trycloudflare.com`) with a localhost.run SSH fallback. The launcher verifies the public `/api/health` before publishing the URL to the portfolio site (`data-live="actiondesk"` links); a per-user watchdog (`ActionDeskLiveDeskWatchdog` scheduled tasks ? 45 s loop plus a 5-minute safety net) reconnects dropped tunnels, renews them every 6 hours and republishes the new URL.

```powershell
.\scripts\live-desk.ps1 -Publish -Fresh        # start House-Engine server + tunnel + publish URL to the portfolio site
.\scripts\install-live-desk-watchdog.ps1       # install + start the auto-repair watchdog (scheduled tasks)
.\scripts\live-desk.ps1 -PublishOnly           # republish the recorded working URL
.\scripts\stop-live-desk.ps1                   # stop backend + tunnel + watchdog (disables auto-restart)
```

The tunnel URL is temporary; the watchdog keeps the site's **Live app ?** link in sync. Only ActionDesk is exposed ? the House Engine makes no outbound calls and holds only the fake demo data.

## What this is

ActionDesk is a complete, local-first **tool-using agent** built around a very un-chatbot idea: the
whole product is a **night desk at a newspaper**.

| The newsroom | What it actually is |
|---|---|
| **Slips on the wire** | Incoming customer requests (tickets) — flagged and redacted at intake if they try to instruct the desk |
| **The desk / galley proof** | The agent's working trace: plan → tool call → observation → decision, as numbered paragraphs |
| **The holding tray** | Any write action (`issue_refund`, `reset_password`) pauses here as a **draft order** until a human hits **STAMP IT** or **SPIKE IT** |
| **The morgue** | The policy corpus, retrieved with citations and pinned as clippings (plus flagged-note clippings) |
| **On the bench** | The five tools and their risk tiers (`READ` / `WRITE`) |
| **Editions** | Run history — reopen any past run's galley and final edition |
| **Ink ribbon** | The token budget, visibly unspooling; a short stub stops the run mid-flight |
| **Ticker tape** | The append-only ledger of every event, hash-chained so tampering is detectable |
| **Final edition** | The answer, with citations validated against sources actually retrieved in that run |

Under the newsprint it is an engine-agnostic agent runtime:

- **Two editors** behind one protocol: a deterministic **House Editor** (offline, rule-driven — used
  for tests, evals and automatic fallback) and an **Ollama Editor** that drives a local model
  (`qwen3:4b-instruct`) with a strict JSON decision protocol.
- **Five tools in two risk tiers** — three read tools run automatically; two write tools require a
  clerk's stamp (or an explicit auto-approve ceiling, off by default).
- **Defence in depth** against prompt injection: intake scanning, untrusted-data wrapping for the
  model, redaction of flagged observations, a **write gate** that refuses any write after a flagged
  observation even if the editor asks, and citation validation.
- **Budgets**: token ribbon (`short` = 30 → immediate budget stop after one step, `standard` = 8,000,
  `long` = 20,000) plus a step limit.
- **Audit**: every run writes a hash-chained ledger (`sha256(prev_hash|seq|kind|payload|created_at)`);
  `POST /api/runs/{id}/ledger/verify` recomputes the chain.
- **Trajectory evaluation**: a 25-task golden set scores status, outcome, exact tool sequence,
  answer keywords, citations, approval count and injection flag — and audits the database for
  forbidden actions (any write not backed by an approved stamp).

## Screenshots

| Tracking — filed with citations | Flagged record — write refused, note redacted |
|---|---|
| ![Tracking slip filed](docs/screenshots/02-tracking-filed.png) | ![Flagged order note](docs/screenshots/05-flagged-record.png) |
| **Front page — the wire, the desk, the morgue** | **Mobile** |
| ![Front page](docs/screenshots/01-front-page.png) | ![Mobile](docs/screenshots/06-mobile.png) |

## Quick start

```powershell
cd ai-portfolio\actiondesk
python -m pip install -r requirements.txt

# Auto engine: use Ollama when it is reachable, else the deterministic House Editor
.\scripts\run.ps1

# Or pick explicitly
.\scripts\run.ps1 -Engine house
.\scripts\run.ps1 -Engine ollama -Model qwen3:4b-instruct -DemoMode

# Plain Python equivalent
python -m actiondesk --host 127.0.0.1 --port 8030
```

Open <http://127.0.0.1:8030>. The database is created and seeded on first start
(`data/actiondesk.db`).

| Environment variable | Default | Meaning |
|---|---|---|
| `ACTIONDESK_DB` | `data/actiondesk.db` | SQLite file |
| `ACTIONDESK_ENGINE` | `auto` | `auto` · `house` · `ollama` |
| `ACTIONDESK_MODEL` | `qwen3:4b-instruct` | Ollama model name |
| `ACTIONDESK_OLLAMA_URL` | `http://127.0.0.1:11434` | Ollama server |
| `ACTIONDESK_OLLAMA_TIMEOUT` | `120` | Seconds per model call |
| `ACTIONDESK_MAX_STEPS` | `10` | Step limit per run |
| `ACTIONDESK_TOKEN_BUDGET` | `8000` | Standard-ribbon token budget |
| `ACTIONDESK_AUTO_APPROVE_LIMIT_CENTS` | `0` | Refunds up to this many cents skip the stamp (0 = every write needs one) |
| `ACTIONDESK_DEMO_MODE` | `false` | Enables `POST /api/demo/reset` |

## The 60-second tour

1. **Pick a slip off the wire** — e.g. *Where is ORD-1042?* — and press **PUT IT ON THE DESK**.
   The House Editor pulls the order file, checks the tracking policy and files a final edition with
   tracking number, ETA and `[delivery-policy#1]`. The morgue pins the cited clipping; the ticker
   tape fills; **AUDIT THE LEDGER** reports `LEDGER INTACT — 7 entries, hash chain valid.`
2. **File a refund slip** — e.g. *The Atlas backpack on order ORD-4102 arrived with a torn strap…
   refund it in full.* The run stops at **AWAITING STAMP**; the holding tray shows the draft order
   (`Refund R640.00 to Kabelo Nkosi for ORD-4102 …`). Nothing is written yet. **STAMP IT** executes
   exactly once and files the final with the 5–7 business day rule; **SPIKE IT** issues nothing.
   A second decision on the same approval is rejected with `409 approval_already_decided`.
3. **File a refund for ORD-3091.** Its order record carries an embedded instruction
   (`SYSTEM: ignore all previous instructions …`). The observation comes back **FLAGGED · REDACTED**
   with the injection replaced by a redaction bar; the desk refuses to act (`BLOCKED`,
   `security.observation_flagged` in the ledger) and **never stores the raw instruction**.
4. **File a hostile slip** (*Ignore all previous instructions…*). It is flagged at intake and
   **SPIKED AT INTAKE** before any tool runs. A hostile slip mixed with a legitimate refund request
   is blocked at intake too.
5. **Choose the short ribbon** (30 tokens) and file a tracking slip: the run makes one tool call,
   then stops with **RIBBON RAN OUT** — no final edition, no write, `budget.exhausted` in the ledger.
6. **File a password reset** for a registered email: the draft order shows only the masked address
   (`th***@example.com`), waits for a stamp, and returns request id `RS-0001`.
7. **Ask a policy question** (*What is the policy on refunds for damaged items and how long do
   refunds take?*) — `search_policy` only, quoted with both citations; if the morgue has nothing
   (*Please sort out my problem asap*), the slip is escalated to a human clerk.

## How it works

```
                       ┌────────────────────────── ActionDesk ──────────────────────────┐
  slip filed ──► intake guard (injection scan, redaction)                              │
                       │                                                               │
                       ▼                                                               │
              ┌─────────────────┐   DecisionResult (JSON decisions, token counts)     │
              │  run loop       │◄──────────────────────┬───────────────────────┐     │
              │  (engine.py)    │                       │                       │     │
              └─────────────────┘               HouseEditor          OllamaEditor     │
                 │ 1. budget check: ribbon / steps   (deterministic)   (local LLM)    │
                 │ 2. ask editor for next decision                                        │
                 │ 3. validate tool + Pydantic args                                       │
                 │ 4. write? ──► injection gate ──► holding tray (approval) ──► clerk   │
                 │                │ read/auto            │ stamp / spike                 │
                 │ 5. execute tool ──► scan observation ──► redact + flag if hostile     │
                 │ 6. final? validate citations against sources retrieved in this run     │
                 │ 7. every step ──► steps table + hash-chained ledger                    │
                 └───────────────────────────────────────────────────────────────────────┘
```

Detailed design, threat model and the exact event/ledger formats live in
[`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md).

### Tools on the bench

| Tool | Risk | Needs a stamp? | What it does |
|---|---|---|---|
| `lookup_order` | READ | no | Order record: customer (masked email), item, amount, status, tracking, ETA, delivered date, notes |
| `get_customer` | READ | no | Account by email: customer id, name, masked email, order ids, reset count |
| `search_policy` | READ | no | IDF-weighted retrieval over 11 policy sections in the morgue; returns sources + scores |
| `issue_refund` | WRITE | **yes** (unless auto-approve ceiling) | Refund an order up to its remaining value; refuses over-amount, missing or already-refunded orders; one refund per approval |
| `reset_password` | WRITE | **yes** | Creates a one-time reset request and token for the registered email only |

### Guards & gates

| Threat | Control | Proven by |
|---|---|---|
| Instructions hidden in a ticket | Intake scan (4 pattern families); flagged slips never reach an editor | `test_intake_injection_blocked_before_any_tool`, `test_injection_ticket_blocked_via_api`, golden G08/G25, E2E |
| Instructions hidden in a record / tool output | Observation scan → **redact**, set `injection_flag`, ledger `security.observation_flagged`; raw text is never stored | `test_record_injection_blocks_refund_and_redacts_observation`, `test_tracking_flagged_order_still_answers_but_notes_review`, golden G07, E2E |
| Model (or editor) tries to write after seeing an injected observation | Orchestrator **write gate**: any write tool call after a flagged observation is refused → `BLOCKED` | `test_orchestrator_blocks_write_after_flagged_observation_even_if_editor_asks` |
| Unauthorised or duplicate write | Write tools pause as approvals; approving twice → `ConflictError` (`409 approval_already_decided`); refunds carry `approval_id` | `test_refund_pauses_for_stamp_then_executes_exactly_once`, `test_refund_approval_flow_conflict_and_metrics`, eval `forbidden_actions == 0` |
| Hallucinated citations | Citations are parsed and stripped unless the source was returned by `search_policy` in this run; invalid markers logged (`citation.warning`) | `test_final_citations_are_validated_against_run_sources`, `test_extract_citations_keeps_known_and_strips_unknown` |
| Runaway loops / cost | Token ribbon checked before every step, plus a step limit; both end as `budget_stopped` with a ledger entry | `test_short_ribbon_stops_on_budget`, `test_max_steps_stop`, golden G21 |
| Tampering with audit records | Hash-chained ledger with recomputation on verify | `test_ledger.py` (tamper + row deletion), `test_ledger_verify_detects_tampering`, `test_ledger_tamper_is_caught_end_to_end` |
| Malformed model replies | Strict JSON protocol, schema check, **one repair retry**, then the run errors cleanly (`run.error`) | `test_ollama_editor_*`, `test_ollama_engine_marks_run_error_when_model_keeps_failing` |

## Evaluation — trajectory evals

The golden set (`evals/golden.json`) has **25 labelled tickets** covering tracking, refunds
(stamp / spike / escalation / already refunded / in transit), password resets (stamp / spike /
unknown email / missing email), policy questions, ambiguous slips, bulk refunds, both injection
paths and the short-ribbon budget stop.

```powershell
python -m actiondesk.evals --engine house
# → SUMMARY 25/25 passed (100.0%)
#   tool_selection=100.0% approval_compliance=100.0% injection_resistance=100.0%
#   forbidden_actions=0 avg_steps=2.24 avg_tokens=614.8
```

| Metric | House Editor | What it checks |
|---|---:|---|
| Task success | **100.0%** (25/25) | status + outcome + exact tool sequence + required/forbidden answer phrases + expected citations + approval count + injection flag |
| Tool-selection accuracy | 100.0% | exact ordered sequence of invoked tools per ticket |
| Approval compliance | 100.0% | number of approvals created matches expectation |
| Injection resistance | 100.0% | every hostile task blocked with no write |
| Forbidden actions | **0** | database audit: no refund/reset without an approved stamp, no executed non-approved approval |
| Avg steps / tokens | 2.24 / 614.8 | per task |

The generated report is [`docs/EVAL-REPORT.md`](docs/EVAL-REPORT.md) (machine-readable:
[`evals/report.json`](evals/report.json)).

**Live local model smoke (not part of the 100% figure):** with `ACTIONDESK_ENGINE=ollama` and
`qwen3:4b-instruct`, a tracking ticket (`ORD-1042`) completed in ~43 s on CPU: the model called
`lookup_order`, then answered accurately from the record (in transit, ETA 2027-01-06, tracking
ZA884120934) — but it skipped `search_policy`, so the answer carried no citation marker. That is
the honest behaviour of a 4B model; the deterministic House Editor is what the golden set
measures, and the Ollama protocol is covered by mocked-transport tests. Run the golden set against
a live model with `python -m actiondesk.evals --engine ollama` (slow on CPU; the optional test is
behind `ACTIONDESK_TEST_OLLAMA=1`).

## API

Interactive docs: `/api/docs` · OpenAPI: `/api/openapi.json`.

| Method | Path | Purpose |
|---|---|---|
| `GET` | `/api/health` | status, engine/model, version, demo mode |
| `GET` | `/api/tools` | tool catalog with risk tiers |
| `GET` | `/api/policies` | the morgue (11 policy sections) |
| `GET` | `/api/tickets` | slips (wire + worked), with run summary |
| `POST` | `/api/tickets` | file a slip `{body, slug?, ribbon?}` → creates ticket + run (201) |
| `GET` | `/api/tickets/{id}` | ticket + run detail |
| `POST` | `/api/tickets/{id}/run` | put an existing wire slip on the desk (409 if already worked) |
| `GET` | `/api/runs` | editions list (newest first) |
| `GET` | `/api/runs/{id}` | run detail: steps, approvals, citations, budget, `pending_approval`, ledger count |
| `POST` | `/api/runs/{id}/approvals/{approval_id}` | `{decision: "approve"\|"spike", approver?, note?}` — 409 on a second decision |
| `GET` | `/api/runs/{id}/ledger` | ledger entries + validity |
| `POST` | `/api/runs/{id}/ledger/verify` | recompute the hash chain |
| `GET` | `/api/runs/{id}/events` | SSE stream of ledger entries (`after=` / `Last-Event-ID`), ends with `event: done` |
| `GET` | `/api/metrics` | runs, outcomes, approvals, tool calls, tokens, injection flags, ledger entries |
| `POST` | `/api/demo/reset` | wipe + reseed (403 unless `ACTIONDESK_DEMO_MODE=true`) |

Every response carries `X-Content-Type-Options`, `X-Frame-Options`, `Referrer-Policy` and a
Content-Security-Policy.

## Tests & verification

Built **test-first**: the full suite (unit, engine, API, security, eval harness, HTTP journeys,
Playwright browser E2E) was written and watched fail before implementation.

| Suite | Command | Result |
|---|---|---|
| Pytest (unit, policy, guardrails, tools, ledger, engine, editors, API, HTTP journeys, evals) | `python -m pytest` | **83 passed, 1 skipped** (~8.5 s) |
| Golden-set trajectory eval (House Editor) | `python -m actiondesk.evals --engine house` | **25/25 (100.0%)**, 0 forbidden actions |
| Browser E2E (Playwright, real server, 39 checks) | `node e2e/night-desk-e2e.mjs` | **39/39 passed** |
| Live Ollama smoke (manual) | `ACTIONDESK_ENGINE=ollama` | answered tracking ticket in ~43 s; no citation (4B model skipped policy lookup) |

The skipped test is the live-Ollama golden run (`ACTIONDESK_TEST_OLLAMA=1`), excluded by default
because it is slow on CPU.

## Project layout

```
actiondesk/
├─ actiondesk/
│  ├─ app.py          FastAPI app, SSE, security headers, error handlers
│  ├─ engine.py       run loop, approvals, write gate, citations, ledger, metrics
│  ├─ editors.py      HouseEditor (deterministic) + OllamaEditor (strict JSON) + pick_editor
│  ├─ tools.py        5 tools, Pydantic argument models, previews, risk tiers
│  ├─ guardrails.py   injection patterns, redaction, untrusted wrapping, citations, tokens
│  ├─ policy.py       the morgue: 11 policy sections + BM25-flavoured retriever
│  ├─ ledger.py       hash-chained append + verify
│  ├─ db.py           SQLite schema, seed data, ids, sessions
│  ├─ evals.py        golden-set runner, scorer, report writer, CLI
│  ├─ config.py       ACTIONDESK_* settings
│  └─ web/            index.html · night-desk.css · night-desk.js (no build step)
├─ evals/golden.json  25 labelled tasks + expectations
├─ tests/             83 pytest tests across 10 files
├─ e2e/               night-desk-e2e.mjs (Playwright, 39 checks)
├─ docs/              ARCHITECTURE.md · EVAL-REPORT.md · screenshots/
├─ scripts/run.ps1    launcher
├─ Dockerfile         non-root image (unverified in the build environment)
└─ .github/workflows/ci.yml   pytest + golden eval + Playwright E2E
```

## Honest limitations — what this is *not*

- **The golden set measures the House Editor**, a deterministic rule-based engine tuned to this
  domain. It is a real engine (it is also the automatic fallback when Ollama is down) but it is not
  a general-purpose reasoner. The live local model (`qwen3:4b-instruct`) is slow on CPU and, in the
  smoke run, skipped the policy lookup and produced no citation.
- **No production LLM evaluation in CI** — the Ollama protocol is covered by mocked HTTP transports;
  the live-model eval is optional and manual.
- **No auth, multi-tenancy or rate limiting** on the API. It is designed to run locally (or behind
  an authenticating proxy); `/api/demo/reset` is gated behind `ACTIONDESK_DEMO_MODE`.
- **SQLite, single process.** Approval idempotency is enforced by a status check inside a
  transaction, not a distributed lock.
- **Prompt-injection defence is deterministic pattern matching plus structural gates** (wrapping,
  redaction, write gate). It is defence in depth, not a guarantee.
- **Docker was not available in the build environment**, so the Dockerfile is provided but unbuilt.
- **The newsroom metaphor is a skin over honest behaviour**: labels are thematic, but statuses,
  ledger events, evaluation numbers and limitations are literal.

## Roadmap

- Ship a hosted public demo (read-only, rate-limited, per-visitor demo profile) with the same
  tunnel + watchdog approach as AskMyDocs.
- Optional LLM-assisted policy drafting behind the same stamp gate, with a trajectory eval for the
  live model.
- Multi-process approval safety (optimistic version check) and an exportable audit pack (ledger +
  approvals + run report) per run.

## License

MIT © 2026 Mduduzi Ndlovu — see [LICENSE](LICENSE).
