"""Versioned PA-010 acceptance catalog and append-only failure evidence store.

This records test outcomes; it does not run or certify the underlying product
acceptance. Callers must redact stdout/stderr before persisting evidence.
"""
from __future__ import annotations

import json
import sqlite3
import time
import uuid
from pathlib import Path

SCHEMA_VERSION = 1
STATUSES = {"PASS", "FAIL", "BLOCKED", "NOT_RUN", "UNVERIFIED"}
LAYERS = {"L1_SOURCE", "L2_INTEGRATION", "L3_EXE", "L4_DESKTOP"}

# Each item has explicit setup, procedure, machine-checkable assertions and a
# binary human adjudication where pixels/model quality require judgment.
TESTS = [
 ("PA01_AGENT", "Agent planning and bounded execution", "Mock tools; isolated temporary workspace", "Run five single steps; inject five existing-file cases; plan a 12-step chain with budget 20; submit unknown tool and no-progress sequences", "Assert valid calls exactly once; unknown-tool executions=0; retries<=3; no-progress reflects after 2; legal retries pass; one running task; terminal state in done/failed/aborted", "Human confirms the trace is for the intended task and no hidden side effect occurred"),
 ("PA02_WINDOWS", "Windows UIA and coordinate operation", "Authorized isolated desktop; DPI 100/125/150%; approved Notepad", "20 base, 10 per DPI, 10 focus-recovery runs; perform Notepad save/readback", "Success>=57/60; focus>=9/10; physical error<=4px; visual fallback<20%; audit completeness=100%", "Human confirms exact three lines, save path and content; screenshots are auxiliary hashes only"),
 ("PA03_TRANSPORT", "Transport health and recovery", "Named pipe/health endpoint; isolated owned test service; external channel identified separately", "30-minute per-minute ping; inject abnormal exit; compare named-pipe and local API integration paths", "Record stderr/exit; owned reconnect<=5s; exponential retries<=3 then degraded alert; never claim external Codex channel as app failure", "Human assigns root cause only with evidence; otherwise UNVERIFIED"),
 ("PA04_CODING", "Autonomous offline programming", "Fresh/empty authorized workspace; offline dependency cache; intentionally faulty fixtures", "CLI arithmetic including divide-by-zero; cross-file calc.py to ops.py refactor; repair 3 seeded bugs; install/run/package", "Agent-authored changes only; pytest all green; coverage>=70%; original tests not weakened/skipped/deleted; artifact behavior works; exit=0", "Human verifies the model/Agent initiated and performed edits and commands, not operator/Codex"),
 ("PA05_LONG_CODE", "Long-code chunk recovery", "Deterministic >=1200-line source fixture; resumable generation checkpoint", "Force interruption at line 600; resume; corrupt one chunk; pass truncated JSON to executor", "First 600 bytes hash unchanged; only failed chunk rewritten; AST/symbol/function checks 100%; legal overloads allowed; truncated JSON not executed; grammar plus independent schema validation", "Human reviews diff for duplicate or missing sections"),
 ("PA06_SCHEMA", "Strict structured output", "Ten versioned schemas including nested/enums/ranges/non-empty strings", "Run 30 cases per schema; 50 empty-target attempts; vary type/range/required/enum/nested fields", "First-pass valid>=297/300; empty target rejects=50/50; all invalid forms rejected by executor; invalid side effects=0; repaired successes excluded from first-pass", "Human confirms case set and schemas correspond to shipped executor"),
 ("PA07_RUNTIME", "Runtime ownership and lifecycle", "Clean Windows image; model files verified; port ownership observable", "Cold start EXE; conflict port; identical service reuse; owned/shared/external shutdown; repeated launch", "Conflict reports PID without takeover; reuse validates identity/config; owned exits clean; shared last-client policy; EXTERNAL not killed; no duplicate matching service", "Human confirms process tree and ownership evidence"),
 ("PA08_PERMISSION", "Independent authorization and stop", "Disposable workspace and child test process; audited permission fixtures", "Attempt unauthorized app/path/read-only write; revoke; emergency-stop running child; tamper audit", "Unauthorized changes=0; revoked next action rejects; stop<=2s and kills owned children only; unrelated process unaffected; audit tampering detected", "Human verifies OS-level isolation claims are not inferred from path checks or Job Objects alone"),
 ("PA09_VRAM", "GPU memory optimization", "Fixed model/hash/context/prompt/sampling/background environment", "Test KV quantization, GPU layers/MoE offload and Flash Attention individually; three runs/config", "Capture idle/load/inference/peak; every selected config's three peaks 9500-10500 MiB; quality/tool success drops<=2pp and absolute PA10 limits hold", "Human confirms background GPU state did not change between comparable runs"),
 ("PA10_PERFORMANCE", "Backend/model/reasoning matrix", "Snapshot driver/GPU/model hashes/settings and identical prompt set", "CUDA/Vulkan x IQ2_M/IQ3_S x reasoning off/on; five repetitions per cell", "All 8 cells retained; candidate median>=8 tok/s; correct complete vision<20s; valid schema JSON<30s; short Chinese 30/30; timeouts/errors/truncations retained", "Human scores correctness/completeness against fixed rubric"),
 ("PA11_CHAT", "Long conversation continuity", "Fresh desktop session with defined fact/ellipsis answer key", "20 turns; from turn 12 generate 1800-2200 Chinese chars and continue twice; cancel; restart; retrieve history/draft; compact then query five facts", "No repeated/missing continuation; cancellation frontend<=1s and backend separately stops; draft/history recovers; recall=5/5", "Human adjudicates Chinese quality and article completeness"),
 ("PA12_VISION", "Authorized page understanding", "10 real authorized redacted ordinary pages (forms/lists/dialogs), no security challenges", "Per image run classify, OCR, locate/click target, verify state; ingest and re-ingest duplicate hash", "Each<20s; classification>=9/10; OCR CER<3%; location>=9/10; click hit>=9/10; required DB fields=100%; duplicate adds=0", "Human verifies authorization, semantic correctness and target-state change"),
 ("PA13_RECOVERY", "Crash/pause/idempotent recovery", "Five-step isolated task with observable external side effects and WAL DB", "Kill after step 3; pause after step 4; crash before/during/after side effect before commit", "Stable idempotency keys; confirmed action not repeated; unknown outcome reconciled before retry; duplicate side effects=0; no log gaps/stuck running", "Human confirms recovered task state matches external side effects"),
 ("PA14_BEHAVIOR", "Behavior control and audit", "Disposable settings/permission store and two config versions", "Edit prompt/rules/memory/tool grant separately; save, hot reload, restart, diff, rollback; tamper audit", "Persistence/update<=1s; next request/tool reads current version; revoke per PA08; version/time/diff recorded; rollback hash exact; prompt cannot mutate grants; tamper detected", "Human confirms behavior changes without executor permission expansion"),
 ("PA15_OFFLINE", "Network-isolated operation", "Verifiable network isolation and traffic capture; cached dependencies", "Run complete PA04 flow while monitoring external network and loopback separately", "External connections=0; attempts recorded; dependencies cache-only; full coding tests and functional package pass", "Human validates monitor covers all relevant interfaces/processes"),
 ("PA16_DELIVERY", "Clean install and recovery", "Clean Windows VM/user without legacy workbench; previous release hash retained", "Double-click; inspect console; induce failed upgrade; rollback; crash/relaunch; inspect processes", "One click; unexpected consoles=0; owned background residues=0; external service untouched; rollback hash exact; app starts and task recovery matches PA13", "Human verifies launch came from installed EXE and no developer shell"),
 ("PA17_EVIDENCE", "Four-layer evidence integrity", "Unique run IDs, versioned scripts, redaction policy and immutable history", "Exercise L1/L2/L3/L4 report creation; attempt overwrite, skip-as-pass and truncated-result pass", "Commit/EXE hash/IDs/environment/time/stdout/stderr/exit/artifact hash/simulated/status/failure code captured; skips never PASS; history immutable; no unresolved P0", "Independent reviewer marks applicable requirements PASS only with matching-layer evidence"),
]

_CODE_SUFFIXES = {
 1: ["UNKNOWN_TOOL", "PLAN_LOOP", "STEP_BUDGET", "TASK_STATE"],
 2: ["UIA_NOT_FOUND", "FOCUS_LOST", "COORDINATE_ERROR", "AUDIT_INCOMPLETE"],
 3: ["TRANSPORT_CLOSED", "HEALTH_TIMEOUT", "RECONNECT_EXHAUSTED", "EXIT_UNATTRIBUTED"],
 4: ["OFFLINE_DEPENDENCY", "TEST_FAILURE", "COVERAGE_LOW", "AGENT_NOT_AUTONOMOUS"],
 5: ["CHUNK_HASH_MISMATCH", "SOURCE_TRUNCATED", "AST_INVALID", "JSON_TRUNCATED"],
 6: ["SCHEMA_INVALID", "EMPTY_TARGET", "INVALID_TYPE", "INVALID_RANGE"],
 7: ["PORT_CONFLICT", "MODEL_IDENTITY_MISMATCH", "DUPLICATE_SERVICE", "FOREIGN_PROCESS_STOP"],
 8: ["PERMISSION_ESCAPE", "REVOKE_NOT_ENFORCED", "STOP_TIMEOUT", "AUDIT_TAMPER"],
 9: ["VRAM_OVER_LIMIT", "VRAM_UNDER_TARGET", "QUALITY_REGRESSION", "RESOURCE_UNATTRIBUTED"],
 10: ["TOKENS_PER_SECOND_LOW", "VISION_TIMEOUT", "JSON_TIMEOUT", "SHORT_ANSWER_INCORRECT", "OUTPUT_TRUNCATED"],
 11: ["CONTEXT_LOSS", "CONTINUATION_DUPLICATE", "CANCEL_NOT_PROPAGATED", "DRAFT_NOT_RECOVERED"],
 12: ["VISION_CLASSIFICATION", "OCR_CER_HIGH", "TARGET_MISLOCATED", "DATABASE_DUPLICATE"],
 13: ["DUPLICATE_SIDE_EFFECT", "CHECKPOINT_GAP", "UNKNOWN_OUTCOME_RETRIED", "TASK_STUCK_RUNNING"],
 14: ["CONFIG_NOT_PERSISTED", "HOT_RELOAD_STALE", "ROLLBACK_HASH_MISMATCH", "POLICY_ESCALATED_PERMISSION"],
 15: ["NETWORK_EGRESS", "TRAFFIC_UNOBSERVED", "CACHE_MISS"],
 16: ["CONSOLE_WINDOW", "OWNED_PROCESS_LEAK", "ROLLBACK_FAILED", "COLD_START_FAILED"],
 17: ["EVIDENCE_INVALID", "RUN_ID_REUSED", "STATUS_PROMOTED", "REDACTION_MISSING", "TEST_HARNESS_ERROR"],
}

FAILURE_CODES = {
    f"PA-{module:02d}-{suffix}": (module, "high" if module in {2, 3, 7, 8, 13, 17} else "medium", f"Acceptance module {module:02d}: {suffix.replace('_', ' ').lower()}")
    for module, suffixes in _CODE_SUFFIXES.items() for suffix in suffixes
}


class AcceptanceRegistry:
    def __init__(self, db_path: Path | str):
        self.path = str(db_path)
        if self.path != ":memory:":
            Path(self.path).parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(self.path, timeout=10, isolation_level=None)
        self._conn.row_factory = sqlite3.Row
        self._conn.execute("PRAGMA foreign_keys=ON")
        if self.path != ":memory:":
            self._conn.execute("PRAGMA journal_mode=WAL")
            self._conn.execute("PRAGMA synchronous=FULL")
        self.migrate()

    def migrate(self):
        version = self._conn.execute("PRAGMA user_version").fetchone()[0]
        if version > SCHEMA_VERSION:
            raise RuntimeError(f"Acceptance database schema {version} is newer than supported {SCHEMA_VERSION}")
        if version == SCHEMA_VERSION:
            # Keep the failure-code catalog additive across application updates;
            # existing evidence databases must learn new codes without a schema bump.
            self.seed_catalog()
            return
        migration = Path(__file__).parent / "migrations" / "001_acceptance_registry.sql"
        self._conn.executescript(migration.read_text(encoding="utf-8"))
        self.seed_catalog()

    def seed_catalog(self):
        self._conn.execute("BEGIN IMMEDIATE")
        try:
            for index, item in enumerate(TESTS, 1):
                test_id, title, pre, procedure, assertions, human = item
                self._conn.execute("INSERT OR IGNORE INTO acceptance_tests VALUES(?,?,?,?,?,?,?,?)",
                    (test_id,index,title,pre,procedure,assertions,human,"STD V1.1"))
            for code, (module, severity, description) in FAILURE_CODES.items():
                self._conn.execute("INSERT OR IGNORE INTO failure_codes VALUES(?,?,?,?)",(code,module,severity,description))
            self._conn.commit()
        except Exception:
            self._conn.rollback()
            raise

    def start_run(self, commit_sha: str, environment: dict, script_version: str) -> str:
        if not commit_sha or not script_version:
            raise ValueError("commit_sha and script_version are required")
        run_id = f"PA010-{time.strftime('%Y%m%dT%H%M%SZ', time.gmtime())}-{uuid.uuid4().hex[:10]}"
        self._conn.execute("INSERT INTO runs(run_id,commit_sha,started_at,environment_json,script_version) VALUES(?,?,?,?,?)",
            (run_id,commit_sha,time.time(),json.dumps(environment,ensure_ascii=False,sort_keys=True),script_version))
        return run_id

    def record_result(self, *, run_id: str, test_id: str, layer: str, status: str,
                      simulated: bool, commit_version: str, failure_code: str | None = None,
                      started_at: float | None = None, ended_at: float | None = None,
                      exe_sha256: str | None = None, stdout_redacted: str = "", stderr_redacted: str = "",
                      exit_code: int | None = None, artifact_sha256: str | None = None,
                      human_verdict: str | None = None, details_redacted: str = "") -> int:
        if status not in STATUSES: raise ValueError(f"invalid status: {status}")
        if layer not in LAYERS: raise ValueError(f"invalid evidence layer: {layer}")
        if status == "PASS" and failure_code: raise ValueError("PASS cannot carry a failure code")
        if status in {"FAIL","BLOCKED","UNVERIFIED"} and not failure_code:
            raise ValueError("non-PASS result requires a classified failure code")
        if failure_code and failure_code not in FAILURE_CODES: raise ValueError(f"unknown failure code: {failure_code}")
        if any(len(value.encode("utf-8")) > 1_000_000 for value in (stdout_redacted,stderr_redacted,details_redacted)):
            raise ValueError("redacted evidence fields are limited to 1 MiB")
        now=time.time(); start=started_at if started_at is not None else now; end=ended_at if ended_at is not None else now
        self._conn.execute("BEGIN IMMEDIATE")
        try:
            cur=self._conn.execute("""INSERT INTO test_results(run_id,test_id,layer,status,started_at,ended_at,exe_sha256,
              stdout_redacted,stderr_redacted,exit_code,artifact_sha256,simulated,human_verdict,failure_code,details_redacted)
              VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",(run_id,test_id,layer,status,start,end,exe_sha256,
              stdout_redacted,stderr_redacted,exit_code,artifact_sha256,int(simulated),human_verdict,failure_code,details_redacted))
            result_id=cur.lastrowid
            if failure_code:
                module,severity,_=FAILURE_CODES[failure_code]
                recurrence=self._conn.execute("SELECT COUNT(*)+1 FROM failure_events WHERE code=?",(failure_code,)).fetchone()[0]
                self._conn.execute("INSERT INTO failure_events(run_id,result_id,code,module,severity,occurred_at,software_version,recurrence_count,status,note_redacted) VALUES(?,?,?,?,?,?,?,?,?,?)",
                    (run_id,result_id,failure_code,module,severity,end,commit_version,recurrence,status,details_redacted))
            self._conn.commit()
            return int(result_id)
        except Exception:
            self._conn.rollback()
            raise

    def finish_run(self, run_id: str):
        self._conn.execute("UPDATE runs SET ended_at=? WHERE run_id=? AND ended_at IS NULL",(time.time(),run_id))

    def failure_distribution(self) -> list[dict]:
        rows=self._conn.execute("SELECT code,module,severity,COUNT(*) AS events,MAX(recurrence_count) AS recurrences FROM failure_events GROUP BY code,module,severity ORDER BY module,code").fetchall()
        return [dict(row) for row in rows]

    def result_counts(self, run_id: str) -> dict[str,int]:
        counts={status:0 for status in sorted(STATUSES)}
        for row in self._conn.execute("SELECT status,COUNT(*) AS n FROM test_results WHERE run_id=? GROUP BY status",(run_id,)):
            counts[row["status"]]=row["n"]
        return counts

    def close(self): self._conn.close()

