"""Read-only local service heartbeat; never starts or stops a process.

This monitors PoJiaAI's loopback llama-server only. It cannot measure the
external Codex desktop-control transport, which is an out-of-band dependency.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import platform
import subprocess
import sys
import time
import urllib.request
import uuid
from pathlib import Path

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/"app"))
from service_endpoint import service_base
from acceptance_registry import write_unique_evidence


def owner_pid(port):
    script=("$c=Get-NetTCPConnection -LocalPort "+str(int(port))+" -State Listen -ErrorAction SilentlyContinue | "+
      "Where-Object {$_.LocalAddress -in @('127.0.0.1','::1')} | Select-Object -First 1; if($c){$c.OwningProcess}")
    result=subprocess.run(["powershell.exe","-NoProfile","-NonInteractive","-Command",script],capture_output=True,text=True,timeout=8,creationflags=getattr(subprocess,"CREATE_NO_WINDOW",0))
    if result.returncode:return None
    try:return int(result.stdout.strip())
    except ValueError:return None


def sample(base,expected_model):
    now=dt.datetime.now(dt.timezone.utc).isoformat();started=time.perf_counter();failure=None;http_status=None;model=None;context=None
    try:
        with urllib.request.urlopen(base+"/health",timeout=5) as r:
            http_status=r.status
            if r.status!=200:failure="PA-03-HEALTH_TIMEOUT"
        with urllib.request.urlopen(base+"/props",timeout=5) as r:props=json.load(r)
        model=Path(props.get("model_path","")).name;context=props.get("default_generation_settings",{}).get("n_ctx")
        if model!=expected_model:failure="PA-03-EXIT_UNATTRIBUTED"
    except Exception as exc:failure="PA-03-HEALTH_TIMEOUT";error_type=type(exc).__name__
    else:error_type=None
    return {"time_utc":now,"elapsed_ms":round((time.perf_counter()-started)*1000,2),"health_status":http_status,
      "model":model,"context":context,"expected_model":expected_model,"error_type":error_type,"failure_code":failure}


def main():
    parser=argparse.ArgumentParser();parser.add_argument("--duration-seconds",type=int,default=1800);parser.add_argument("--interval-seconds",type=int,default=60)
    parser.add_argument("--expected-model",default="Inkling-2-Mini-Uncensored-AD-IQ2_M.gguf");parser.add_argument("--output",required=True,type=Path);args=parser.parse_args()
    if args.duration_seconds<1 or args.interval_seconds<1:parser.error("duration and interval must be positive")
    if args.output.exists():parser.error("refusing to overwrite existing evidence output")
    base=service_base();port=int(base.rsplit(":",1)[1]);run_id="PA010-TRANSPORT-"+dt.datetime.now(dt.timezone.utc).strftime("%Y%m%dT%H%M%SZ")+"-"+uuid.uuid4().hex[:10]
    partial=args.output.with_name(args.output.name+"."+run_id+".partial")
    partial.parent.mkdir(parents=True,exist_ok=True)
    with partial.open("x",encoding="utf-8") as stream:stream.write("{}\n")
    report={"run_id":run_id,"test_id":"PA03_TRANSPORT","layer":"L2_INTEGRATION","simulated":False,
      "external_codex_transport":"OUT_OF_BAND_NOT_PROBED","base":"loopback service only","port":port,"initial_owner_pid":owner_pid(port),
      "environment":{"os":platform.platform(),"python":platform.python_version()},"started_at_utc":dt.datetime.now(dt.timezone.utc).isoformat(),
      "duration_seconds_target":args.duration_seconds,"interval_seconds":args.interval_seconds,"samples":[],"status":"RUNNING"}
    started=time.monotonic();deadline=started+args.duration_seconds;index=0
    while time.monotonic()<=deadline:
        entry=sample(base,args.expected_model);entry["owner_pid"]=owner_pid(port);report["samples"].append(entry);index+=1
        if report["initial_owner_pid"] is not None and entry["owner_pid"]!=report["initial_owner_pid"]:
            entry["failure_code"]="PA-03-EXIT_UNATTRIBUTED"
        print(json.dumps({"run_id":run_id,"sample":index,"time_utc":entry["time_utc"],"status":"PASS" if not entry["failure_code"] and entry["owner_pid"] else "FAIL","failure_code":entry["failure_code"],"owner_pid":entry["owner_pid"]}),flush=True)
        report["status"]="RUNNING"
        partial.write_text(json.dumps(report,ensure_ascii=False,indent=2)+"\n",encoding="utf-8")
        next_time=started+index*args.interval_seconds
        if next_time>deadline:break
        time.sleep(max(0,next_time-time.monotonic()))
    report["ended_at_utc"]=dt.datetime.now(dt.timezone.utc).isoformat();report["elapsed_seconds"]=round(time.monotonic()-started,2)
    failures=[s for s in report["samples"] if s["failure_code"] or not s["owner_pid"]]
    report["failure_events"]=len(failures);report["status"]="PASS" if not failures and report["elapsed_seconds"]>=args.duration_seconds else "FAIL"
    write_unique_evidence(args.output,report)
    partial.unlink(missing_ok=True)
    print(json.dumps({"run_id":run_id,"status":report["status"],"samples":len(report["samples"]),"failure_events":len(failures),"external_codex_transport":"OUT_OF_BAND_NOT_PROBED","output":str(args.output.resolve())},ensure_ascii=False))
    raise SystemExit(0 if report["status"]=="PASS" else 1)


if __name__=="__main__":main()
