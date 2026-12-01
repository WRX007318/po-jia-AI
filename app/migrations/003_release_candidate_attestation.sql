BEGIN IMMEDIATE;
ALTER TABLE test_results ADD COLUMN review_comment_id INTEGER;
CREATE INDEX test_results_candidate_lookup ON test_results(test_id,layer,result_id DESC);
PRAGMA user_version=3;
COMMIT;
