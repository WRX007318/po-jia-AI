import hashlib
import json
import sqlite3
import struct
import sys
import tempfile
import unittest
import uuid
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app"))
from acceptance_registry import (  # noqa: E402
    AcceptanceRegistry, FAILURE_CODES, LAYERS, RELEASE_LAYER, REQUIRED_ASSERTIONS,
    SCHEMA_VERSION, STATUSES, TESTS, sha256_file, write_unique_evidence,
)


class AcceptanceRegistryTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.registry = AcceptanceRegistry(self.root / "acceptance.sqlite3")

    def tearDown(self):
        self.registry.close()
        self.tmp.cleanup()

    def _run(self):
        return self.registry.start_run("a" * 40, {"os": "test"}, "registry-tests/2")

    def _pass_case(self, run, test_id="PA17_EVIDENCE", layer="L1_SOURCE", *,
                   assertions=None, human=True, simulated=False):
        artifact = self.root / f"artifact-{test_id}-{layer}.bin"
        artifact.write_bytes(b"verified-test-artifact")
        artifact_hash = sha256_file(artifact)
        exe = None
        exe_hash = None
        reviewer = None
        human_verdict = None
        if layer in {"L3_EXE", "L4_DESKTOP"}:
            exe = self.root / "PoJiaAI.exe"
            pe=bytearray(128);pe[:2]=b"MZ";struct.pack_into("<I",pe,0x3c,64);pe[64:68]=b"PE\0\0";exe.write_bytes(pe)
            exe_hash = sha256_file(exe)
            if human:
                reviewer = "independent-reviewer-test"
                human_verdict = "PASS"
            assertions = assertions or {name: True for name in REQUIRED_ASSERTIONS[test_id]}
        else:
            assertions = assertions or {"test_assertion": True}
        evidence = self.root / f"{run}-{test_id}-{layer}-{uuid.uuid4().hex}.json"
        manifest = {
            "evidence_version": 1,
            "run_id": run,
            "test_id": test_id,
            "layer": layer,
            "status": "PASS",
            "simulated": simulated,
            "commit_sha": "a" * 40,
            "exit_code": 0,
            "artifact_path": str(artifact.resolve()),
            "artifact_sha256": artifact_hash,
            "assertions": assertions,
        }
        kwargs = {}
        if exe:
            manifest["exe_path"] = str(exe.resolve())
            manifest["exe_sha256"] = exe_hash
            manifest["human_verdict"] = human_verdict
            manifest["reviewer_id"] = reviewer
            kwargs.update(exe_path=str(exe), exe_sha256=exe_hash,
                          human_verdict=human_verdict, reviewer_id=reviewer)
        digest = write_unique_evidence(evidence, manifest)
        kwargs.update(evidence_path=str(evidence), evidence_sha256=digest,
                      assertions=assertions, artifact_sha256=artifact_hash,
                      exit_code=0, simulated=simulated)
        return kwargs, evidence, manifest

    def _record_pass(self, run, test_id="PA17_EVIDENCE", layer="L1_SOURCE", **kwargs):
        fields, _, _ = self._pass_case(run, test_id, layer, **kwargs)
        return self.registry.record_result(run_id=run, test_id=test_id, layer=layer,
            status="PASS", commit_version="a" * 40, **fields)

    def test_catalog_has_all_17_modules_failure_codes_and_release_assertions(self):
        rows = self.registry._conn.execute("SELECT * FROM acceptance_tests ORDER BY module").fetchall()
        self.assertEqual(len(TESTS), 17)
        self.assertEqual([row["module"] for row in rows], list(range(1, 18)))
        for row in rows:
            self.assertTrue(row["preconditions"].strip())
            self.assertTrue(row["procedure"].strip())
            self.assertTrue(row["machine_assertions"].strip())
            self.assertTrue(row["human_decision"].strip())
            self.assertEqual(row["standard_version"], "STD V1.1")
        self.assertEqual(set(RELEASE_LAYER), {row["test_id"] for row in rows})
        self.assertEqual(set(REQUIRED_ASSERTIONS), set(RELEASE_LAYER))
        self.assertTrue(all(REQUIRED_ASSERTIONS.values()))
        self.assertTrue(all(code.startswith(f"PA-{module:02d}-") for code, (module, _, _) in FAILURE_CODES.items()))
        self.assertIn("PA-17-TEST_HARNESS_ERROR", FAILURE_CODES)
        self.assertIn("PA-10-OUTPUT_TRUNCATED", FAILURE_CODES)
        self.assertEqual({row["module"] for row in self.registry._conn.execute("SELECT DISTINCT module FROM failure_codes")}, set(range(1, 18)))

    def test_failure_events_are_append_only_and_count_recurrence_across_retest(self):
        run = self._run()
        for _ in range(2):
            self.registry.record_result(run_id=run, test_id="PA03_TRANSPORT", layer="L2_INTEGRATION",
                status="FAIL", simulated=False, commit_version="a" * 40, failure_code="PA-03-TRANSPORT_CLOSED",
                exit_code=1, stderr_redacted="Transport closed")
        rows = self.registry.failure_distribution()
        self.assertEqual(rows, [{"code": "PA-03-TRANSPORT_CLOSED", "module": 3, "severity": "high", "events": 2, "recurrences": 2}])
        with self.assertRaisesRegex(Exception, "append-only"):
            self.registry._conn.execute("UPDATE failure_events SET note_redacted=''")
        with self.assertRaisesRegex(Exception, "append-only"):
            self.registry._conn.execute("DELETE FROM failure_events")

    def test_failed_result_preserves_and_hashes_its_evidence_file(self):
        run=self._run();path=self.root/"failure.json";path.write_text('{"failure":"observed"}',encoding="utf-8")
        digest=sha256_file(path)
        self.registry.record_result(run_id=run,test_id="PA03_TRANSPORT",layer="L2_INTEGRATION",status="FAIL",
            simulated=False,commit_version="a"*40,failure_code="PA-03-HEALTH_TIMEOUT",exit_code=1,
            evidence_path=str(path),evidence_sha256=digest,details_redacted="health timeout")
        row=self.registry._conn.execute("SELECT evidence_path,evidence_sha256 FROM test_results WHERE run_id=?",(run,)).fetchone()
        self.assertEqual(row["evidence_path"],str(path.resolve()))
        self.assertEqual(row["evidence_sha256"],digest)

    def test_nonpass_status_and_failure_code_invariants(self):
        run = self._run()
        with self.assertRaisesRegex(ValueError, "failure code"):
            self.registry.record_result(run_id=run, test_id="PA03_TRANSPORT", layer="L2_INTEGRATION",
                status="BLOCKED", simulated=False, commit_version="a" * 40)
        with self.assertRaisesRegex(ValueError, "PASS cannot"):
            self.registry.record_result(run_id=run, test_id="PA03_TRANSPORT", layer="L2_INTEGRATION",
                status="PASS", simulated=False, commit_version="a" * 40, failure_code="PA-03-TRANSPORT_CLOSED")
        with self.assertRaisesRegex(ValueError, "invalid status"):
            self.registry.record_result(run_id=run, test_id="PA03_TRANSPORT", layer="L2_INTEGRATION",
                status="SKIP", simulated=False, commit_version="a" * 40)

    def test_pass_cannot_be_recorded_from_status_claim_without_evidence(self):
        run = self._run()
        with self.assertRaisesRegex(ValueError, "unique evidence file"):
            self.registry.record_result(run_id=run, test_id="PA17_EVIDENCE", layer="L1_SOURCE",
                status="PASS", simulated=False, commit_version="a" * 40, exit_code=0,
                artifact_sha256="b" * 64, assertions={"test_assertion": True})

    def test_pass_rejects_nonzero_exit_missing_assertions_and_wrong_commit(self):
        run = self._run()
        fields, path, _ = self._pass_case(run)
        fields["exit_code"] = 2
        with self.assertRaisesRegex(ValueError, "zero exit code"):
            self.registry.record_result(run_id=run, test_id="PA17_EVIDENCE", layer="L1_SOURCE",
                status="PASS", commit_version="a" * 40, **fields)
        fields, _, _ = self._pass_case(run)
        fields["assertions"] = {}
        with self.assertRaisesRegex(ValueError, "all-true applicable assertions"):
            self.registry.record_result(run_id=run, test_id="PA17_EVIDENCE", layer="L1_SOURCE",
                status="PASS", commit_version="a" * 40, **fields)
        fields, _, _ = self._pass_case(run)
        with self.assertRaisesRegex(ValueError, "does not match run commit"):
            self.registry.record_result(run_id=run, test_id="PA17_EVIDENCE", layer="L1_SOURCE",
                status="PASS", commit_version="c" * 40, **fields)
        self.assertTrue(path.is_file())

    def test_simulated_result_cannot_promote_to_pass(self):
        run = self._run()
        fields, _, _ = self._pass_case(run, simulated=True)
        with self.assertRaisesRegex(ValueError, "simulated evidence"):
            self.registry.record_result(run_id=run, test_id="PA17_EVIDENCE", layer="L1_SOURCE",
                status="PASS", commit_version="a" * 40, **fields)

    def test_tampered_or_missing_evidence_and_artifacts_are_rejected(self):
        run = self._run()
        fields, evidence, _ = self._pass_case(run)
        evidence.write_text("{}", encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "SHA-256 mismatch"):
            self.registry.record_result(run_id=run, test_id="PA17_EVIDENCE", layer="L1_SOURCE",
                status="PASS", commit_version="a" * 40, **fields)
        fields, evidence, manifest = self._pass_case(run)
        Path(manifest["artifact_path"]).write_bytes(b"tampered")
        new_hash = sha256_file(evidence)
        fields["evidence_sha256"] = new_hash
        with self.assertRaisesRegex(ValueError, "artifact is missing or its SHA-256 does not match"):
            self.registry.record_result(run_id=run, test_id="PA17_EVIDENCE", layer="L1_SOURCE",
                status="PASS", commit_version="a" * 40, **fields)

    def test_l3_l4_require_actual_exe_reviewer_and_all_applicable_assertions(self):
        run = self._run()
        for layer in ("L3_EXE", "L4_DESKTOP"):
            fields, _, _ = self._pass_case(run, "PA02_WINDOWS", layer)
            self.registry.record_result(run_id=run, test_id="PA02_WINDOWS", layer=layer,
                status="PASS", commit_version="a" * 40, **fields)
        incomplete = {"success_57_of_60": True}
        fields, _, _ = self._pass_case(run, "PA02_WINDOWS", "L4_DESKTOP", assertions=incomplete)
        with self.assertRaisesRegex(ValueError, "missing applicable V1.1 assertions"):
            self.registry.record_result(run_id=run, test_id="PA02_WINDOWS", layer="L4_DESKTOP",
                status="PASS", commit_version="a" * 40, **fields)
        fields, _, _ = self._pass_case(run, "PA02_WINDOWS", "L4_DESKTOP", human=False)
        with self.assertRaisesRegex(ValueError, "human adjudication"):
            self.registry.record_result(run_id=run, test_id="PA02_WINDOWS", layer="L4_DESKTOP",
                status="PASS", commit_version="a" * 40, **fields)
        fields, _, _ = self._pass_case(run,"PA02_WINDOWS","L4_DESKTOP")
        Path(fields["exe_path"]).write_bytes(b"not a pe executable")
        fields["exe_sha256"]=sha256_file(fields["exe_path"])
        evidence=json.loads(Path(fields["evidence_path"]).read_text(encoding="utf-8"));evidence["exe_sha256"]=fields["exe_sha256"]
        Path(fields["evidence_path"]).write_text(json.dumps(evidence),encoding="utf-8")
        fields["evidence_sha256"]=sha256_file(fields["evidence_path"])
        with self.assertRaisesRegex(ValueError,"valid PE executable"):
            self.registry.record_result(run_id=run,test_id="PA02_WINDOWS",layer="L4_DESKTOP",
                status="PASS",commit_version="a"*40,**fields)

    def test_duplicate_report_path_and_overwrite_are_rejected(self):
        run = self._run()
        fields, evidence, manifest = self._pass_case(run)
        self.registry.record_result(run_id=run, test_id="PA17_EVIDENCE", layer="L1_SOURCE",
            status="PASS", commit_version="a" * 40, **fields)
        with self.assertRaises(sqlite3.IntegrityError):
            self.registry.record_result(run_id=run, test_id="PA17_EVIDENCE", layer="L1_SOURCE",
                status="PASS", commit_version="a" * 40, **fields)
        before = evidence.read_bytes()
        with self.assertRaises(FileExistsError):
            write_unique_evidence(evidence, manifest)
        self.assertEqual(evidence.read_bytes(), before)

    def test_evidence_hash_is_rechecked_when_evaluating_release_gate(self):
        run = self._run()
        fields, evidence, _ = self._pass_case(run, "PA17_EVIDENCE", "L4_DESKTOP")
        self.registry.record_result(run_id=run, test_id="PA17_EVIDENCE", layer="L4_DESKTOP",
            status="PASS", commit_version="a" * 40, **fields)
        evidence.write_text("tampered", encoding="utf-8")
        gate = self.registry.evaluate_release_gate()
        self.assertFalse(gate["release_ready"])
        self.assertTrue(any(row["test_id"] == "PA17_EVIDENCE" and "evidence invalid" in row["reason"] for row in gate["missing_or_invalid"]))

    def test_release_gate_requires_all_17_formal_results_and_no_open_p0(self):
        gate = self.registry.evaluate_release_gate()
        self.assertFalse(gate["release_ready"])
        self.assertEqual(gate["formal_tests_required"], 17)
        self.assertEqual(gate["formal_tests_passed"], 0)
        self.assertEqual(len(gate["missing_or_invalid"]), 17)
        self.registry.add_release_blocker("P0-TEST", "test blocker")
        gate = self.registry.evaluate_release_gate()
        self.assertEqual(gate["open_p0_blockers"], [{"blocker_id": "P0-TEST", "description": "test blocker"}])
        with self.assertRaisesRegex(Exception, "append-only"):
            self.registry._conn.execute("DELETE FROM release_blockers")
        with self.assertRaisesRegex(Exception, "append-only"):
            self.registry._conn.execute("DELETE FROM release_blocker_events")

    def test_results_runs_and_catalog_are_append_only_and_run_can_finish_once(self):
        run = self._run()
        fields, _, _ = self._pass_case(run)
        self.registry.record_result(run_id=run, test_id="PA17_EVIDENCE", layer="L1_SOURCE",
            status="PASS", commit_version="a" * 40, **fields)
        for sql in (
            "UPDATE test_results SET details_redacted='changed'",
            "DELETE FROM test_results",
            "UPDATE runs SET commit_sha='changed'",
            "DELETE FROM runs",
            "UPDATE acceptance_tests SET title='changed'",
            "DELETE FROM acceptance_tests",
            "UPDATE failure_codes SET description='changed'",
            "DELETE FROM failure_codes",
        ):
            with self.assertRaises(sqlite3.IntegrityError, msg=sql):
                self.registry._conn.execute(sql)
        self.registry.finish_run(run)
        with self.assertRaisesRegex(sqlite3.IntegrityError, "run history"):
            self.registry._conn.execute("UPDATE runs SET ended_at=ended_at+1")

    def test_release_blocker_resolution_is_an_append_only_reviewed_event(self):
        blocker_file = self.root / "resolution.json"
        manifest={"evidence_version":1,"blocker_id":"P0-X","status":"RESOLVED","reviewer_id":"reviewer",
                  "simulated":False,"exit_code":0,"assertions":{"resolution_verified":True}}
        write_unique_evidence(blocker_file,manifest)
        self.registry.add_release_blocker("P0-X", "test P0")
        with self.assertRaisesRegex(ValueError, "reviewer ID"):
            self.registry.resolve_release_blocker("P0-X", str(blocker_file), "")
        self.registry.resolve_release_blocker("P0-X", str(blocker_file), "reviewer")
        self.assertEqual(self.registry.evaluate_release_gate()["open_p0_blockers"], [])
        self.assertEqual(self.registry._conn.execute("SELECT COUNT(*) FROM release_blocker_events").fetchone()[0], 2)

    def test_release_blocker_rejects_arbitrary_file_as_resolution(self):
        self.registry.add_release_blocker("P0-X", "test P0")
        path=self.root/"not-resolution.json";path.write_text('{"verified":true}',encoding="utf-8")
        with self.assertRaisesRegex(ValueError,"incomplete or mismatched"):
            self.registry.resolve_release_blocker("P0-X",str(path),"reviewer")

    def test_old_v1_database_migrates_without_rewriting_legacy_results(self):
        self.registry.close()
        old_db = self.root / "v1.sqlite3"
        connection = sqlite3.connect(old_db)
        sql = Path(__file__).resolve().parents[1] / "app" / "migrations" / "001_acceptance_registry.sql"
        connection.executescript(sql.read_text(encoding="utf-8"))
        connection.execute("INSERT INTO acceptance_tests VALUES(?,?,?,?,?,?,?,?)",
            (TESTS[16][0],17,*TESTS[16][1:],"STD V1.1"))
        # Seed the remaining catalog rows directly as a real v1 installation did.
        for index,item in enumerate(TESTS[:16],1):
            connection.execute("INSERT INTO acceptance_tests VALUES(?,?,?,?,?,?,?,?)",(item[0],index,*item[1:],"STD V1.1"))
        for code,(module,severity,description) in FAILURE_CODES.items():
            connection.execute("INSERT INTO failure_codes VALUES(?,?,?,?)",(code,module,severity,description))
        connection.execute("INSERT INTO runs VALUES(?,?,?,?,?,?)",("legacy-run","a"*40,1.0,None,"{}","old"))
        connection.execute("INSERT INTO test_results(run_id,test_id,layer,status,simulated,details_redacted) VALUES(?,?,?,?,?,?)",
            ("legacy-run","PA17_EVIDENCE","L4_DESKTOP","PASS",0,"legacy unverified self-asserted PASS"))
        connection.commit(); connection.close()
        self.registry = AcceptanceRegistry(old_db)
        self.assertEqual(self.registry._conn.execute("PRAGMA user_version").fetchone()[0],SCHEMA_VERSION)
        self.assertEqual(self.registry._conn.execute("SELECT COUNT(*) FROM test_results WHERE run_id='legacy-run'").fetchone()[0],1)
        gate = self.registry.evaluate_release_gate()
        self.assertFalse(gate["release_ready"])
        self.assertTrue(any(row["test_id"]=="PA17_EVIDENCE" for row in gate["missing_or_invalid"]))

    def test_run_ids_are_unique_migration_idempotent_and_failure_catalog_additive(self):
        first = self._run()
        second = self._run()
        self.assertNotEqual(first, second)
        old_db = self.root / "additive-v1.sqlite3"
        connection=sqlite3.connect(old_db)
        sql=Path(__file__).resolve().parents[1]/"app"/"migrations"/"001_acceptance_registry.sql"
        connection.executescript(sql.read_text(encoding="utf-8")); connection.close()
        old=AcceptanceRegistry(old_db)
        self.assertEqual(old._conn.execute("PRAGMA user_version").fetchone()[0],SCHEMA_VERSION)
        old.migrate()
        self.assertEqual(old._conn.execute("SELECT COUNT(*) FROM acceptance_tests").fetchone()[0],17)
        old.close()

    def test_existing_evidence_run_id_can_be_registered_once_without_reuse(self):
        supplied="PA010-LIVE-20261201T123456Z-abcdef1234"
        run=self.registry.start_run("a"*40,{},"captured-evidence/1",run_id=supplied)
        self.assertEqual(run,supplied)
        with self.assertRaises(sqlite3.IntegrityError):
            self.registry.start_run("a"*40,{},"captured-evidence/1",run_id=supplied)
        with self.assertRaisesRegex(ValueError,"invalid format"):
            self.registry.start_run("a"*40,{},"captured-evidence/1",run_id="not-a-pa010-id")


if __name__ == "__main__":
    unittest.main()
