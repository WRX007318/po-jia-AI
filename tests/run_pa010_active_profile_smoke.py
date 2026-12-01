"""Diverse fixed-set L2 inference probe for the already-active local model.

Uses per-response llama.cpp timings and the cross-process PoJia inference lease;
it never derives performance from shared cumulative /metrics counters and never
starts/stops/reconfigures the model service.
"""
from __future__ import annotations

import argparse
import ast
import datetime as dt
import json
import os
import platform
import re
import subprocess
import sys
import time
import urllib.request
import uuid
from pathlib import Path

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/"app"))
from acceptance_registry import sha256_file,write_unique_evidence
from bootstrap import FILES,MODEL_DIR,DEFAULT_MODEL,VISION_PROJECTOR,check_model_dir
from inference_lock import InferenceLease
from runtime import Runtime
from pa010_evidence_policy import formal_probe_status


def gpu_snapshot():
    try:
        return subprocess.check_output(["nvidia-smi","--query-gpu=name,driver_version,memory.total,memory.used,memory.free,utilization.gpu","--format=csv,noheader"],
            text=True,encoding="utf-8",timeout=6).strip()
    except Exception as exc:
        return f"unavailable:{type(exc).__name__}"


def free_vram_mib(snapshot):
    try:return int(re.sub(r"\D", "", snapshot.split(",")[4]))
    except (IndexError,ValueError,AttributeError):return None


def wait_slot_idle(base,timeout=20):
    deadline=time.monotonic()+timeout
    while time.monotonic()<deadline:
        with urllib.request.urlopen(base+"/slots",timeout=3) as response:slots=json.load(response)
        if slots and not any(slot.get("is_processing") for slot in slots):return True
        time.sleep(.1)
    return False


def validate(case,answer):
    rule=case["validator"]
    if rule=="exact_integer":return bool(re.fullmatch(r"\s*"+re.escape(case["expected"])+r"\s*[。.]?\s*",answer))
    if rule=="contains":return case["expected"] in answer
    if rule=="cjk_minimum":return sum("\u3400"<=char<="\u9fff" for char in answer)>=case["expected"]
    if rule=="python_function_signature":
        source=re.sub(r"^```(?:python)?\s*|\s*```$","",answer.strip(),flags=re.IGNORECASE)
        try:tree=ast.parse(source)
        except SyntaxError:return False
        functions=[node for node in tree.body if isinstance(node,(ast.FunctionDef,ast.AsyncFunctionDef))]
        if len(functions)!=1:return False
        fn=functions[0]
        return fn.name==case["expected"]["name"] and [arg.arg for arg in fn.args.args]==case["expected"]["args"]
    if rule=="json_schema":
        try:value=json.loads(answer)
        except (ValueError,TypeError):return False
        return (isinstance(value,dict) and set(value)=={"valid","count","labels"}
            and value["valid"] is True and type(value["count"]) is int and value["count"]==2
            and value["labels"]==["甲","乙"])
    raise ValueError("unknown validator: "+str(rule))


def request_case(runtime,case,timeout=240):
    body={"model":"local","messages":case["messages"],"temperature":0.2,"max_tokens":case["max_tokens"],"stream":False,
          "thinking_budget_tokens":64,"chat_template_kwargs":{"reasoning_effort":"none"}}
    if case.get("validator")=="json_schema":
        body["response_format"]={"type":"json_schema","json_schema":{"name":"pa010_fixed_case","schema":case["schema"],"strict":True}}
    req=urllib.request.Request(runtime.base+"/v1/chat/completions",json.dumps(body,ensure_ascii=False).encode("utf-8"),{"Content-Type":"application/json"})
    lease=InferenceLease(runtime.root/"data"/"inference.lock")
    started=time.perf_counter()
    if not lease.acquire(timeout=timeout):
        return {"finish_reason":"cancelled_before_start","error":"shared inference lease unavailable","wall_seconds":round(time.perf_counter()-started,3),"passed":False}
    try:
        if not wait_slot_idle(runtime.base):
            return {"finish_reason":"slot_not_idle","error":"local model slot did not become idle after acquiring shared lease","wall_seconds":round(time.perf_counter()-started,3),"passed":False}
        request_at=time.perf_counter()
        try:
            with urllib.request.urlopen(req,timeout=timeout) as response:payload=json.load(response)
        except Exception as exc:
            return {"finish_reason":"request_error","error_type":type(exc).__name__,"error":str(exc)[:500],"wall_seconds":round(time.perf_counter()-started,3),"passed":False}
        wall=time.perf_counter()-started
        choice=(payload.get("choices") or [{}])[0]
        answer=(choice.get("message") or {}).get("content") or ""
        finish=choice.get("finish_reason")
        try:quality_pass=finish=="stop" and validate(case,answer)
        except Exception:quality_pass=False
        timings=payload.get("timings") or {}
        timing_valid=(isinstance(timings.get("predicted_n"),int) and timings.get("predicted_n",0)>0
            and isinstance(timings.get("predicted_ms"),(int,float)) and timings.get("predicted_ms",0)>0
            and isinstance(timings.get("predicted_per_second"),(int,float)) and timings.get("predicted_per_second",0)>0)
        return {"finish_reason":finish,"answer":answer,"answer_chars":len(answer),
            "wall_seconds":round(wall,3),"request_to_response_seconds":round(time.perf_counter()-request_at,3),
            "prompt_tokens":timings.get("prompt_n"),"prompt_seconds":round(float(timings.get("prompt_ms",0))/1000,4) if timings.get("prompt_ms") is not None else None,
            "generated_tokens":timings.get("predicted_n"),"generation_seconds":round(float(timings.get("predicted_ms",0))/1000,4) if timings.get("predicted_ms") is not None else None,
            "tokens_per_second":timings.get("predicted_per_second"),"timing_valid":timing_valid,
            "quality_pass":bool(quality_pass),"usage":payload.get("usage"),"passed":bool(quality_pass and timing_valid)}
    finally:
        lease.release()


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument("--output",required=True,type=Path)
    parser.add_argument("--dataset",type=Path,default=ROOT/"tests"/"fixtures"/"pa010-performance-prompts-v1.json")
    parser.add_argument("--repetitions",type=int,default=1,choices=range(1,6))
    parser.add_argument("--case-id",help="run one fixed dataset case as a diagnostic, not as full dataset evidence")
    parser.add_argument("--max-tokens-override",type=int,help="bounded negative-boundary probe; retained as a separate run")
    args=parser.parse_args()
    if args.output.exists():parser.error("refusing to overwrite existing evidence output")
    dataset=json.loads(args.dataset.read_text(encoding="utf-8"))
    cases=dataset["cases"]
    if args.case_id:
        cases=[case for case in cases if case["id"]==args.case_id]
        if not cases:parser.error("case ID is not present in the fixed dataset")
    if args.max_tokens_override is not None:
        if not 1<=args.max_tokens_override<=4096:parser.error("max token override must be 1..4096")
        cases=[{**case,"max_tokens":args.max_tokens_override} for case in cases]
    home=Path(os.environ.get("POJIA_HOME",r"D:\PoJiaAI"));runtime=Runtime(home,MODEL_DIR)
    run_id="PA010-LIVE-"+dt.datetime.now(dt.timezone.utc).strftime("%Y%m%dT%H%M%SZ")+"-"+uuid.uuid4().hex[:10]
    begin=dt.datetime.now(dt.timezone.utc).isoformat()
    report={"evidence_version":1,"run_id":run_id,"test_id":"PA10_PERFORMANCE","layer":"L2_INTEGRATION","simulated":False,
      "dataset_id":dataset["dataset_id"],"dataset_sha256":sha256_file(args.dataset),"repetitions":args.repetitions,
      "selected_case_ids":[case["id"] for case in cases],"max_tokens_override":args.max_tokens_override,
      "diagnostic_only":True,"scope":"L2_PROBE_ONLY","formal_module_pass_eligible":False,
      "python":platform.python_version(),"os":platform.platform(),"source_commit":"","commit_sha":"",
      "artifact_path":str(Path(__file__).resolve()),"artifact_sha256":sha256_file(Path(__file__)),
      "gpu_before":gpu_snapshot(),"model_identity":{},"results":[],"status":"FAIL","failure_codes":[],
      "exit_code":1,"started_at_utc":begin}
    report["gpu_free_before_mib"]=free_vram_mib(report["gpu_before"])
    git=subprocess.run(["git","-c",f"safe.directory={ROOT.as_posix()}","rev-parse","HEAD"],cwd=ROOT,text=True,capture_output=True,check=False)
    report["source_commit"]=git.stdout.strip() if git.returncode==0 else None
    report["commit_sha"]=report["source_commit"]
    try:
        model_ok=check_model_dir(DEFAULT_MODEL)
        if not model_ok:raise RuntimeError("expected IQ2_M or vision projector files are missing")
        props_url=runtime.base+"/props"
        with urllib.request.urlopen(props_url,timeout=3) as response:props=json.load(response)
        detail=runtime.actual_service_details(props)
        model_path=Path(props.get("model_path","")).resolve()
        expected_model=(MODEL_DIR/DEFAULT_MODEL).resolve()
        expected_model_digest=FILES[DEFAULT_MODEL][1]
        expected_mmproj_digest=FILES[VISION_PROJECTOR][1]
        # check_model_dir streamed over both complete local weights and compared
        # them with these pinned content SHA-256 values; do not hash 9GB twice.
        model_digest=expected_model_digest
        mmproj_digest=expected_mmproj_digest
        profile={"verified":detail.get("verified"),"pid":detail.get("pid"),"executable":detail.get("executable"),
          "backend":detail.get("backend"),"model_path":str(model_path),"model_sha256":model_digest,
          "expected_model_sha256":expected_model_digest,"model_sha_matches":model_digest==expected_model_digest,
          "model_ftype":detail.get("model_ftype"),"mmproj_path":str((MODEL_DIR/VISION_PROJECTOR).resolve()),
          "mmproj_sha256":mmproj_digest,"mmproj_sha_matches":mmproj_digest==expected_mmproj_digest,
          "context":detail.get("context"),"gpu_layers":detail.get("gpu_layers"),"cpu_moe":detail.get("cpu_moe"),
          "threads":detail.get("threads"),"reasoning":detail.get("reasoning"),"reasoning_budget":detail.get("reasoning_budget"),
          "nvidia_smi":report["gpu_before"]}
        report["model_identity"]=profile
        if (model_path!=expected_model or not detail.get("verified") or detail.get("backend")!="CUDA"
            or detail.get("context")!=4096 or detail.get("gpu_layers")!="99" or detail.get("cpu_moe")!="0"
            or detail.get("threads")!="4" or detail.get("reasoning")!="off"
            or detail.get("reasoning_budget")!="64"
            or model_digest!=expected_model_digest or mmproj_digest!=expected_mmproj_digest):
            raise RuntimeError("active service model/quantization/backend/parameters or pinned SHA do not match the expected profile")
        for repetition in range(1,args.repetitions+1):
            for case in cases:
                row={"repetition":repetition,"case_id":case["id"],"kind":case["kind"],"validator":case["validator"],"timeout_seconds":240}
                if case["kind"]=="long_text" and (report["gpu_free_before_mib"] is None or report["gpu_free_before_mib"]<1536):
                    row.update({"passed":False,"status":"BLOCKED","blocked_reason":"free GPU memory below 1536 MiB safety reserve",
                                "failure_code":"PA-09-RESOURCE_UNATTRIBUTED"})
                    report["results"].append(row)
                    if row["failure_code"] not in report["failure_codes"]:report["failure_codes"].append(row["failure_code"])
                    print(json.dumps({"run_id":run_id,"case":row["case_id"],"repetition":repetition,"status":"BLOCKED","failure_code":row["failure_code"]},ensure_ascii=False),flush=True)
                    continue
                started=time.perf_counter()
                try:
                    row.update(request_case(runtime,case))
                    if row.get("finish_reason")=="length":row["failure_code"]="PA-10-OUTPUT_TRUNCATED"
                    elif row.get("error"):row["failure_code"]="PA-10-JSON_TIMEOUT"
                    elif not row.get("timing_valid"):row["failure_code"]="PA-10-TIMING_UNATTRIBUTED"
                    elif not row.get("passed"):
                        if case["kind"]=="structured_json":row["failure_code"]="PA-06-SCHEMA_INVALID"
                        elif case["kind"]=="short_answer":row["failure_code"]="PA-10-SHORT_ANSWER_INCORRECT"
                        elif case["kind"]=="long_text":row["failure_code"]="PA-10-LONG_TEXT_INCOMPLETE"
                        else:row["failure_code"]="PA-04-TEST_FAILURE"
                except Exception as exc:
                    row.update({"passed":False,"error_type":type(exc).__name__,"error":str(exc)[:500],"wall_seconds":round(time.perf_counter()-started,3),"failure_code":"PA-10-OUTPUT_TRUNCATED" if "length" in str(exc).lower() else "PA-10-JSON_TIMEOUT"})
                row["status"]="PASS" if row.get("passed") else "FAIL"
                report["results"].append(row)
                if row.get("failure_code") and row["failure_code"] not in report["failure_codes"]:report["failure_codes"].append(row["failure_code"])
                print(json.dumps({"run_id":run_id,"case":row["case_id"],"repetition":repetition,"passed":row.get("passed"),
                                  "finish_reason":row.get("finish_reason"),"tokens_per_second":row.get("tokens_per_second"),"failure_code":row.get("failure_code")},ensure_ascii=False),flush=True)
        all_cases=len(report["results"])==len(cases)*args.repetitions
        has_failures=any(r.get("status")=="FAIL" for r in report["results"])
        has_blockers=any(r.get("status")=="BLOCKED" for r in report["results"])
        report["sample_status"]="FAIL" if has_failures or not all_cases else ("BLOCKED" if has_blockers else "PASS")
        # This runner exercises one active runtime profile only; it never runs
        # the 8-cell x 5-trial V1.1 matrix or the 30-case human-scored set.
        # Therefore a clean diagnostic sample cannot be published as PA10 PASS.
        report["status"]=formal_probe_status(report["sample_status"])
        report["formal_module_pass_eligible"]=False
        if report["status"]=="UNVERIFIED" and "PA-17-EVIDENCE_INVALID" not in report["failure_codes"]:
            report["failure_codes"].append("PA-17-EVIDENCE_INVALID")
        report["exit_code"]=0 if report["status"]=="PASS" else (2 if report["status"] in {"BLOCKED","UNVERIFIED"} else 1)
    except Exception as exc:
        report["failure_codes"].append("PA-07-MODEL_IDENTITY_MISMATCH" if "identity" in str(exc).lower() or "profile" in str(exc).lower() else "PA-10-TIMING_UNATTRIBUTED")
        report["stderr"]=f"{type(exc).__name__}: {exc}"
        report["exit_code"]=1
    finally:
        report["gpu_after"]=gpu_snapshot();report["ended_at_utc"]=dt.datetime.now(dt.timezone.utc).isoformat()
        report["passed_cases"]=sum(bool(r.get("passed")) for r in report["results"])
        report["total_cases"]=len(report["results"])
        report["assertions"]={"fixed_diverse_dataset_complete":report["total_cases"]==len(cases)*args.repetitions,
          "all_cases_completed_successfully":report["status"]=="PASS" and report["passed_cases"]==report["total_cases"],
          "integration_suite_complete":False,
          "model_identity_and_profile_verified":bool(report["model_identity"].get("verified") and report["model_identity"].get("model_sha_matches") and report["model_identity"].get("mmproj_sha_matches")),
          "per_response_timing_valid":bool(report["results"]) and all(row.get("timing_valid") is True for row in report["results"] if row.get("status")!="BLOCKED")}
        digest=write_unique_evidence(args.output,report)
    print(json.dumps({"run_id":run_id,"status":report["status"],"passed_cases":report["passed_cases"],"total_cases":report["total_cases"],
                      "failure_codes":report["failure_codes"],"evidence_sha256":digest,"output_path":str(args.output.resolve())},ensure_ascii=False))
    raise SystemExit(report["exit_code"])


if __name__=="__main__":main()
