BEGIN IMMEDIATE;
CREATE TABLE acceptance_tests(
  test_id TEXT PRIMARY KEY, module INTEGER NOT NULL UNIQUE CHECK(module BETWEEN 1 AND 17),
  title TEXT NOT NULL, preconditions TEXT NOT NULL, procedure TEXT NOT NULL,
  machine_assertions TEXT NOT NULL, human_decision TEXT NOT NULL, standard_version TEXT NOT NULL);
CREATE TABLE failure_codes(
  code TEXT PRIMARY KEY, module INTEGER NOT NULL, severity TEXT NOT NULL,
  description TEXT NOT NULL, FOREIGN KEY(module) REFERENCES acceptance_tests(module));
CREATE TABLE runs(
  run_id TEXT PRIMARY KEY, commit_sha TEXT NOT NULL, started_at REAL NOT NULL,
  ended_at REAL, environment_json TEXT NOT NULL, script_version TEXT NOT NULL);
CREATE TABLE test_results(
  result_id INTEGER PRIMARY KEY, run_id TEXT NOT NULL REFERENCES runs(run_id),
  test_id TEXT NOT NULL REFERENCES acceptance_tests(test_id), layer TEXT NOT NULL,
  status TEXT NOT NULL CHECK(status IN ('PASS','FAIL','BLOCKED','NOT_RUN','UNVERIFIED')),
  started_at REAL, ended_at REAL, exe_sha256 TEXT, stdout_redacted TEXT NOT NULL DEFAULT '',
  stderr_redacted TEXT NOT NULL DEFAULT '', exit_code INTEGER, artifact_sha256 TEXT,
  simulated INTEGER NOT NULL CHECK(simulated IN (0,1)), human_verdict TEXT,
  failure_code TEXT REFERENCES failure_codes(code), details_redacted TEXT NOT NULL DEFAULT '',
  CHECK(status!='PASS' OR failure_code IS NULL));
CREATE TABLE failure_events(
  event_id INTEGER PRIMARY KEY, run_id TEXT NOT NULL REFERENCES runs(run_id),
  result_id INTEGER NOT NULL REFERENCES test_results(result_id), code TEXT NOT NULL REFERENCES failure_codes(code),
  module INTEGER NOT NULL, severity TEXT NOT NULL, occurred_at REAL NOT NULL,
  software_version TEXT NOT NULL, recurrence_count INTEGER NOT NULL CHECK(recurrence_count>=1),
  status TEXT NOT NULL CHECK(status IN ('FAIL','BLOCKED','UNVERIFIED')),
  note_redacted TEXT NOT NULL DEFAULT '');
CREATE INDEX failure_events_module_time ON failure_events(module,occurred_at);
CREATE INDEX failure_events_code_time ON failure_events(code,occurred_at);
CREATE TRIGGER failure_events_no_update BEFORE UPDATE ON failure_events BEGIN SELECT RAISE(ABORT,'failure event history is append-only'); END;
CREATE TRIGGER failure_events_no_delete BEFORE DELETE ON failure_events BEGIN SELECT RAISE(ABORT,'failure event history is append-only'); END;
PRAGMA user_version=1;
COMMIT;
