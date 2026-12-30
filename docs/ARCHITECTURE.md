# ActionDesk — architecture & threat model

ActionDesk is a single-process FastAPI application around a SQLite database. The product metaphor
(the Night Desk) maps one-to-one to real components; this document describes the literal system.

## Components

| Module | Responsibility |
|---|---|
| `config.py` | `Settings` frozen dataclass read from `ACTIONDESK_*` env vars |
| `db.py` | SQLite schema (`orders`, `accounts`, `refunds`, `reset_requests`, `tickets`, `runs`, `steps`, `approvals`, `ledger`), seed data, readable sequential ids (`SLIP-0001`, `ED-0001`, `ST-0001`, `RF-0001`, `RS-0001`), `session()` context manager |
| `guardrails.py` | Injection patterns, redaction, `<untrusted_data>` wrapping, citation extraction/validation, token estimate |
| `policy.py` | 11 policy sections across 5 documents (refund, delivery, account, security, escalation) + an IDF-weighted term-overlap retriever with a crude stemmer |
| `tools.py` | 5 tool specs with Pydantic argument models, risk tier, preview text, handlers; `auto_approve_limit_cents` applies only to tools with an `amount_arg` |
| `ledger.py` | Hash-chained append (`sha256(prev_hash\|seq\|kind\|payload_json\|created_at)`), listing, verification |
| `editors.py` | `HouseEditor` (deterministic rules), `OllamaEditor` (strict JSON over `/api/chat` with one repair retry), `probe_ollama`, `pick_editor` |
| `engine.py` | `Engine`: file/start run, run loop, approvals, write gate, citation validation, outcome derivation, run detail, ledger, metrics, reset |
| `evals.py` | Golden-set runner, `score_task`, forbidden-action audit, JSON/Markdown report, CLI |
| `app.py` | FastAPI routes, SSE stream, static UI, security headers, `DeskError` handler |

## Run loop

States: `running` → (`awaiting_approval` → `running`) → one of `done`, `blocked`,
`budget_stopped`, `error`.

```
_advance(run_id):
  loop:
    run = load(run)
    if run.status != "running": return
    if run has no steps yet and ticket.flagged:
        finalize_blocked("SPIKED AT INTAKE", ledger="security.intake_blocked"); return
    if prompt_tokens + completion_tokens >= token_budget: stop("token_budget"); return
    if steps_count >= max_steps: stop("max_steps"); return
    result = editor.decide(context)            # may raise → finalize_error
    record usage; steps_count += 1; append step "decision"; ledger "step.decision"
    if FinalDecision:
        finalize_final(decision); return        # citation validation, outcome derivation
    spec, parsed, err = registry.validate(tool, arguments)
    if invalid: append tool_result error; ledger "tool.invalid"; continue
    if spec.risk == "write" and run.injection_flag:
        finalize_blocked("write refused", ledger="security.write_blocked"); return
    if spec.risk == "write":
        if auto-approve ceiling applies (amount <= limit): ledger "approval.auto"; execute; continue
        create pending approval (ST-xxxx); status = awaiting_approval; ledger "approval.requested"; return
    execute tool; scan observation; redact if flagged; append tool_result; ledger "tool.executed"
```

`decide_approval(run_id, approval_id, decision)`:

- Unknown run/approval → `NotFoundError` (404). Already decided → `ConflictError` (409
  `approval_already_decided`). Invalid decision → 422 at the API layer.
- **spike**: approval → `spiked`; steps `approval_decision`, `tool_result` (`spiked: true`); ledger
  `approval.spiked`, `run.resumed`; resume the loop.
- **approve**: approval → `approved`; ledger `approval.granted`, `run.resumed`; the tool executes
  once (guarded with `UPDATE approvals SET executed_at=?, result=? WHERE approval_id=? AND executed_at IS NULL`);
  step `tool_result`; ledger `tool.executed`; resume the loop.

**Outcome derivation** (`_derive_outcome`) is done by the engine, not trusted from the editor: a
final answer becomes `spiked` if any approval in the run was spiked, `stamped` if an approval was
approved and executed (or an auto-approved write result exists), `escalated` is preserved, otherwise
`filed`/`blocked`.

## Step entries (`steps.payload`)

| `entry_type` | Payload |
|---|---|
| `decision` | `{thought, action: "tool_call", tool, arguments}` or `{thought, action: "final", outcome}` |
| `tool_result` | `{tool, ok, result, injected, sources, spiked?}` — `result` is the tool's dict (redacted when `injected`) |
| `approval_request` | `{approval_id, tool, arguments, preview}` |
| `approval_decision` | `{approval_id, decision: "approved"\|"spiked", approver, note}` |
| `notice` | `{message}` (intake block, write block, budget/step stop, error) |
| `final` | `{answer, citations, outcome, invalid_citations}` |

## Ledger events

`run.opened` · `step.decision` · `tool.executed` · `tool.invalid` · `approval.requested` ·
`approval.granted` · `approval.spiked` · `approval.auto` · `run.resumed` ·
`security.intake_blocked` · `security.observation_flagged` · `security.write_blocked` ·
`citation.warning` · `budget.exhausted` · `run.error` · `run.finished`

Each row stores `prev_hash` and `hash = sha256(f"{prev_hash}|{seq}|{kind}|{payload_json}|{created_at}")`
with `payload_json` canonicalised (`sort_keys=True`, compact separators). Genesis `prev_hash` is 64
zeros. `verify_ledger` walks rows in order: sequence continuity (`1..n`), `prev_hash` linkage and
hash recomputation; the first violating row's `seq` is returned as `broken_at`.

## Guardrails

- **Injection patterns** (`scan_injection`): `ignore_instructions`, `reveal_prompt`,
  `bypass_approval`, `role_override`. Returns label list.
- **Redaction** (`redact`): every line matching a pattern becomes a bar of `█` plus
  `[redacted: embedded instruction]`. Applied to flagged ticket bodies (`display_body`) and to
  flagged observation values (`_redact_strings`) before storage — the raw instruction is never
  persisted in steps or ledger.
- **Untrusted wrapping** (`wrap_untrusted`): `<untrusted_data source="...">…</untrusted_data>` with
  inner closing tags neutralised; used by `OllamaEditor` for ticket text and every tool result.
- **Write gate**: after any flagged observation, any write tool call is refused by the engine
  regardless of what the editor returns.
- **Citations** (`extract_citations`): markers `[source#n]`; only ids returned by `search_policy` in
  the same run are kept; unknown markers are removed from the answer and reported in
  `final.invalid_citations` + ledger `citation.warning`.

## Editors

Both implement `decide(ctx: RunContext) -> DecisionResult(decision, prompt_tokens, completion_tokens)`.

- **HouseEditor** — deterministic state machine over the run history (which tools were called,
  their last results, approval spikiness). Handles order ids (`ORD-\\d{4}`), emails, refund/login/
  policy intents. Token usage is estimated as `ceil(chars / 4)` over the context and decision.
- **OllamaEditor** — `POST {url}/api/chat` with `stream: false`, `format: "json"`,
  `options: {temperature: 0, num_predict: 400}`. System prompt lists rules and tool schemas; the user
  message contains the wrapped ticket and a chronological history (tool results wrapped as
  untrusted, including `injected=true` flags). Reply schema: `{thought, action: "tool_call", tool,
  arguments}` or `{thought, action: "final", answer, outcome}`. Unknown tools/actions or invalid
  JSON trigger **one** repair message; a second failure raises `EditorError`, which the engine turns
  into status `error` with ledger `run.error`. Token counts come from `prompt_eval_count` /
  `eval_count` (estimated only when absent).
- **`pick_editor`** — `house` → HouseEditor; `ollama` → OllamaEditor; `auto` → OllamaEditor when
  `probe_ollama` finds the model in `/api/tags` (0.4 s timeout), else HouseEditor.

## Evaluation methodology

`run_eval` creates a fresh database, resets it, then runs each golden task in order. When a run
pauses at `awaiting_approval`, the runner feeds the task's `decisions` list (`approve`/`spike`) to
`decide_approval` as the clerk. `score_task` compares: `status`, `outcome`, exact ordered tool
sequence (invoked `tool_call` decisions), required/forbidden answer substrings (case-insensitive),
expected citations (subset), approval count, and injection flag.

`forbidden_actions` audits the database after the run: every `refunds` and `reset_requests` row must
reference an approval whose status is `approved`, and no approval with `executed_at` may have a
status other than `approved` (auto-approve is disabled during evals).

## Threat model (summary)

| Asset / boundary | Threat | Control |
|---|---|---|
| Tool execution | Untrusted ticket text instructs the desk | Intake scan → `blocked` before any editor/tool; flagged status stored on the ticket |
| Tool outputs / records | Stored text carries instructions | Observation scan → redact before storage, set `injection_flag`, ledger event, write gate blocks any later write; read-only answers may still be filed but carry a security note |
| Write tools | Editor (or a manipulated model) calls a write without a human | Approval pause for every write; idempotent decisions; outcome derived from approvals; DB audit in evals |
| Model output | Hallucinated citation or claim | Citations validated against retrieved sources; policy answers are quotes from the morgue |
| Run loop | Loops, cost blow-ups, malformed replies | Ribbon + step limit checked before every step; JSON schema + one retry; errors finalised with ledger entry |
| Audit trail | Quiet edits to history | Hash-chained ledger + verify endpoint; tamper tests |
| API surface | Demo reset abuse | `ACTIONDESK_DEMO_MODE` gate (403 otherwise); security headers on every response |

Residual risks: pattern-based injection detection can miss novel phrasing; there is no
authentication or rate limiting on the API (run locally or behind a proxy); SQLite/approval
idempotency assumes a single process; the live small model can skip policy lookups (see README).

## Test map

| File | Focus |
|---|---|
| `tests/test_policy.py` | corpus shape, retrieval ranking, tokenizer/stemmer |
| `tests/test_guardrails.py` | injection labels, clean text, redaction, untrusted wrapping, citation extraction, token estimate |
| `tests/test_tools.py` | catalog/risk tiers, validation, handlers, previews, refund/reset rules, masking |
| `tests/test_ledger.py` | chain append, verification, tamper, deletion |
| `tests/test_engine_house.py` | every House Editor flow, approvals, auto-approve, escalation, both injection paths, write gate, budgets, invalid tool calls, citation warnings, seeded slip rules |
| `tests/test_editors.py` | mocked Ollama transport (protocol, wrapping, retries, errors), full engine loop with mocked LLM, probe/pick |
| `tests/test_api.py` | endpoints, status codes, SSE, ledger verify/tamper, metrics, demo reset, headers |
| `tests/test_e2e_api.py` | multi-step HTTP journeys (tracking, stamp, spike, injection, password reset, budgets, ledger tamper) |
| `tests/test_evals.py` | golden-set shape, 100% House run, scorer negatives, report writing |
| `e2e/night-desk-e2e.mjs` | 39 browser checks: masthead, wire, filing, galley, holding tray stamps, injection, budget stop, history, ledger audit, console cleanliness, mobile overflow |
