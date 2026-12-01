# PA-010 STD V1.1 test catalog and evidence database

`app/acceptance_registry.py` is the catalog and API. The migration is
`app/migrations/001_acceptance_registry.sql` plus additive integrity migration
`app/migrations/002_evidence_integrity.sql` and
`app/migrations/003_release_candidate_attestation.sql`; `tests/pa010_acceptance_registry.py`
is the reproducible CLI. It stores evidence and does not itself run or pass
product acceptance. All stdout/stderr and notes must be redacted before they
are sent to the registry.

## R2 evidence and release controls

- `record_result(PASS)` validates the evidence artifact itself, bound run ID,
  test ID, layer, source commit, zero exit code, unsimulated provenance,
  applicable true assertions, artifact path/hash, and (for L3/L4) a valid PE
  executable with matching SHA-256 plus a named human PASS adjudicator.
- L3/L4 cannot pass without every V1.1 assertion applicable to that test.
  Simulated evidence cannot pass at any layer. A caller-supplied PASS label is
  only a claim and never sufficient evidence.
- A reviewer name or `human_verdict` string is not an independent review.
  L3/L4 also require a public GitHub Issue #5 comment fetched from the
  canonical GitHub API, authored by the trusted project reviewer, with a
  structured attestation binding the exact run, test, layer, source commit,
  EXE SHA-256, evidence SHA-256, reviewer verification of the release artifact,
  and observed execution. L4 additionally binds observed desktop interaction.
  Missing or unavailable attestation fails closed.
- Registry unit tests use an explicit test-mode registry and mocked review
  source. Test-mode databases can never report release readiness; PE-shaped
  fixtures and mocked reviewer responses are not product evidence.
- Reports use a unique run ID and are written with exclusive file creation;
  existing evidence paths are never overwritten. Tests, runs, catalog, release
  blocker state and event histories are append-only. The one allowed run-state
  transition is open to finished, exactly once.
- Review comment body format is the exact marker `PA010-REVIEW-ATTESTATION-V1`
  on the first line, followed by one JSON object containing `verdict`,
  `run_id`, `test_id`, `layer`, `commit_sha`, `exe_sha256`, `evidence_sha256`,
  `release_artifact_verified: true`, `execution_observed: true`,
  `evidence_reviewed: true`, and for L4 `desktop_interaction_observed: true`.
  The GitHub API author must be `WRX007318`, and the comment must belong to
  this repository's Issue #5. This is an explicit human approval tied to the
  evidence digest; it does not assert code signing or imply approval by Codex.
- The release gate requires one explicit candidate commit SHA and one candidate
  EXE SHA-256. Every module must have passing L1, L2 and required final-layer
  evidence on that exact commit; all L3/L4 results must use the same EXE hash.
  It revalidates evidence and reviewer attestations and refuses release while
  any P0 blocker remains open. PA17 does not assert that the gate itself passed;
  the gate checks the other outcomes and P0 state, avoiding circular evidence.
  Registry/unit tests establish only registry trust, not a product PASS.
- The live inference fixture is a fixed, varied Chinese set (short factual
  answers, code, long text and strict JSON). Each response carries its own
  llama.cpp timing; shared cumulative metrics are not used. Truncation and
  blocked resource cases stay in the evidence ledger.

## Test mapping

| ID | Area | Required precondition and procedure | Machine assertion / human verdict |
|---|---|---|---|
| PA01_AGENT | Planning | Mock tools, isolated workspace; five single steps, five existing-file injections, 12-step chain, unknown tool, no-progress sequence | Call/retry/loop/task-state limits; reviewer confirms no hidden effects |
| PA02_WINDOWS | Windows | Authorized desktop; 20 base + 30 across DPI + 10 focus cases; Notepad save/readback | >=57/60, focus >=9/10, <=4px, visual fallback <20%, complete audit; reviewer verifies exact text/path |
| PA03_TRANSPORT | Transport | Identify external channel separately; 30-min health sampling, abnormal exit injection, named pipe vs local API | reconnect <=5s, <=3 exponential retries then degrade; human root cause requires evidence |
| PA04_CODING | Autonomous coding | Empty and offline-cache workspaces; CLI, multi-file refactor, three seeded bugs, install/run/package | agent-originated edits, pytest green, coverage >=70%, artifact works; reviewer excludes operator/Codex edits |
| PA05_LONG_CODE | Long output | >=1200-line fixture; interrupt at line 600, resume, corrupt a chunk and submit truncated JSON | first 600-byte hash stable, only failed chunk rewrite, AST/symbol/function checks 100%, truncated JSON rejected |
| PA06_SCHEMA | Structured output | Ten nested/enum/range/non-empty schemas; 30 cases each and 50 empty-target attempts | first pass >=297/300; invalid executor calls all rejected; side effects 0 |
| PA07_RUNTIME | Runtime lifecycle | Clean Windows image and verified model; cold start, port conflict, reuse, ownership modes, repeated launch | conflict PID reported; identity/config checked; no duplicate; owned exits; external never killed |
| PA08_PERMISSION | Authorization | Disposable workspace/child process; escape, read-only write, revoke, stop, audit tamper | unauthorized writes 0; revoke enforced; stop <=2s; only owned child stopped; tamper detected |
| PA09_VRAM | Resource use | Fixed model/prompt/config/background; isolate KV/GPU/MoE/Flash Attention changes, 3 runs each | peak each run 9500–10500 MiB; quality/tool drop <=2pp |
| PA10_PERFORMANCE | Inference | Same hardware/model/prompt snapshot; CUDA/Vulkan x IQ2_M/IQ3_S x reasoning, 5 trials/cell | all 8 cells retained; >=8 tok/s, vision <20s, valid JSON <30s, short answer 30/30 |
| PA11_CHAT | Continuity | Fresh session, 20 turns, long response from turn 12, two continuations, cancel, restart/history/compaction | 1800–2200 Chinese chars; no duplicate/gap; frontend cancel <=1s and backend stop verified; recall 5/5 |
| PA12_VISION | Visual understanding | 10 authorized redacted form/list/dialog pages, analyze/click/verify and duplicate ingest | <20s each; classify >=9/10, CER <3%, locate/click >=9/10, DB fields 100%, duplicate inserts 0 |
| PA13_RECOVERY | Crash recovery | Five-step task; crash after step 3, pause after step 4, inject crashes around side effect/commit | idempotency preserved; unknown result reconciled; duplicate effects 0; no log gaps/stuck state |
| PA14_BEHAVIOR | Behavior control | Separate prompt/rules/memory/grants; persist/reload/restart/diff/rollback and audit tamper | <=1s persistence/reload; next action sees version; rollback exact hash; prompt cannot change grants |
| PA15_OFFLINE | Offline mode | Verifiable network isolation and traffic capture, cache-only dependencies, complete PA04 | external connections 0; attempts recorded; complete coding/package tasks pass |
| PA16_DELIVERY | Install | Clean Windows without old workbench; double-click, failed upgrade, rollback, crash/relaunch | unexpected console 0, own process residues 0, external untouched, rollback hash exact |
| PA17_EVIDENCE | Evidence | Unique IDs and versioned scripts; try overwrite, skip-as-pass, truncated evidence | L1–L4 provenance complete; skip/truncation cannot pass; history immutable; no P0 open |

Issue #4's Notepad, calculator, repair-project, and actual chat-operated tools
are part of PA02/PA04/PA07/PA08/PA17. A layer mismatch is not promoted to PASS.

## Dependency and runnable-layer analysis

| ID | Can run without Codex desktop channel | Needs EXE process | Needs real desktop / human judgment | Current local CLI/API entry points |
|---|---|---|---|---|
| PA01 | Yes, mock/unit tests | No for L1; yes to certify the shipped chat loop | No for bounded executor properties | `tests/test_local_agent.py`, `tests/test_computer_agent.py`; exact 5/5/12-step gate still needs dedicated mapped cases |
| PA02 | Partial: UIA unit checks only | Yes | Yes, all DPI/focus trials and Notepad readback | `tests/run_computer_agent_uia_smoke.py`; 60-case run requires an interactive owned desktop |
| PA03 | Yes for local `/health`, named pipe and owned-process fault injection | Yes to test EXE reconnect lifecycle | External Codex transport cannot be controlled from PoJiaAI; desktop proof needs real app | local API monitor possible; no completed 30-minute monitor in this run |
| PA04 | Partial: runner/executor tests | Yes for model-led programming acceptance | Yes, prove edits were initiated by shipped model via chat | `tests/run_computer_agent_model_plan_smoke.py` is read-only and not repair acceptance; no complete repair runner |
| PA05 | Yes, deterministic source/checkpoint/parser tests | Yes for live model interruption | No desktop for byte/AST checks; EXE required to certify its streaming path | `tests/test_pa004_chat.py`; 1200-line model-generation gate not yet a dedicated runner |
| PA06 | Yes for executor schema rejection | No for executor-only subcases | EXE/model required for 300 first-pass structured generations | `tests/test_local_agent.py`, `tests/test_computer_agent.py`; 50 empty-target attempts are runnable offline |
| PA07 | Partial process/API inspection | Yes | Clean-image EXE launch/shutdown requires independent desktop/VM | `tests/test_runtime_profiles.py`; current service is legacy-owned, so cold-start/OWNED tests are blocked from safe execution |
| PA08 | Yes for path, grant, audit and owned-child script tests | No for executor properties; EXE for actual shipped runtime | Human verifies unrelated processes remain untouched | `tests/test_computer_agent.py`, `tests/test_tool_permissions.py`; OS sandbox proof is not available from path checks alone |
| PA09 | Partial telemetry from current service | No for parameter logic; yes to certify shipped config | Requires controlled hardware state and same model service | `nvidia-smi`, `/metrics`, model `/props`; no process changes while legacy owner is active |
| PA10 | Partial live API on current profile | Yes to certify production UI candidate | Human correctness grading is required | live API possible only for IQ2_M CUDA / reasoning off while service is shared; full 8-cell swap requires a maintenance window/owned lifecycle |
| PA11 | Partial storage/stream unit tests | Yes | Actual 20-turn, cancel and restart acceptance requires EXE UI | `tests/test_pa004_chat.py`, live long-form scripts; no 20-turn EXE run in this session |
| PA12 | Synthetic vision API/database tests | Worker/EXE for production linkage | 10 authorized real pages and click-state verification require desktop | `tests/test_vision_acceptance_guards.py`, `tests/test_vision_pipeline_stream.py`, `tests/test_store_worker.py`; fixtures do not count as page acceptance |
| PA13 | Yes, SQLite/checkpoint/subprocess fault injection | No for storage/executor layer | Human needed only to certify actual external effect recovery | `tests/test_store_worker.py`, `tests/test_computer_agent.py`; WAL is not treated as idempotency |
| PA14 | Yes, settings/memory/permissions stores | Yes for hot behavior in app | Model behavior change requires the EXE UI and live inference | `tests/test_settings_store.py`, `tests/test_behavior_policy.py`, `tests/test_tool_permissions.py` |
| PA15 | Partial network isolation can run in controlled OS sandbox | Yes for complete offline user path | Human verifies monitor coverage/process tree | requires verifiable traffic capture/Windows isolation; not attempted on user's live workstation |
| PA16 | Build/rollback scripts can be tested by CLI | Yes | Clean Windows double-click and console/close/restart checks need desktop | packaging scripts + `tests/test_runtime_profiles.py`; clean image absent in this run |
| PA17 | Yes, registry/schema/immutability tests | EXE/report-hash checks require release build | L4 provenance review needs independent human reviewer | `tests/test_acceptance_registry.py`, registry CLI |

Independent local tests may verify L1/L2 behavior. They never satisfy missing
L3/L4 gates. Hardware tests requiring a second model or stopping a service are
not run while PID 9156 (legacy workbench) owns the only active model service.

## Failure code families

The full code dictionary is generated by the module and exposed by `catalog`.
Codes are `PA-{01..17}-{TYPE}` and cover task loops, Windows/UIA, transport,
offline programming, chunk integrity, schema validation, runtime ownership,
permission escape, VRAM, performance, continuity, vision, recovery, behavior
policy, network egress, packaging, and evidence integrity. Each event records
its code, module, severity, software version, recurrence count, run/result IDs,
time, and redacted note. SQLite triggers reject update/delete of failure event
history. A new retest appends a new result/event; a later PASS never removes
prior failures.

## Reproduction

```powershell
python -m unittest tests.test_acceptance_registry -v
python tests/pa010_acceptance_registry.py --db "$env:TEMP\pa010.sqlite3" catalog
python tests/pa010_acceptance_registry.py --db "$env:TEMP\pa010.sqlite3" failures
python tests/pa010_acceptance_registry.py --db "$env:TEMP\pa010.sqlite3" gate --candidate-commit <40-hex-sha> --candidate-exe-sha256 <64-hex-sha>
```

Create a run with `start-run --commit <sha> --script-version <version>` and
redacted environment JSON. Record each result by passing a JSON file to
`record --result-json`; `finish --run-id` closes it and prints status counts.
Use a fresh database per evidence run or retain the local database outside the
repository. Never check a populated local/user database into GitHub.
