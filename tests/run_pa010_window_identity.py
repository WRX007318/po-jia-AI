"""Read-only correlation of Win32 HWND, process lifetime, UIA and CUA capture.

Never sends mouse/keyboard input and stores no screenshot pixels or app text.
"""
from __future__ import annotations

import argparse
import ctypes
import datetime as dt
import hashlib
import json
import platform
import re
import subprocess
import sys
import uuid
from collections import Counter
from pathlib import Path

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/"app"))
from acceptance_registry import write_unique_evidence
from window_identity_checks import correlate_capture,EXPECTED_CAPTURE_SOURCE

user32=ctypes.WinDLL("user32",use_last_error=True)
kernel32=ctypes.WinDLL("kernel32",use_last_error=True)


class RECT(ctypes.Structure):
    _fields_=[("left",ctypes.c_long),("top",ctypes.c_long),("right",ctypes.c_long),("bottom",ctypes.c_long)]


class FILETIME(ctypes.Structure):
    _fields_=[("low",ctypes.c_ulong),("high",ctypes.c_ulong)]


kernel32.OpenProcess.argtypes=[ctypes.c_ulong,ctypes.c_bool,ctypes.c_ulong]
kernel32.OpenProcess.restype=ctypes.c_void_p
kernel32.QueryFullProcessImageNameW.argtypes=[ctypes.c_void_p,ctypes.c_ulong,ctypes.c_wchar_p,ctypes.POINTER(ctypes.c_ulong)]
kernel32.QueryFullProcessImageNameW.restype=ctypes.c_bool
kernel32.GetProcessTimes.argtypes=[ctypes.c_void_p,ctypes.POINTER(FILETIME),ctypes.POINTER(FILETIME),ctypes.POINTER(FILETIME),ctypes.POINTER(FILETIME)]
kernel32.GetProcessTimes.restype=ctypes.c_bool
kernel32.CloseHandle.argtypes=[ctypes.c_void_p]
kernel32.CloseHandle.restype=ctypes.c_bool
user32.GetWindowTextLengthW.argtypes=[ctypes.c_void_p]
user32.GetWindowTextLengthW.restype=ctypes.c_int
user32.GetWindowTextW.argtypes=[ctypes.c_void_p,ctypes.c_wchar_p,ctypes.c_int]
user32.GetWindowTextW.restype=ctypes.c_int
user32.GetWindowThreadProcessId.argtypes=[ctypes.c_void_p,ctypes.POINTER(ctypes.c_ulong)]
user32.GetWindowThreadProcessId.restype=ctypes.c_ulong
user32.GetWindowRect.argtypes=[ctypes.c_void_p,ctypes.POINTER(RECT)]
user32.GetWindowRect.restype=ctypes.c_bool
user32.IsWindowVisible.argtypes=[ctypes.c_void_p]
user32.IsWindowVisible.restype=ctypes.c_bool
user32.GetForegroundWindow.restype=ctypes.c_void_p


def process_identity(pid):
    handle=kernel32.OpenProcess(0x1000,False,int(pid))
    if not handle:return {"pid":int(pid),"verified":False,"error":"OpenProcess denied"}
    try:
        size=ctypes.c_ulong(32768);buf=ctypes.create_unicode_buffer(size.value)
        if not kernel32.QueryFullProcessImageNameW(handle,0,buf,ctypes.byref(size)):
            return {"pid":int(pid),"verified":False,"error":"QueryFullProcessImageName failed"}
        created=FILETIME();exited=FILETIME();kernel=FILETIME();user=FILETIME()
        if not kernel32.GetProcessTimes(handle,ctypes.byref(created),ctypes.byref(exited),ctypes.byref(kernel),ctypes.byref(user)):
            return {"pid":int(pid),"verified":False,"executable":buf.value,"error":"GetProcessTimes failed"}
        ticks=(int(created.high)<<32)|int(created.low)
        unix=(ticks/10_000_000)-11_644_473_600
        return {"pid":int(pid),"verified":True,"executable":str(Path(buf.value).resolve()),
                "created_at_utc":dt.datetime.fromtimestamp(unix,dt.timezone.utc).isoformat()}
    finally:kernel32.CloseHandle(handle)


def window_title(hwnd):
    length=user32.GetWindowTextLengthW(hwnd)
    buffer=ctypes.create_unicode_buffer(min(max(length+1,2),2048))
    user32.GetWindowTextW(hwnd,buffer,len(buffer))
    return buffer.value


def window_record(hwnd,foreground,include_title=True):
    pid=ctypes.c_ulong(0)
    user32.GetWindowThreadProcessId(hwnd,ctypes.byref(pid))
    title=window_title(hwnd)
    rect=RECT();rect_ok=bool(user32.GetWindowRect(hwnd,ctypes.byref(rect)))
    identity=process_identity(pid.value) if pid.value else {"verified":False,"pid":None}
    return {"hwnd":int(hwnd),"pid":int(pid.value),"process":identity,
      "title":title if include_title else None,"title_sha256":hashlib.sha256(title.encode("utf-8")).hexdigest(),
      "visible":bool(user32.IsWindowVisible(hwnd)),"foreground":int(hwnd)==int(foreground),
      "rect":[rect.left,rect.top,rect.right,rect.bottom] if rect_ok else None}


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument("--hwnd",required=True,type=lambda x:int(x,0))
    parser.add_argument("--cua-window-id",required=True,type=int)
    parser.add_argument("--cua-screenshot-id",required=True)
    parser.add_argument("--cua-capture-time-utc",required=True,help="UTC timestamp supplied by the screenshot capture API")
    parser.add_argument("--cua-screenshot-sha256",required=True,help="SHA-256 supplied by the screenshot capture API")
    parser.add_argument("--cua-capture-origin",required=True,help="x,y copied from the returned screenshot metadata")
    parser.add_argument("--cua-size",required=True,help="width,height copied from returned screenshot metadata")
    parser.add_argument("--cua-z-index",required=True,type=int)
    parser.add_argument("--visual-match",choices=("yes","no","unverified"),required=True,
                        help="human comparison of the returned screenshot with the expected PoJiaAI chat UI")
    parser.add_argument("--expected-exe",required=True,type=Path)
    parser.add_argument("--output",required=True,type=Path)
    args=parser.parse_args()
    if args.output.exists():parser.error("refusing to overwrite existing evidence output")
    target=int(args.hwnd)
    if target!=args.cua_window_id:parser.error("CUA screenshot window ID must equal the Win32 HWND being checked")
    origin=[int(v.strip()) for v in args.cua_capture_origin.split(",")]
    size=[int(v.strip()) for v in args.cua_size.split(",")]
    if len(origin)!=2 or len(size)!=2:parser.error("capture origin and size must each contain two integers")
    if not re.fullmatch(r"[0-9a-fA-F]{64}",args.cua_screenshot_sha256):parser.error("screenshot SHA-256 must contain 64 hex characters")
    try:
        capture_time=dt.datetime.fromisoformat(args.cua_capture_time_utc.replace("Z","+00:00"))
        if capture_time.tzinfo is None:raise ValueError("capture timestamp must include a timezone")
    except ValueError as exc:parser.error(f"invalid capture timestamp: {exc}")
    foreground=int(user32.GetForegroundWindow() or 0)
    expected=str(args.expected_exe.resolve()).casefold()
    matches=[];overlapping=[]
    capture_rect=(origin[0],origin[1],origin[0]+size[0],origin[1]+size[1])
    enum_type=ctypes.WINFUNCTYPE(ctypes.c_bool,ctypes.c_void_p,ctypes.c_void_p)
    user32.EnumWindows.argtypes=[enum_type,ctypes.c_void_p]
    user32.EnumWindows.restype=ctypes.c_bool
    @enum_type
    def callback(hwnd,_):
        pid=ctypes.c_ulong(0);user32.GetWindowThreadProcessId(hwnd,ctypes.byref(pid))
        if pid.value:
            identity=process_identity(pid.value)
            record=window_record(hwnd,foreground)
            rect=record["rect"]
            if record["visible"] and rect and rect[2]>capture_rect[0] and rect[0]<capture_rect[2] and rect[3]>capture_rect[1] and rect[1]<capture_rect[3]:
                overlapping.append({"z_order_top_to_bottom":len(overlapping),"hwnd":record["hwnd"],"pid":record["pid"],
                    "executable":identity.get("executable"),"process_created_at_utc":identity.get("created_at_utc"),
                    "title_sha256":record["title_sha256"],"rect":rect,"foreground":record["foreground"],
                    "is_expected_pojia_exe":identity.get("executable","").casefold()==expected})
            if identity.get("executable","").casefold()==expected:
                matches.append(record)
        return True
    if not user32.EnumWindows(callback,0):raise OSError(ctypes.get_last_error(),"EnumWindows failed")
    target_record=next((row for row in matches if row["hwnd"]==target),None)
    uia={"available":False,"error":"not queried"}
    if target_record:
        try:
            from pywinauto import Desktop
            win=Desktop(backend="uia").window(handle=target)
            if win.exists(timeout=1):
                elements=win.descendants()
                types=Counter(str(element.element_info.control_type) for element in elements)
                uia={"available":True,"pid":int(win.element_info.process_id),
                     "title_sha256":hashlib.sha256(win.window_text().encode("utf-8")).hexdigest(),
                     "control_count":len(elements),"control_types":dict(types),
                     "pid_matches_win32":int(win.element_info.process_id)==target_record["pid"]}
            else:uia={"available":False,"error":"UIA window does not exist"}
        except Exception as exc:uia={"available":False,"error_type":type(exc).__name__}
    foreground_record=window_record(foreground,foreground,include_title=False) if foreground else None
    target_z=next((i for i,row in enumerate(overlapping) if row["hwnd"]==target),None)
    occluders=overlapping[:target_z] if target_z is not None else overlapping
    now=dt.datetime.now(dt.timezone.utc)
    capture_age_seconds=abs((now-capture_time.astimezone(dt.timezone.utc)).total_seconds())
    rect=target_record.get("rect") if target_record else None
    target_area=max(0,(rect[2]-rect[0])*(rect[3]-rect[1])) if rect else 0
    overlap_width=max(0,min(rect[2],capture_rect[2])-max(rect[0],capture_rect[0])) if rect else 0
    overlap_height=max(0,min(rect[3],capture_rect[3])-max(rect[1],capture_rect[1])) if rect else 0
    capture_coverage=(overlap_width*overlap_height/target_area) if target_area else 0.0
    title_match=bool(target_record and uia.get("title_sha256")==target_record["title_sha256"])
    mechanical_match,correlation_reasons=correlate_capture(target=target_record or {},uia=uia,
        foreground_hwnd=foreground,overlapping_windows=occluders,target_z_order=target_z,
        cua_window_id=args.cua_window_id,cua_z_index=args.cua_z_index,screenshot_id=args.cua_screenshot_id,
        screenshot_source=EXPECTED_CAPTURE_SOURCE,screenshot_sha256=args.cua_screenshot_sha256,
        capture_age_seconds=capture_age_seconds,capture_coverage=capture_coverage,
        expected_executable=expected)
    git=subprocess.run(["git","-c",f"safe.directory={ROOT.as_posix()}","rev-parse","HEAD"],cwd=ROOT,text=True,capture_output=True,check=False)
    report={"run_id":"PA010-WINDOW-"+dt.datetime.now(dt.timezone.utc).strftime("%Y%m%dT%H%M%SZ")+"-"+uuid.uuid4().hex[:10],
      "test_id":"PA02_WINDOWS","layer":"L2_INTEGRATION","simulated":False,
      "started_at_utc":dt.datetime.now(dt.timezone.utc).isoformat(),"os":platform.platform(),
      "source_commit":git.stdout.strip() if git.returncode==0 else None,
      "script_sha256":hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
      "target_hwnd":target,"cua_capture":{"source":"@oai/sky get_window_state exact returned window",
      "window_id":args.cua_window_id,"screenshot_id":args.cua_screenshot_id,"capture_time_utc":capture_time.astimezone(dt.timezone.utc).isoformat(),
        "screenshot_sha256":args.cua_screenshot_sha256.lower(),"origin":origin,"size":size,
        "z_index":args.cua_z_index,"visual_match":args.visual_match,"pixels_saved":False,
        "capture_rect":list(capture_rect),"capture_age_seconds":round(capture_age_seconds,3),
        "target_coverage_ratio":round(capture_coverage,5),"target_z_order":target_z,
        "occluders_above_target":occluders,"title_matches_uia":title_match,
        "visual_pixels_cross_checked":False},
      "expected_exe":str(args.expected_exe.resolve()),"target_window":target_record,
      "matching_windows_for_expected_exe":matches,"foreground_window":foreground_record,
      "overlapping_visible_windows_top_to_bottom":overlapping,
      "foreign_window_overlaps_capture":any(not row["is_expected_pojia_exe"] for row in overlapping),
      "uia":uia,"correlation_passed":bool(mechanical_match),
      "correlation_failure_reasons":correlation_reasons,
      "status":"CORRELATED_UNVERIFIED_VISUAL" if mechanical_match else "UNVERIFIED",
      "reason":"Window/process/UIA identity is correlated, but screenshot pixels are not imported for machine comparison; this diagnostic can never certify a desktop PASS." if mechanical_match else "HWND, UIA, foreground, z-order, capture timing/coverage or process identity did not correlate; no input was sent.",
      "input_allowed":False,"actions_sent":0,"ended_at_utc":dt.datetime.now(dt.timezone.utc).isoformat()}
    args.output.parent.mkdir(parents=True,exist_ok=True)
    digest=write_unique_evidence(args.output,report)
    print(json.dumps({"run_id":report["run_id"],"status":report["status"],"window_count":len(matches),
      "target_found":target_record is not None,"uia_available":uia.get("available"),"foreground_hwnd":foreground,
      "foreign_window_overlaps_capture":report["foreign_window_overlaps_capture"],"visual_match":args.visual_match,
      "capture_age_seconds":round(capture_age_seconds,3),"target_coverage_ratio":round(capture_coverage,5),
      "input_allowed":False,
      "actions_sent":0,"evidence_sha256":digest,"output":str(args.output.resolve())},ensure_ascii=False))
    raise SystemExit(0 if report["status"]=="CORRELATED_UNVERIFIED_VISUAL" else 2)


if __name__=="__main__":main()
