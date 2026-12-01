import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app"))
from acceptance_registry import AcceptanceRegistry, FAILURE_CODES, LAYERS, STATUSES, TESTS


class AcceptanceRegistryTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.registry = AcceptanceRegistry(Path(self.tmp.name) / "acceptance.sqlite3")

    def tearDown(self):
        self.registry.close()
        self.tmp.cleanup()

    def test_catalog_has_all_17_modules_and_each_has_binary_machine_and_human_checks(self):
        rows = self.registry._conn.execute("SELECT * FROM acceptance_tests ORDER BY module").fetchall()
        self.assertEqual(len(TESTS), 17)
        self.assertEqual([row["module"] for row in rows], list(range(1, 18)))
        for row in rows:
            self.assertTrue(row["preconditions"].strip())
            self.assertTrue(row["procedure"].strip())
            self.assertTrue(row["machine_assertions"].strip())
            self.assertTrue(row["human_decision"].strip())
            self.assertEqual(row["standard_version"], "STD V1.1")
        self.assertTrue(all(code.startswith(f"PA-{module:02d}-") for code, (module, _, _) in FAILURE_CODES.items()))
        self.assertIn("PA-17-TEST_HARNESS_ERROR", FAILURE_CODES)
        self.assertIn("PA-10-OUTPUT_TRUNCATED", FAILURE_CODES)
        self.assertEqual({row["module"] for row in self.registry._conn.execute("SELECT DISTINCT module FROM failure_codes")}, set(range(1, 18)))

    def test_failure_events_are_append_only_and_count_recurrence_across_retest(self):
        run = self.registry.start_run("abc123", {"os": "test"}, "registry-tests/1")
        for _ in range(2):
            self.registry.record_result(run_id=run, test_id="PA03_TRANSPORT", layer="L2_INTEGRATION",
                status="FAIL", simulated=False, commit_version="abc123", failure_code="PA-03-TRANSPORT_CLOSED",
                exit_code=1, stderr_redacted="Transport closed")
        rows = self.registry.failure_distribution()
        self.assertEqual(rows, [{"code": "PA-03-TRANSPORT_CLOSED", "module": 3, "severity": "high", "events": 2, "recurrences": 2}])
        with self.assertRaisesRegex(Exception, "append-only"):
            self.registry._conn.execute("UPDATE failure_events SET note_redacted=''")
        with self.assertRaisesRegex(Exception, "append-only"):
            self.registry._conn.execute("DELETE FROM failure_events")

    def test_non_pass_status_and_pass_cannot_be_promoted_or_misclassified(self):
        run = self.registry.start_run("abc123", {}, "registry-tests/1")
        with self.assertRaisesRegex(ValueError, "failure code"):
            self.registry.record_result(run_id=run, test_id="PA03_TRANSPORT", layer="L2_INTEGRATION",
                status="BLOCKED", simulated=False, commit_version="abc123")
        with self.assertRaisesRegex(ValueError, "PASS cannot"):
            self.registry.record_result(run_id=run, test_id="PA03_TRANSPORT", layer="L2_INTEGRATION",
                status="PASS", simulated=False, commit_version="abc123", failure_code="PA-03-TRANSPORT_CLOSED")
        with self.assertRaisesRegex(ValueError, "invalid status"):
            self.registry.record_result(run_id=run, test_id="PA03_TRANSPORT", layer="L2_INTEGRATION",
                status="SKIP", simulated=False, commit_version="abc123")

    def test_results_preserve_layer_simulated_and_never_count_nonpass_as_pass(self):
        run = self.registry.start_run("abc123", {"driver": "unknown"}, "registry-tests/1")
        self.registry.record_result(run_id=run, test_id="PA03_TRANSPORT", layer="L4_DESKTOP", status="BLOCKED",
            simulated=False, commit_version="abc123", failure_code="PA-03-TRANSPORT_CLOSED", details_redacted="external control endpoint unavailable")
        self.registry.record_result(run_id=run, test_id="PA17_EVIDENCE", layer="L1_SOURCE", status="PASS",
            simulated=False, commit_version="abc123", exit_code=0)
        self.assertEqual(self.registry.result_counts(run), {"BLOCKED": 1, "FAIL": 0, "NOT_RUN": 0, "PASS": 1, "UNVERIFIED": 0})
        row = self.registry._conn.execute("SELECT * FROM test_results WHERE run_id=? AND test_id='PA03_TRANSPORT'", (run,)).fetchone()
        self.assertEqual((row["layer"], row["simulated"], row["status"]), ("L4_DESKTOP", 0, "BLOCKED"))

    def test_run_ids_are_unique_and_migration_is_idempotent(self):
        first = self.registry.start_run("abc123", {}, "registry-tests/1")
        second = self.registry.start_run("abc123", {}, "registry-tests/1")
        self.assertNotEqual(first, second)
        self.registry._conn.execute("DELETE FROM failure_codes WHERE code='PA-10-OUTPUT_TRUNCATED'")
        self.registry.migrate()
        self.assertEqual(self.registry._conn.execute("SELECT COUNT(*) FROM acceptance_tests").fetchone()[0], 17)
        self.assertEqual(self.registry._conn.execute("SELECT COUNT(*) FROM failure_codes WHERE code='PA-10-OUTPUT_TRUNCATED'").fetchone()[0], 1)


if __name__ == "__main__":
    unittest.main()
