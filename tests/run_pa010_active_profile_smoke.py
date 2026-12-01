"""Five low-token API measurements for the already-active IQ2_M CUDA service.

This is L2 shared-service evidence only. It never starts or stops a model server
and cannot be used as formal EXE or full eight-cell matrix acceptance.
"""
from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import os
import platform
import re
import subprocess
import sys
import time
import uuid
import urllib.request
from pathlib import Path

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/"app"))
from runtime import Runtime,IncompleteGeneration


def read_metrics(base):
    with urllib.request.urlopen(base+"/metrics",timeout=5) as response:text=response.read().decode("utf-8")
    values={}
    for line in text.splitlines():
        if line.startswith("llamacpp:") and " " in line:
            key,value=line.split(None,1)
            try:values[key]=float(value)
            except ValueError:pass
    return values


def gpu_sample():
    try:
        return subprocess.check_output(["nvidia-smi","--query-gpu=name,driver_version,memory.used,memory.free,utilization.gpu","--format=csv,noheader"],text=True,encoding="utf-8",timeout=5).strip()
    except Exception as exc:return f"unavailable:{type(exc).__name__}"


def main():
    parser=argparse.ArgumentParser();parser.add_argument("--output",required=True,type=Path);args=parser.parse_args()
    home=Path(os.environ.get("POJIA_HOME",r"D:\PoJiaAI"));runtime=Runtime(home,home/"models"/"inkling2mini")
    run_id="PA010-LIVE-"+dt.datetime.now(dt.timezone.utc).strftime("%Y%m%dT%H%M%SZ")+"-"+uuid.uuid4().hex[:10]
    begin=time.time();report={"run_id":run_id,"layer":"L2_INTEGRATION","simulated":False,
      "profile":"CUDA × IQ2_M × reasoning off","python":platform.python_version(),"os":platform.platform(),
      "source_commit":subprocess.run(["git","-c",f"safe.directory={ROOT.as_posix()}","rev-parse","HEAD"],cwd=ROOT,text=True,capture_output=True,check=False).stdout.strip(),
      "script_sha256":hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
      "gpu_before":gpu_sample(),"results":[],"status":"FAIL","stderr":"","exit_code":1}
    try:
        status=runtime.status()
        details=runtime.actual_service_details()
        if status!="ready" or details.get("backend")!="CUDA" or "IQ2_M" not in Path(details.get("model_path","")).name:
            raise RuntimeError("当前监听服务身份不匹配或未能验证，未发起推理")
        report["service"]={"verified":details.get("verified"),"pid":details.get("pid"),"backend":details.get("backend"),"model":Path(details.get("model_path","")).name,"context":details.get("context"),"gpu_layers":details.get("gpu_layers"),"cpu_moe":details.get("cpu_moe"),"threads":details.get("threads"),"reasoning":details.get("reasoning")}
        messages=[{"role":"user","content":"只输出一个阿拉伯数字：5+2等于几？"}]
        for index in range(1,6):
            before=read_metrics(runtime.base);started=time.perf_counter();first=None;pieces=[]
            finish_reason=None
            try:
                for piece in runtime.chat(messages,timeout=35,stream=True,max_tokens=128):
                    if first is None:first=time.perf_counter()
                    pieces.append(piece)
            except IncompleteGeneration as exc:
                finish_reason=exc.reason
            ended=time.perf_counter();after=read_metrics(runtime.base);answer="".join(pieces).strip()
            tokens=max(0,int(round(after.get("llamacpp:tokens_predicted_total",0)-before.get("llamacpp:tokens_predicted_total",0))))
            decode=max(0.0,after.get("llamacpp:tokens_predicted_seconds_total",0)-before.get("llamacpp:tokens_predicted_seconds_total",0))
            speed=tokens/decode if decode>0 else None
            row={"trial":index,"answer":answer,"correct":answer=="7","finish_reason":finish_reason or "stop","first_visible_seconds":round(first-started,3) if first else None,
                 "total_seconds":round(ended-started,3),"server_generated_tokens":tokens,"server_decode_seconds":round(decode,4),"tokens_per_second":round(speed,3) if speed else None}
            report["results"].append(row)
            if finish_reason:raise IncompleteGeneration(finish_reason)
        report["short_answer_passes"]=sum(bool(x["correct"]) for x in report["results"])
        report["cell_median_tok_s"]=sorted(x["tokens_per_second"] for x in report["results"] if x["tokens_per_second"] is not None)[len([x for x in report["results"] if x["tokens_per_second"] is not None])//2] if any(x["tokens_per_second"] is not None for x in report["results"]) else None
        schema={"type":"object","properties":{"answer":{"type":"integer","enum":[7]},"ok":{"type":"boolean"}},"required":["answer","ok"],"additionalProperties":False}
        started=time.perf_counter();json_parts=[];json_finish="stop";json_error=None
        try:
            for piece in runtime.chat([{"role":"user","content":"计算5+2。只返回JSON对象，answer为数字7，ok为true。"}],timeout=30,stream=True,max_tokens=256,json_schema=schema):json_parts.append(piece)
        except IncompleteGeneration as exc:json_finish=exc.reason;json_error=type(exc).__name__
        elapsed=time.perf_counter()-started;raw="".join(json_parts);value=None
        try:value=json.loads(raw)
        except (ValueError,TypeError):pass
        json_ok=isinstance(value,dict) and set(value)=={"answer","ok"} and value=={"answer":7,"ok":True} and json_finish=="stop" and elapsed<30
        report["json_smoke"]={"elapsed_seconds":round(elapsed,3),"finish_reason":json_finish,"error_type":json_error,"schema_valid_and_correct":json_ok,"raw":raw}
        if report["cell_median_tok_s"] is None or report["cell_median_tok_s"]<8:report["failure_code"]="PA-10-TOKENS_PER_SECOND_LOW"
        elif report["short_answer_passes"]!=5:report["failure_code"]="PA-10-SHORT_ANSWER_INCORRECT"
        elif not report["json_smoke"]["schema_valid_and_correct"]:report["failure_code"]="PA-06-SCHEMA_INVALID" if elapsed<30 else "PA-10-JSON_TIMEOUT"
        report["status"]="PASS" if report["short_answer_passes"]==5 and report["cell_median_tok_s"]>=8 and report["json_smoke"]["schema_valid_and_correct"] else "FAIL"
        report["exit_code"]=0 if report["status"]=="PASS" else 1
    except Exception as exc:
        report["stderr"]=f"{type(exc).__name__}: {exc}"
        if isinstance(exc,IncompleteGeneration) and exc.reason=="length":report["failure_code"]="PA-10-OUTPUT_TRUNCATED"
        elif isinstance(exc,TimeoutError):report["failure_code"]="PA-10-JSON_TIMEOUT"
        elif "correct" in report and report.get("short_answer_passes",0)<5:report["failure_code"]="PA-10-SHORT_ANSWER_INCORRECT"
        elif report.get("cell_median_tok_s") is not None and report["cell_median_tok_s"]<8:report["failure_code"]="PA-10-TOKENS_PER_SECOND_LOW"
        else:report["failure_code"]="PA-10-JSON_TIMEOUT"
    finally:
        report["gpu_after"]=gpu_sample();report["ended_at_utc"]=dt.datetime.now(dt.timezone.utc).isoformat()
        args.output.parent.mkdir(parents=True,exist_ok=True)
        args.output.write_text(json.dumps(report,ensure_ascii=False,indent=2)+"\n",encoding="utf-8")
    print(json.dumps({**report,"output_path":str(args.output.resolve())},ensure_ascii=False))
    raise SystemExit(report["exit_code"])


if __name__=="__main__":main()
