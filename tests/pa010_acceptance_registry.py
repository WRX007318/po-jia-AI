"""Reproducible read-only catalog and failure distribution CLI."""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app"))
from acceptance_registry import AcceptanceRegistry, FAILURE_CODES


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--db", required=True, help="SQLite registry path; schema is migrated on open")
    parser.add_argument("command", choices=("catalog", "failures", "results", "start-run", "record", "finish", "gate"))
    parser.add_argument("--run-id")
    parser.add_argument("--new-run-id",help="optional run ID already embedded in a captured evidence artifact")
    parser.add_argument("--commit")
    parser.add_argument("--candidate-commit",help="candidate source commit that every required L1/L2/formal result must bind")
    parser.add_argument("--candidate-exe-sha256",help="single PE SHA-256 required across all L3/L4 results")
    parser.add_argument("--script-version")
    parser.add_argument("--environment-json", default="{}")
    parser.add_argument("--result-json", help="JSON object with record_result keyword fields")
    args = parser.parse_args()
    registry = AcceptanceRegistry(args.db)
    try:
        if args.command == "catalog":
            rows = [dict(row) for row in registry._conn.execute("SELECT * FROM acceptance_tests ORDER BY module")]
            print(json.dumps({"test_count": len(rows), "tests": rows,
                              "failure_code_count": len(FAILURE_CODES),
                              "failure_codes": [{"code": code, "module": item[0], "severity": item[1], "description": item[2]} for code,item in sorted(FAILURE_CODES.items())]}, ensure_ascii=False, indent=2))
        elif args.command == "failures":
            print(json.dumps(registry.failure_distribution(), ensure_ascii=False, indent=2))
        elif args.command == "start-run":
            if not args.commit or not args.script_version: parser.error("start-run requires --commit and --script-version")
            print(registry.start_run(args.commit,json.loads(args.environment_json),args.script_version,args.new_run_id))
        elif args.command == "record":
            if not args.result_json: parser.error("record requires --result-json")
            data=json.loads(Path(args.result_json).read_text(encoding="utf-8"))
            result_id=registry.record_result(**data)
            print(json.dumps({"result_id":result_id,"failure_distribution":registry.failure_distribution()},ensure_ascii=False,indent=2))
        elif args.command == "finish":
            if not args.run_id: parser.error("finish requires --run-id")
            registry.finish_run(args.run_id)
            print(json.dumps({"run_id":args.run_id,"counts":registry.result_counts(args.run_id)},ensure_ascii=False,indent=2))
        elif args.command == "gate":
            print(json.dumps(registry.evaluate_release_gate(args.candidate_commit,args.candidate_exe_sha256),ensure_ascii=False,indent=2))
        else:
            if not args.run_id:
                parser.error("results requires --run-id")
            print(json.dumps(registry.result_counts(args.run_id), ensure_ascii=False, indent=2))
    finally:
        registry.close()


if __name__ == "__main__":
    main()
