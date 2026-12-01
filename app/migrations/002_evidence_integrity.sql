BEGIN IMMEDIATE;
ALTER TABLE test_results ADD COLUMN evidence_path TEXT;
ALTER TABLE test_results ADD COLUMN evidence_sha256 TEXT;
ALTER TABLE test_results ADD COLUMN assertions_json TEXT NOT NULL DEFAULT '{}';
ALTER TABLE test_results ADD COLUMN reviewer_id TEXT;
CREATE UNIQUE INDEX test_results_evidence_path_unique ON test_results(evidence_path) WHERE evidence_path IS NOT NULL;

CREATE TRIGGER test_results_no_update BEFORE UPDATE ON test_results BEGIN SELECT RAISE(ABORT,'test results are append-only'); END;
CREATE TRIGGER test_results_no_delete BEFORE DELETE ON test_results BEGIN SELECT RAISE(ABORT,'test results are append-only'); END;
CREATE TRIGGER runs_no_delete BEFORE DELETE ON runs BEGIN SELECT RAISE(ABORT,'run history is append-only'); END;
CREATE TRIGGER runs_only_finish_once BEFORE UPDATE ON runs
WHEN OLD.ended_at IS NOT NULL
  OR NEW.run_id IS NOT OLD.run_id
  OR NEW.commit_sha IS NOT OLD.commit_sha
  OR NEW.started_at IS NOT OLD.started_at
  OR NEW.environment_json IS NOT OLD.environment_json
  OR NEW.script_version IS NOT OLD.script_version
  OR NEW.ended_at IS NULL
BEGIN SELECT RAISE(ABORT,'run history is immutable except one-time finish'); END;
CREATE TRIGGER acceptance_tests_no_update BEFORE UPDATE ON acceptance_tests BEGIN SELECT RAISE(ABORT,'acceptance catalog is append-only'); END;
CREATE TRIGGER acceptance_tests_no_delete BEFORE DELETE ON acceptance_tests BEGIN SELECT RAISE(ABORT,'acceptance catalog is append-only'); END;
CREATE TRIGGER failure_codes_no_update BEFORE UPDATE ON failure_codes BEGIN SELECT RAISE(ABORT,'failure-code catalog is append-only'); END;
CREATE TRIGGER failure_codes_no_delete BEFORE DELETE ON failure_codes BEGIN SELECT RAISE(ABORT,'failure-code catalog is append-only'); END;

CREATE TABLE release_blockers(
  blocker_id TEXT PRIMARY KEY,
  description TEXT NOT NULL,
  priority TEXT NOT NULL CHECK(priority IN ('P0','P1')),
  created_at REAL NOT NULL
);
CREATE TABLE release_blocker_events(
  event_id INTEGER PRIMARY KEY,
  blocker_id TEXT NOT NULL REFERENCES release_blockers(blocker_id),
  status TEXT NOT NULL CHECK(status IN ('OPEN','RESOLVED')),
  occurred_at REAL NOT NULL,
  evidence_path TEXT,
  evidence_sha256 TEXT,
  reviewer_id TEXT,
  CHECK((status='OPEN' AND evidence_path IS NULL AND evidence_sha256 IS NULL AND reviewer_id IS NULL) OR
        (status='RESOLVED' AND evidence_path IS NOT NULL AND evidence_sha256 IS NOT NULL AND reviewer_id IS NOT NULL))
);
CREATE INDEX release_blocker_events_latest ON release_blocker_events(blocker_id,event_id DESC);
CREATE TRIGGER release_blockers_no_update BEFORE UPDATE ON release_blockers BEGIN SELECT RAISE(ABORT,'release blocker history is append-only'); END;
CREATE TRIGGER release_blockers_no_delete BEFORE DELETE ON release_blockers BEGIN SELECT RAISE(ABORT,'release blocker history is append-only'); END;
CREATE TRIGGER release_blocker_events_no_update BEFORE UPDATE ON release_blocker_events BEGIN SELECT RAISE(ABORT,'release blocker events are append-only'); END;
CREATE TRIGGER release_blocker_events_no_delete BEFORE DELETE ON release_blocker_events BEGIN SELECT RAISE(ABORT,'release blocker events are append-only'); END;

PRAGMA user_version=2;
COMMIT;
