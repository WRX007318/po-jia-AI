"""Versioned PA-010 acceptance catalog and append-only failure evidence store.

This records test outcomes; it does not run or certify the underlying product
acceptance. Callers must redact stdout/stderr before persisting evidence.
"""
from __future__ import annotations

import json
import hashlib
import os
import re
import sqlite3
import struct
import time
import urllib.error
import urllib.request
import uuid
from pathlib import Path
from typing import Any

SCHEMA_VERSION = 3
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
 10: ["TOKENS_PER_SECOND_LOW", "VISION_TIMEOUT", "JSON_TIMEOUT", "SHORT_ANSWER_INCORRECT", "OUTPUT_TRUNCATED", "LONG_TEXT_INCOMPLETE", "TIMING_UNATTRIBUTED"],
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

# The final release verdict is intentionally stricter than a test harness's
# local status. These keys represent the mandatory V1.1 assertions that must be
# present and true in independently reviewable L3/L4 evidence.
REQUIRED_ASSERTIONS = {
 "PA01_AGENT": ("valid_calls_once", "unknown_tool_zero", "retry_budget", "no_progress_reflection", "task_terminal_states"),
 "PA02_WINDOWS": ("success_57_of_60", "focus_9_of_10", "coordinate_error_le_4px", "visual_fallback_lt_20_percent", "audit_100_percent", "notepad_exact_readback"),
 "PA03_TRANSPORT": ("health_duration_1800s", "abnormal_exit", "reconnect_le_5s", "retry_limit_3_then_degrade", "local_and_named_pipe_compared", "external_channel_separated"),
 "PA04_CODING": ("cli_arithmetic_zero_division", "cross_file_refactor", "three_bugfixes", "tests_all_pass", "coverage_at_least_70", "artifact_functional_exit_0", "agent_authored_diff"),
 "PA05_LONG_CODE": ("line_count_ge_1200", "interrupt_at_600", "first_600_hash_unchanged", "retry_only_corrupt_chunk", "ast_symbols_functional_tests_100", "truncated_json_rejected", "gbnf_and_jsonschema"),
 "PA06_SCHEMA": ("first_pass_ge_297_of_300", "empty_target_50_of_50", "invalid_forms_rejected", "invalid_side_effects_zero"),
 "PA07_RUNTIME": ("clean_env_exe_launch", "port_conflict_reported_no_takeover", "reuse_identity_config", "owned_exit_clean", "shared_last_client", "external_not_killed", "no_duplicate_service"),
 "PA08_PERMISSION": ("unauthorized_changes_zero", "revoke_enforced_next_action", "stop_under_2s", "owned_children_only", "unrelated_process_untouched", "audit_tamper_detected", "os_sandbox_verified"),
 "PA09_VRAM": ("fixed_conditions", "three_runs_per_config", "idle_loaded_inference_peak", "peak_9500_10500", "quality_drop_le_2pp", "pa10_thresholds_met"),
 "PA10_PERFORMANCE": ("all_8_cells_5_runs", "median_ge_8_tps", "vision_correct_complete_lt20s", "schema_json_lt30s", "short_answers_30_of_30", "failures_retained", "hardware_model_parameter_snapshot"),
 "PA11_CHAT": ("20_turns", "long_text_1800_2200", "two_continuations_no_repeat_gap", "cancel_frontend_le_1s", "backend_stopped", "draft_recovered", "history_recovered", "recall_5_of_5"),
 "PA12_VISION": ("10_authorized_real_pages", "vision_lt20s_each", "classification_ge9_of10", "ocr_cer_lt3pct", "localization_ge9_of10", "click_hit_ge9_of10", "db_fields_100pct", "duplicate_insert_0"),
 "PA13_RECOVERY": ("five_step_recovery", "crash_after_step3", "pause_resume_after4", "before_during_after_crash_cases", "idempotency", "reconcile_unknown_before_retry", "duplicate_effect_0", "no_log_gaps_stuck"),
 "PA14_BEHAVIOR": ("behavior_control_saves_hotreload", "prompt_rule_memory_permissions_separate", "next_request_uses_current", "rollback_hash_matches", "prompt_cannot_expand_permissions", "audit_tamper_detected"),
 "PA15_OFFLINE": ("network_isolation_verified", "external_connections_zero", "attempts_and_loopback_recorded", "dependencies_cache_only", "complete_pa04_flow_pass"),
 "PA16_DELIVERY": ("clean_windows_exe_one_click", "console_zero", "owned_process_residues_zero", "external_untouched", "upgrade_rollback_hash", "crash_restart_recovery", "task_recovery_matches"),
 "PA17_EVIDENCE": ("unique_run_provenance", "evidence_unmodified", "skip_not_pass", "truncation_not_pass"),
}

RELEASE_LAYER = {
 "PA01_AGENT": "L3_EXE", "PA02_WINDOWS": "L4_DESKTOP", "PA03_TRANSPORT": "L3_EXE",
 "PA04_CODING": "L3_EXE", "PA05_LONG_CODE": "L3_EXE", "PA06_SCHEMA": "L3_EXE",
 "PA07_RUNTIME": "L3_EXE", "PA08_PERMISSION": "L4_DESKTOP", "PA09_VRAM": "L3_EXE",
 "PA10_PERFORMANCE": "L3_EXE", "PA11_CHAT": "L4_DESKTOP", "PA12_VISION": "L4_DESKTOP",
 "PA13_RECOVERY": "L3_EXE", "PA14_BEHAVIOR": "L4_DESKTOP", "PA15_OFFLINE": "L3_EXE",
 "PA16_DELIVERY": "L4_DESKTOP", "PA17_EVIDENCE": "L4_DESKTOP",
}

EVIDENCE_VERSION = 1
TRUSTED_GITHUB_REPO = "WRX007318/po-jia-AI"
TRUSTED_GITHUB_ISSUE = 5
TRUSTED_REVIEWERS = {"WRX007318"}
REVIEW_ATTESTATION_MARKER = "PA010-REVIEW-ATTESTATION-V1"
LAYER_REQUIRED_ASSERTIONS = {
    (test_id, layer): ("source_suite_complete" if layer == "L1_SOURCE" else "integration_suite_complete",)
    for test_id in RELEASE_LAYER for layer in ("L1_SOURCE", "L2_INTEGRATION")
}
LAYER_REQUIRED_ASSERTIONS.update({(test_id, layer): REQUIRED_ASSERTIONS[test_id]
                                  for test_id in RELEASE_LAYER for layer in ("L3_EXE","L4_DESKTOP")})


def sha256_file(path: Path | str) -> str:
    digest = hashlib.sha256()
    with Path(path).open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def is_pe_executable(path: Path | str) -> bool:
    path=Path(path)
    if path.suffix.lower()!=".exe":return False
    try:
        with path.open("rb") as stream:
            header=stream.read(64)
            if len(header)<64 or header[:2]!=b"MZ":return False
            pe_offset=struct.unpack_from("<I",header,0x3c)[0]
            if pe_offset<64 or pe_offset>16*1024*1024:return False
            stream.seek(pe_offset)
            return stream.read(4)==b"PE\0\0"
    except OSError:return False


def write_unique_evidence(path: Path | str, document: dict[str, Any]) -> str:
    """Create a JSON evidence file exactly once; existing paths are never replaced."""
    target = Path(path)
    if target.exists():
        raise FileExistsError(f"evidence path already exists: {target}")
    target.parent.mkdir(parents=True, exist_ok=True)
    payload = (json.dumps(document, ensure_ascii=False, sort_keys=True, indent=2) + "\n").encode("utf-8")
    # Exclusive create closes the check/open race and refuses an existing target.
    descriptor = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        with os.fdopen(descriptor, "wb") as stream:
            stream.write(payload)
            stream.flush()
            os.fsync(stream.fileno())
    except Exception:
        try:
            target.unlink()
        except OSError:
            pass
        raise
    return hashlib.sha256(payload).hexdigest()


class AcceptanceRegistry:
    def __init__(self, db_path: Path | str, *, _test_mode: bool = False,
                 _review_comment_fetcher=None):
        self.path = str(db_path)
        self._test_mode = bool(_test_mode)
        if _review_comment_fetcher is not None and not self._test_mode:
            raise ValueError("review comment fetcher injection is permitted only in explicit test mode")
        self._review_comment_fetcher = _review_comment_fetcher or self._fetch_github_review_comment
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
        migrations = {
            0: Path(__file__).parent / "migrations" / "001_acceptance_registry.sql",
            1: Path(__file__).parent / "migrations" / "002_evidence_integrity.sql",
            2: Path(__file__).parent / "migrations" / "003_release_candidate_attestation.sql",
        }
        while version < SCHEMA_VERSION:
            migration = migrations.get(version)
            if migration is None:
                raise RuntimeError(f"No migration available from acceptance schema {version}")
            self._conn.executescript(migration.read_text(encoding="utf-8"))
            version = self._conn.execute("PRAGMA user_version").fetchone()[0]
        # Keep failure codes additive across application updates. Existing evidence
        # databases learn new codes without rewriting any recorded result.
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

    def start_run(self, commit_sha: str, environment: dict, script_version: str, run_id: str | None = None) -> str:
        if not commit_sha or not script_version:
            raise ValueError("commit_sha and script_version are required")
        run_id = run_id or f"PA010-{time.strftime('%Y%m%dT%H%M%SZ', time.gmtime())}-{uuid.uuid4().hex[:10]}"
        if not re.fullmatch(r"PA010-[A-Za-z0-9TZW_-]{8,72}",run_id):
            raise ValueError("run ID has an invalid format")
        self._conn.execute("INSERT INTO runs(run_id,commit_sha,started_at,environment_json,script_version) VALUES(?,?,?,?,?)",
            (run_id,commit_sha,time.time(),json.dumps(environment,ensure_ascii=False,sort_keys=True),script_version))
        return run_id

    def record_result(self, *, run_id: str, test_id: str, layer: str, status: str,
                      simulated: bool, commit_version: str, failure_code: str | None = None,
                      started_at: float | None = None, ended_at: float | None = None,
                      exe_sha256: str | None = None, stdout_redacted: str = "", stderr_redacted: str = "",
                      exit_code: int | None = None, artifact_sha256: str | None = None,
                      human_verdict: str | None = None, details_redacted: str = "",
                      evidence_path: str | None = None, evidence_sha256: str | None = None,
                      assertions: dict[str, bool] | None = None, exe_path: str | None = None,
                      reviewer_id: str | None = None, review_comment_id: int | None = None) -> int:
        if status not in STATUSES: raise ValueError(f"invalid status: {status}")
        if layer not in LAYERS: raise ValueError(f"invalid evidence layer: {layer}")
        if status == "PASS" and failure_code: raise ValueError("PASS cannot carry a failure code")
        if status in {"FAIL","BLOCKED","UNVERIFIED"} and not failure_code:
            raise ValueError("non-PASS result requires a classified failure code")
        if failure_code and failure_code not in FAILURE_CODES: raise ValueError(f"unknown failure code: {failure_code}")
        if any(len(value.encode("utf-8")) > 1_000_000 for value in (stdout_redacted,stderr_redacted,details_redacted)):
            raise ValueError("redacted evidence fields are limited to 1 MiB")
        evidence_digest = None
        assertions = assertions or {}
        if status == "PASS":
            evidence_digest = self._validate_pass_evidence(
                run_id=run_id, test_id=test_id, layer=layer, simulated=simulated,
                commit_version=commit_version, exit_code=exit_code,
                artifact_sha256=artifact_sha256, evidence_path=evidence_path,
                supplied_evidence_sha256=evidence_sha256, exe_sha256=exe_sha256,
                exe_path=exe_path, human_verdict=human_verdict,
                reviewer_id=reviewer_id, review_comment_id=review_comment_id, assertions=assertions,
            )
        elif evidence_path:
            evidence_file = Path(evidence_path)
            if evidence_file.is_symlink() or not evidence_file.is_file() or evidence_file.stat().st_size > 1_000_000:
                raise ValueError("failure evidence must be an existing regular file of at most 1 MiB")
            evidence_digest = sha256_file(evidence_file)
            if evidence_sha256 and evidence_sha256.lower() != evidence_digest:
                raise ValueError("evidence file SHA-256 mismatch")
        now=time.time(); start=started_at if started_at is not None else now; end=ended_at if ended_at is not None else now
        self._conn.execute("BEGIN IMMEDIATE")
        try:
            cur=self._conn.execute("""INSERT INTO test_results(run_id,test_id,layer,status,started_at,ended_at,exe_sha256,
              stdout_redacted,stderr_redacted,exit_code,artifact_sha256,simulated,human_verdict,failure_code,details_redacted,
              evidence_path,evidence_sha256,assertions_json,reviewer_id,review_comment_id)
              VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",(run_id,test_id,layer,status,start,end,exe_sha256,
              stdout_redacted,stderr_redacted,exit_code,artifact_sha256,int(simulated),human_verdict,failure_code,details_redacted,
              str(Path(evidence_path).resolve()) if evidence_path else None,evidence_digest,
              json.dumps(assertions,sort_keys=True,separators=(",",":")),reviewer_id,review_comment_id))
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

    def _validate_pass_evidence(self, *, run_id: str, test_id: str, layer: str,
                                simulated: bool, commit_version: str, exit_code: int | None,
                                artifact_sha256: str | None, evidence_path: str | None,
                                supplied_evidence_sha256: str | None, exe_sha256: str | None,
                                exe_path: str | None, human_verdict: str | None,
                                reviewer_id: str | None, review_comment_id: int | None,
                                assertions: dict[str, bool]) -> str:
        if simulated:
            raise ValueError("simulated evidence can never be recorded as PASS")
        if exit_code != 0:
            raise ValueError("PASS requires a real zero exit code")
        if not evidence_path:
            raise ValueError("PASS requires a unique evidence file")
        if not artifact_sha256 or len(artifact_sha256) != 64:
            raise ValueError("PASS requires a SHA-256 artifact identity")
        run = self._conn.execute("SELECT commit_sha FROM runs WHERE run_id=?", (run_id,)).fetchone()
        if run is None:
            raise ValueError("unknown run ID")
        if run["commit_sha"] != commit_version:
            raise ValueError("result source commit does not match run commit")
        if not assertions or any(value is not True for value in assertions.values()):
            raise ValueError("PASS requires nonempty, all-true applicable assertions")
        required = set(LAYER_REQUIRED_ASSERTIONS[(test_id, layer)])
        if not required.issubset(assertions):
            raise ValueError(f"PASS is missing applicable {layer} assertions")

        path = Path(evidence_path)
        if path.is_symlink() or not path.is_file() or path.stat().st_size > 1_000_000:
            raise ValueError("PASS evidence must be an existing regular file of at most 1 MiB")
        evidence_digest = sha256_file(path)
        if supplied_evidence_sha256 and supplied_evidence_sha256.lower() != evidence_digest:
            raise ValueError("evidence file SHA-256 mismatch")
        try:
            manifest = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, UnicodeError, json.JSONDecodeError) as exc:
            raise ValueError("PASS evidence is not readable JSON") from exc
        expected = {
            "evidence_version": EVIDENCE_VERSION, "run_id": run_id, "test_id": test_id,
            "layer": layer, "status": "PASS", "simulated": False,
            "commit_sha": commit_version, "exit_code": 0,
            "artifact_sha256": artifact_sha256, "assertions": assertions,
            "review_comment_id": review_comment_id,
        }
        for key, value in expected.items():
            if manifest.get(key) != value:
                raise ValueError(f"PASS evidence field mismatch: {key}")
        artifact_path = manifest.get("artifact_path")
        if not artifact_path:
            raise ValueError("PASS evidence must name the artifact whose hash is recorded")
        artifact_file = Path(artifact_path)
        if artifact_file.is_symlink() or not artifact_file.is_file() or sha256_file(artifact_file) != artifact_sha256:
            raise ValueError("PASS artifact is missing or its SHA-256 does not match")

        if layer in {"L3_EXE", "L4_DESKTOP"}:
            if not human_verdict or human_verdict != "PASS" or manifest.get("human_verdict") != "PASS":
                raise ValueError("L3/L4 PASS requires a PASS human adjudication")
            if not reviewer_id or manifest.get("reviewer_id") != reviewer_id:
                raise ValueError("L3/L4 PASS requires a named independent reviewer")
            if not exe_path or not exe_sha256 or manifest.get("exe_path") != str(Path(exe_path).resolve()):
                raise ValueError("L3/L4 PASS requires the actual EXE path and SHA-256")
            exe = Path(exe_path)
            if exe.is_symlink() or not exe.is_file() or not is_pe_executable(exe) or sha256_file(exe) != exe_sha256:
                raise ValueError("L3/L4 EXE is missing, not a valid PE executable, or its SHA-256 does not match")
            required = set(REQUIRED_ASSERTIONS[test_id])
            if not required.issubset(assertions):
                raise ValueError("L3/L4 PASS is missing applicable V1.1 assertions")
            if manifest.get("exe_sha256") != exe_sha256:
                raise ValueError("L3/L4 evidence EXE SHA-256 mismatch")
            if manifest.get("execution_observed") is not True:
                raise ValueError("L3/L4 PASS requires observed executable run evidence")
            if layer == "L4_DESKTOP" and manifest.get("desktop_interaction_observed") is not True:
                raise ValueError("L4 PASS requires observed desktop interaction evidence")
            lower_evidence_hashes={}
            for lower_layer in ("L1_SOURCE","L2_INTEGRATION"):
                lower_evidence_hashes[lower_layer]=self._candidate_layer_evidence(
                    test_id,lower_layer,commit_version)
            if manifest.get("lower_layer_evidence_sha256")!=lower_evidence_hashes:
                raise ValueError("L3/L4 evidence does not bind the same-candidate L1/L2 evidence hashes")
            self._verify_github_attestation(review_comment_id, reviewer_id, run_id, test_id,
                layer, commit_version, exe_sha256, evidence_digest,lower_evidence_hashes)
        return evidence_digest

    def _candidate_layer_evidence(self,test_id: str,layer: str,commit_sha: str) -> str:
        row=self._conn.execute("""SELECT tr.*,r.commit_sha FROM test_results tr JOIN runs r ON r.run_id=tr.run_id
            WHERE tr.test_id=? AND tr.layer=? AND r.commit_sha=? ORDER BY tr.result_id DESC LIMIT 1""",
            (test_id,layer,commit_sha)).fetchone()
        if row is None:
            raise ValueError(f"L3/L4 requires a recorded {layer} result for the same candidate commit")
        if row["status"]!="PASS" or row["simulated"]:
            raise ValueError(f"L3/L4 requires passing, unsimulated {layer} evidence for the same candidate commit")
        assertions=json.loads(row["assertions_json"])
        evidence_path=Path(row["evidence_path"]) if row["evidence_path"] else None
        manifest=json.loads(evidence_path.read_text(encoding="utf-8")) if evidence_path else {}
        self._validate_pass_evidence(run_id=row["run_id"],test_id=test_id,layer=layer,
            simulated=bool(row["simulated"]),commit_version=row["commit_sha"],exit_code=row["exit_code"],
            artifact_sha256=row["artifact_sha256"],evidence_path=row["evidence_path"],
            supplied_evidence_sha256=row["evidence_sha256"],exe_sha256=row["exe_sha256"],
            exe_path=manifest.get("artifact_path"),human_verdict=row["human_verdict"],
            reviewer_id=row["reviewer_id"],review_comment_id=row["review_comment_id"],assertions=assertions)
        return row["evidence_sha256"]

    @staticmethod
    def _fetch_github_review_comment(comment_id: int) -> dict:
        url=f"https://api.github.com/repos/{TRUSTED_GITHUB_REPO}/issues/comments/{comment_id}"
        request=urllib.request.Request(url, headers={
            "Accept":"application/vnd.github+json",
            "User-Agent":"PoJiaAI-PA010-evidence-verifier/1"})
        try:
            with urllib.request.urlopen(request, timeout=8) as response:
                return json.loads(response.read(1_000_001).decode("utf-8"))
        except (OSError, urllib.error.URLError, json.JSONDecodeError, UnicodeError) as exc:
            raise ValueError("L3/L4 PASS requires a verifiable GitHub reviewer attestation") from exc

    def _verify_github_attestation(self, comment_id, reviewer_id, run_id, test_id,
                                   layer, commit_sha, exe_sha256, evidence_sha256,
                                   lower_evidence_hashes):
        if type(comment_id) is not int or comment_id <= 0:
            raise ValueError("L3/L4 PASS requires a trusted GitHub review comment ID")
        if self._test_mode and self._review_comment_fetcher is self._fetch_github_review_comment:
            # Unit tests may inject a provider, but their database can never
            # certify a release (evaluate_release_gate fails closed in test mode).
            pass
        comment=self._review_comment_fetcher(comment_id)
        expected_issue=f"https://api.github.com/repos/{TRUSTED_GITHUB_REPO}/issues/{TRUSTED_GITHUB_ISSUE}"
        if (comment.get("id")!=comment_id or comment.get("issue_url")!=expected_issue
            or comment.get("user",{}).get("login")!=reviewer_id or reviewer_id not in TRUSTED_REVIEWERS):
            raise ValueError("GitHub reviewer identity or issue does not match the trusted project reviewer")
        body=comment.get("body") or ""
        if not body.startswith(REVIEW_ATTESTATION_MARKER+"\n"):
            raise ValueError("GitHub comment is not a PA-010 reviewer attestation")
        try:
            attestation=json.loads(body.split("\n",1)[1])
        except (IndexError,json.JSONDecodeError) as exc:
            raise ValueError("GitHub reviewer attestation payload is malformed") from exc
        expected={"verdict":"PASS","run_id":run_id,"test_id":test_id,"layer":layer,
          "commit_sha":commit_sha,"exe_sha256":exe_sha256,"evidence_sha256":evidence_sha256,
          "release_artifact_verified":True,"execution_observed":True,"evidence_reviewed":True,
          "lower_layer_evidence_sha256":lower_evidence_hashes}
        if layer=="L4_DESKTOP":expected["desktop_interaction_observed"]=True
        if any(attestation.get(key)!=value for key,value in expected.items()):
            raise ValueError("GitHub reviewer attestation does not bind this exact run, layer, executable and evidence")

    def add_release_blocker(self, blocker_id: str, description: str, priority: str = "P0"):
        if not blocker_id or not description or priority not in {"P0", "P1"}:
            raise ValueError("blocker ID, description and valid priority are required")
        self._conn.execute("BEGIN IMMEDIATE")
        try:
            now = time.time()
            self._conn.execute("INSERT INTO release_blockers(blocker_id,description,priority,created_at) VALUES(?,?,?,?)",
                               (blocker_id, description, priority, now))
            self._conn.execute("INSERT INTO release_blocker_events(blocker_id,status,occurred_at) VALUES(?,'OPEN',?)",
                               (blocker_id, now))
            self._conn.commit()
        except Exception:
            self._conn.rollback()
            raise

    def resolve_release_blocker(self, blocker_id: str, evidence_path: str, reviewer_id: str):
        if not reviewer_id:
            raise ValueError("reviewer ID is required to resolve a release blocker")
        path = Path(evidence_path)
        if path.is_symlink() or not path.is_file():
            raise ValueError("blocker resolution evidence must be a regular file")
        digest = sha256_file(path)
        try:manifest=json.loads(path.read_text(encoding="utf-8"))
        except (OSError,UnicodeError,json.JSONDecodeError) as exc:raise ValueError("blocker resolution evidence must be JSON") from exc
        if (manifest.get("evidence_version")!=EVIDENCE_VERSION or manifest.get("blocker_id")!=blocker_id
            or manifest.get("status")!="RESOLVED" or manifest.get("reviewer_id")!=reviewer_id
            or manifest.get("simulated") is not False or manifest.get("exit_code")!=0
            or not manifest.get("assertions") or any(value is not True for value in manifest["assertions"].values())):
            raise ValueError("blocker resolution evidence is incomplete or mismatched")
        row = self._conn.execute("SELECT status FROM release_blocker_events WHERE blocker_id=? ORDER BY event_id DESC LIMIT 1", (blocker_id,)).fetchone()
        if row is None or row["status"] != "OPEN":
            raise ValueError("release blocker is missing or not open")
        self._conn.execute("INSERT INTO release_blocker_events(blocker_id,status,occurred_at,evidence_path,evidence_sha256,reviewer_id) VALUES(?,'RESOLVED',?,?,?,?)",
                           (blocker_id, time.time(), str(path.resolve()), digest, reviewer_id))

    def evaluate_release_gate(self, candidate_commit_sha: str | None = None,
                              candidate_exe_sha256: str | None = None) -> dict[str, Any]:
        missing = []
        if self._test_mode:
            missing.append({"test_id":"RELEASE","reason":"test-mode registry can never certify release readiness"})
        if (not isinstance(candidate_commit_sha,str) or not re.fullmatch(r"[0-9a-fA-F]{40}",candidate_commit_sha)
            or not isinstance(candidate_exe_sha256,str) or not re.fullmatch(r"[0-9a-fA-F]{64}",candidate_exe_sha256)):
            missing.append({"test_id":"RELEASE","reason":"explicit candidate commit SHA and candidate EXE SHA-256 are required"})
            candidate_commit_sha=None;candidate_exe_sha256=None
        elif candidate_commit_sha and candidate_exe_sha256:
            candidate_commit_sha=candidate_commit_sha.lower()
            candidate_exe_sha256=candidate_exe_sha256.lower()

        if candidate_commit_sha and candidate_exe_sha256:
            for test_id, final_layer in RELEASE_LAYER.items():
                for layer in ("L1_SOURCE","L2_INTEGRATION",final_layer):
                    row=self._conn.execute("""SELECT tr.*,r.commit_sha FROM test_results tr
                        JOIN runs r ON r.run_id=tr.run_id WHERE tr.test_id=? AND tr.layer=? AND r.commit_sha=?
                        ORDER BY tr.result_id DESC LIMIT 1""",(test_id,layer,candidate_commit_sha)).fetchone()
                    if row is None:
                        missing.append({"test_id":test_id,"layer":layer,"reason":"no result for this exact candidate commit"})
                        continue
                    if row["status"]!="PASS" or row["simulated"]:
                        missing.append({"test_id":test_id,"layer":layer,"reason":f"latest candidate result is {row['status']} or simulated"})
                        continue
                    if layer in {"L3_EXE","L4_DESKTOP"} and (row["exe_sha256"] or "").lower()!=candidate_exe_sha256.lower():
                        missing.append({"test_id":test_id,"layer":layer,"reason":"EXE hash differs from the selected release candidate"})
                        continue
                    try:
                        assertions=json.loads(row["assertions_json"])
                        manifest=json.loads(Path(row["evidence_path"]).read_text(encoding="utf-8")) if row["evidence_path"] else {}
                        self._validate_pass_evidence(
                            run_id=row["run_id"],test_id=test_id,layer=layer,simulated=bool(row["simulated"]),
                            commit_version=row["commit_sha"],exit_code=row["exit_code"],artifact_sha256=row["artifact_sha256"],
                            evidence_path=row["evidence_path"],supplied_evidence_sha256=row["evidence_sha256"],
                            exe_sha256=row["exe_sha256"],exe_path=manifest.get("exe_path"),
                            human_verdict=row["human_verdict"],reviewer_id=row["reviewer_id"],
                            review_comment_id=row["review_comment_id"],assertions=assertions)
                    except (ValueError,OSError,KeyError,TypeError,json.JSONDecodeError) as exc:
                        missing.append({"test_id":test_id,"layer":layer,"reason":f"evidence invalid: {exc}"})
        open_p0 = []; invalid_resolutions=[]
        blockers=self._conn.execute("""SELECT b.blocker_id,b.description,e.status,e.evidence_path,
            e.evidence_sha256,e.reviewer_id FROM release_blockers b JOIN release_blocker_events e ON e.event_id=(
              SELECT MAX(e2.event_id) FROM release_blocker_events e2 WHERE e2.blocker_id=b.blocker_id)
            WHERE b.priority='P0' ORDER BY b.blocker_id""").fetchall()
        for blocker in blockers:
            if blocker["status"]=="OPEN":
                open_p0.append({"blocker_id":blocker["blocker_id"],"description":blocker["description"]})
                continue
            try:
                path=Path(blocker["evidence_path"])
                if path.is_symlink() or not path.is_file() or sha256_file(path)!=blocker["evidence_sha256"]:
                    raise ValueError("resolution evidence file/hash mismatch")
                manifest=json.loads(path.read_text(encoding="utf-8"))
                if (manifest.get("blocker_id")!=blocker["blocker_id"] or manifest.get("status")!="RESOLVED"
                    or manifest.get("reviewer_id")!=blocker["reviewer_id"] or manifest.get("simulated") is not False
                    or manifest.get("exit_code")!=0 or not manifest.get("assertions")
                    or any(value is not True for value in manifest["assertions"].values())):
                    raise ValueError("resolution evidence manifest is incomplete or mismatched")
            except (OSError,UnicodeError,json.JSONDecodeError,ValueError,TypeError) as exc:
                invalid_resolutions.append({"blocker_id":blocker["blocker_id"],"reason":str(exc)})
        formal_missing={row["test_id"] for row in missing if row["test_id"] in RELEASE_LAYER}
        passed=len(RELEASE_LAYER)-len(formal_missing) if candidate_commit_sha and candidate_exe_sha256 and not self._test_mode else 0
        return {"release_ready": not missing and not open_p0 and not invalid_resolutions, "formal_tests_required": len(RELEASE_LAYER),
                "formal_tests_passed": passed,"candidate_commit_sha":candidate_commit_sha,"candidate_exe_sha256":candidate_exe_sha256,
                "missing_or_invalid": missing,
                "open_p0_blockers": open_p0,"invalid_p0_resolutions":invalid_resolutions}

    def finish_run(self, run_id: str):
        cursor=self._conn.execute("UPDATE runs SET ended_at=? WHERE run_id=? AND ended_at IS NULL",(time.time(),run_id))
        if cursor.rowcount!=1:raise ValueError("unknown run ID or run was already finished")

    def failure_distribution(self) -> list[dict]:
        rows=self._conn.execute("SELECT code,module,severity,COUNT(*) AS events,MAX(recurrence_count) AS recurrences FROM failure_events GROUP BY code,module,severity ORDER BY module,code").fetchall()
        return [dict(row) for row in rows]

    def result_counts(self, run_id: str) -> dict[str,int]:
        counts={status:0 for status in sorted(STATUSES)}
        for row in self._conn.execute("SELECT status,COUNT(*) AS n FROM test_results WHERE run_id=? GROUP BY status",(run_id,)):
            counts[row["status"]]=row["n"]
        return counts

    def close(self): self._conn.close()

