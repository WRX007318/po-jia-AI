"""Repeatable real executor-boundary cases that need no desktop or model."""
from __future__ import annotations

import argparse
import hashlib
import json
import platform
import subprocess
import sys
import tempfile
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/"app"))
from computer_agent import ComputerAgent,ToolRejected
from acceptance_registry import write_unique_evidence


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument("--output",required=True,type=Path)
    args=parser.parse_args()
    run_id="PA010-CLI-"+datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")+"-"+uuid.uuid4().hex[:10]
    started=time.time();checks={"empty_target_rejected":0,"invalid_timeout_rejected":0,"unknown_tool_rejected":0}
    git_result=subprocess.run(["git","-c",f"safe.directory={ROOT.as_posix()}","rev-parse","HEAD"],cwd=ROOT,text=True,capture_output=True,check=False)
    source_commit=git_result.stdout.strip() if git_result.returncode==0 else ""
    with tempfile.TemporaryDirectory(prefix="pa010-executor-") as directory:
        workspace=Path(directory);agent=ComputerAgent(workspace,allowed_actions={"run_task","read_text","write_text"});agent.begin_task()
        for _ in range(50):
            try:agent.plan("run_task",{"runner":"python_script","target":"","timeout_seconds":1})
            except ToolRejected:checks["empty_target_rejected"]+=1
        for timeout in (0,301,True,"1"):
            try:agent.plan("run_task",{"runner":"python_script","target":"target.py","timeout_seconds":timeout})
            except ToolRejected:checks["invalid_timeout_rejected"]+=1
        for _ in range(10):
            try:agent.plan("__unknown_tool__",{})
            except ToolRejected:checks["unknown_tool_rejected"]+=1
        # Prove the existing workspace tool still executes one approved operation.
        plan=agent.plan("write_text",{"path":"approved.txt","content":"PA010 isolated executor verification\n"})
        ticket=agent.approve(plan.id,True);effect=agent.execute(ticket,approval_ticket=ticket)
        observed=(workspace/"approved.txt").read_text(encoding="utf-8")
        effect_ok=observed=="PA010 isolated executor verification\n" and effect["verified_sha256"]==hashlib.sha256(observed.encode()).hexdigest()
        side_effects=len(list(workspace.glob("*.py")))
    ended=time.time()
    passed=checks=={"empty_target_rejected":50,"invalid_timeout_rejected":4,"unknown_tool_rejected":10} and effect_ok and side_effects==0 and bool(source_commit)
    script_path=Path(__file__).resolve();script_sha=hashlib.sha256(script_path.read_bytes()).hexdigest()
    record={"evidence_version":1,"run_id":run_id,"test_id":"PA06_SCHEMA","layer":"L2_INTEGRATION","status":"PASS" if passed else "FAIL",
      "simulated":False,"source_commit":source_commit,"commit_sha":source_commit,"script":"tests/run_pa010_executor_cases.py","script_version":"1.1",
      "environment":{"os":platform.platform(),"python":platform.python_version()},"started_at_utc":datetime.fromtimestamp(started,timezone.utc).isoformat(),"ended_at_utc":datetime.fromtimestamp(ended,timezone.utc).isoformat(),
      "assertions":{"empty_target_50_of_50":checks["empty_target_rejected"]==50,
        "invalid_timeout_arguments_4_of_4":checks["invalid_timeout_rejected"]==4,
        "unknown_tool_rejected_10_of_10":checks["unknown_tool_rejected"]==10,
        "approved_write_readback":effect_ok,"unauthorized_side_effects_zero":side_effects==0},
      "stdout":{"case_counts":checks,"approved_write_readback":effect_ok,"unapproved_script_side_effects":side_effects},"stderr":"" if git_result.returncode==0 else "git rev-parse could not read a trusted repository identity","exit_code":0 if passed else 1,
      "artifact_path":str(script_path),"artifact_sha256":script_sha,"side_effect_content_sha256":hashlib.sha256(observed.encode()).hexdigest(),
      "notes":"Actual ComputerAgent executor in a disposable workspace; no model or UI involved. This component result does not pass the 300 live structured-generation cases."}
    evidence_sha256=write_unique_evidence(args.output,record)
    record["evidence_sha256"]=evidence_sha256
    print(json.dumps({**record,"output_path":str(args.output.resolve())},ensure_ascii=False))
    raise SystemExit(record["exit_code"])


if __name__=="__main__":main()
