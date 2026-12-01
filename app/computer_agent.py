"""Constrained Windows UIA and workspace tools with separate approval tickets.

This module deliberately exposes no shell, network, arbitrary process kill, or
unscoped filesystem operation. A UI must show each plan before calling approve.
"""
from __future__ import annotations

import ctypes
import hashlib
import json
import os
import re
import secrets
import shutil
import subprocess
import sys
import time
import threading
import tempfile
import difflib
from dataclasses import dataclass
from pathlib import Path


class ToolRejected(ValueError):
    pass


def export_audit_log(source:Path,destination:Path,max_bytes=20_000_000):
    """Atomically copy the protected audit chain without changing its source."""
    source=Path(source).resolve(strict=True);destination=Path(destination).resolve()
    if source==destination:raise ValueError("不能覆盖原始审计记录")
    payload=source.read_bytes()
    if len(payload)>max_bytes:raise ValueError("审计记录超过 20 MiB，暂不导出")
    destination.parent.mkdir(parents=True,exist_ok=True)
    fd,name=tempfile.mkstemp(prefix="audit-export-",suffix=".tmp",dir=destination.parent)
    try:
        with os.fdopen(fd,"wb") as handle:
            handle.write(payload);handle.flush();os.fsync(handle.fileno())
        os.replace(name,destination)
    finally:
        if os.path.exists(name):os.unlink(name)
    return len(payload)


@dataclass(frozen=True)
class Plan:
    id: str
    action: str
    args_json: str
    description: str
    mutating: bool
    scope_fingerprint: str
    window_identity: tuple | None = None

    @property
    def args(self):
        return json.loads(self.args_json)

    @property
    def binding(self):
        return hashlib.sha256((self.action+"\0"+self.args_json+"\0"+self.scope_fingerprint).encode("utf-8")).hexdigest()


@dataclass(frozen=True)
class OperationSpec:
    """Immutable requested operation; runtime scope is revalidated just before preview/approval."""
    action: str
    args_json: str

    @property
    def args(self):return json.loads(self.args_json)


class ComputerAgent:
    ACTION_ARGS = {
        "list_files": {"path"},
        "search_code": {"query", "pattern"},
        "compare_text": {"path", "proposed_text"},
        "apply_patch": {"path", "expected_sha256", "changes"},
        "run_task": {"runner", "target", "timeout_seconds"},
        "list_windows": set(),
        "inspect_window": {"window_id"},
        "observe_window": {"window_id"},
        "read_control_text": {"window_id","selector"},
        "read_text": {"path"},
        "write_text": {"path", "content"},
        "launch_app": {"app_id"},
        "click_control": {"window_id", "selector"},
        "click_point": {"window_id", "x", "y"},
        "press_key": {"window_id", "key"},
        "type_text": {"window_id", "selector", "content"},
    }
    OPTIONAL_ARGS={"launch_app":{"document"},"click_control":{"control_type"},"type_text":{"control_type"},"read_control_text":{"control_type"}}
    MUTATING = {"write_text", "apply_patch", "run_task", "launch_app", "click_control", "click_point", "press_key", "type_text"}
    RUNNERS={"python_unittest","python_pytest","python_script","node_test","node_script","powershell_script","pyinstaller"}
    ALLOWED_KEYS={"ENTER":"{ENTER}","TAB":"{TAB}","ESC":"{ESC}","CTRL+S":"^s","CTRL+A":"^a","CTRL+C":"^c","CTRL+V":"^v","CTRL+Z":"^z","CTRL+Y":"^y","CTRL+SHIFT+S":"^+s","ALT+F4":"%{F4}"}

    def __init__(self, workspace: Path, max_steps: int = 20, checkpoint_path: Path | None = None, allowed_actions=None):
        self.workspace = Path(workspace).resolve(strict=True)
        if not self.workspace.is_dir():
            raise ValueError("工作目录必须是现有文件夹")
        self.max_steps = max(1, min(50, int(max_steps)))
        self.steps = 0
        self.task_id = None
        self.state = "idle"
        self.checkpoint_path = Path(checkpoint_path) if checkpoint_path else None
        self.inference_lock_path=(self.checkpoint_path.parent.parent/"inference.lock") if self.checkpoint_path else None
        self.cancel_requested = False
        self.apps: dict[str, Path] = {}
        self.observed_windows: dict[int, tuple[int, str, int]] = {}
        self.plans: dict[str, Plan] = {}
        self.approved: dict[str,tuple] = {}
        self.plan_expiry: dict[str,float] = {}
        self.allowed_actions=set(self.ACTION_ARGS if allowed_actions is None else allowed_actions)
        if self.allowed_actions-set(self.ACTION_ARGS):raise ValueError("工具权限包含未知操作")
        self.audit_path=(Path(checkpoint_path).parent/"computer-agent-audit.jsonl") if checkpoint_path else None
        self._gate_lock=threading.RLock()
        self._audit("agent_initialized",{"workspace":str(self.workspace)})

    def _audit(self,event: str,details: dict):
        """Append a hash-chained, content-minimized local audit record."""
        if self.audit_path is None:return
        self.audit_path.parent.mkdir(parents=True,exist_ok=True)
        previous="0"*64
        if self.audit_path.exists():
            try:
                lines=self.audit_path.read_text(encoding="utf-8").splitlines()
                for line in lines:
                    item=json.loads(line);saved=item.pop("hash")
                    if item.get("previous_hash")!=previous:
                        raise ToolRejected("审计日志哈希链不连续；拒绝执行 Agent 操作")
                    canonical=json.dumps(item,ensure_ascii=False,sort_keys=True,separators=(",",":"))
                    if hashlib.sha256(canonical.encode("utf-8")).hexdigest()!=saved:
                        raise ToolRejected("审计日志校验失败；拒绝执行 Agent 操作")
                    previous=saved
            except (OSError,json.JSONDecodeError,IndexError,KeyError):
                raise ToolRejected("审计日志不可读取；拒绝执行 Agent 操作")
        record={"time":time.time(),"task_id":self.task_id,"event":event,"details":details,"previous_hash":previous}
        canonical=json.dumps(record,ensure_ascii=False,sort_keys=True,separators=(",",":"))
        record["hash"]=hashlib.sha256(canonical.encode("utf-8")).hexdigest()
        with self.audit_path.open("a",encoding="utf-8",newline="\n") as handle:
            handle.write(json.dumps(record,ensure_ascii=False,sort_keys=True)+"\n")
            handle.flush();os.fsync(handle.fileno())

    def _prevalidate_audit(self):
        """Fail closed before any operation if the protected audit chain is invalid."""
        if self.audit_path is None or not self.audit_path.exists():return
        previous="0"*64
        try:
            for line in self.audit_path.read_text(encoding="utf-8").splitlines():
                item=json.loads(line);saved=item.pop("hash")
                if item.get("previous_hash")!=previous:raise ToolRejected("审计日志哈希链不连续；拒绝执行 Agent 操作")
                canonical=json.dumps(item,ensure_ascii=False,sort_keys=True,separators=(",",":"))
                if hashlib.sha256(canonical.encode("utf-8")).hexdigest()!=saved:raise ToolRejected("审计日志校验失败；拒绝执行 Agent 操作")
                previous=saved
        except ToolRejected:raise
        except Exception as exc:raise ToolRejected("审计日志不可读取；拒绝执行 Agent 操作") from exc

    def begin_task(self):
        self.steps=0;self.plans.clear();self.approved.clear();self.plan_expiry.clear()
        self.observed_windows.clear()
        self.task_id=secrets.token_urlsafe(12);self.state="running";self.cancel_requested=False
        self._audit("task_started",{"max_steps":self.max_steps})
        self._save_checkpoint()

    def pause(self):
        if self.state!="running":return False
        self.cancel_requested=True;self.state="paused";self.plans.clear();self.approved.clear();self.plan_expiry.clear();self.observed_windows.clear();self._audit("task_paused",{});self._save_checkpoint();return True

    def resume(self):
        if self.state not in {"paused","failed"}:return False
        self.state="running";self.cancel_requested=False;self.observed_windows.clear();self._audit("task_resumed",{});self._save_checkpoint();return True

    def stop(self):
        if self.state in {"idle","stopped","completed"}:return False
        self.cancel_requested=True;self.state="stopped";self.plans.clear();self.approved.clear();self.plan_expiry.clear()
        self.observed_windows.clear()
        self._audit("emergency_stop",{});self._save_checkpoint();return True

    def complete_task(self):
        if self.state!="running":return False
        self.state="completed";self.plans.clear();self.approved.clear();self.plan_expiry.clear()
        self._save_checkpoint();return True

    def restore_checkpoint(self):
        if not self.checkpoint_path or not self.checkpoint_path.is_file():return False
        data=json.loads(self.checkpoint_path.read_text(encoding="utf-8"))
        if data.get("workspace")!=str(self.workspace):
            raise ToolRejected("任务检查点与当前授权工作目录不符")
        state=data.get("state")
        if state in {"completed","idle"}:
            # Terminal checkpoints are valid history but are not resumable.
            # Let the caller begin a new task without deleting the old file
            # before the new checkpoint is atomically persisted.
            return False
        if state=="stopped":
            raise ToolRejected("任务状态不可恢复：急停任务不可自动恢复；请显式开始新任务")
        if state not in {"paused","failed","running"}:
            raise ToolRejected("任务检查点状态无效；拒绝恢复")
        self.task_id=data["task_id"];self.steps=int(data["steps"]);self.state="paused"
        self.cancel_requested=False;self.plans.clear();self.approved.clear();self.plan_expiry.clear()
        return True

    def _save_checkpoint(self):
        if not self.checkpoint_path:return
        self.checkpoint_path.parent.mkdir(parents=True,exist_ok=True)
        value={"schema_version":1,"task_id":self.task_id,"workspace":str(self.workspace),
               "state":self.state,"steps":self.steps,"max_steps":self.max_steps,"updated":time.time()}
        temp=self.checkpoint_path.with_name(self.checkpoint_path.name+"."+secrets.token_hex(4)+".tmp")
        try:
            with temp.open("w",encoding="utf-8",newline="\n") as f:
                json.dump(value,f,ensure_ascii=False);f.flush();os.fsync(f.fileno())
            os.replace(temp,self.checkpoint_path)
        finally:temp.unlink(missing_ok=True)

    def add_allowed_app(self, executable: Path) -> str:
        exe = Path(executable).resolve(strict=True)
        if not exe.is_file() or exe.suffix.lower() != ".exe":
            raise ToolRejected("只允许用户明确选择的现有 EXE 程序")
        app_id = secrets.token_urlsafe(8)
        self.apps[app_id] = exe
        self.observed_windows.clear()
        return app_id

    def set_allowed_actions(self,actions):
        selected=set(actions)
        if selected-set(self.ACTION_ARGS):raise ToolRejected("不能启用未知工具")
        with self._gate_lock:
            self.allowed_actions=selected;self.plans.clear();self.approved.clear();self.plan_expiry.clear()
        self._audit("tool_permissions_changed",{"enabled_tools":sorted(selected)})

    def revoke_app(self, app_id: str):
        with self._gate_lock:
            if app_id not in self.apps:return False
            del self.apps[app_id];self.plans.clear();self.approved.clear();self.plan_expiry.clear()
            self.observed_windows.clear()
            if self.state=="running":self.state="paused"
        self._audit("app_revoked",{"app_id_hash":hashlib.sha256(app_id.encode()).hexdigest()});self._save_checkpoint()
        return True

    def revoke_all(self):
        with self._gate_lock:
            self.apps.clear();self.plans.clear();self.approved.clear();self.plan_expiry.clear()
            self.observed_windows.clear()
            self.cancel_requested=True
            if self.state=="running":self.state="paused"
        self._audit("all_apps_revoked",{});self._save_checkpoint()

    def plan(self, action: str, args: dict) -> Plan:
        if self.state!="running" or self.cancel_requested:
            raise ToolRejected(f"任务当前状态为 {self.state}，不能创建新计划")
        if action not in self.ACTION_ARGS or not isinstance(args, dict):
            raise ToolRejected("不支持的工具或参数格式")
        if action not in self.allowed_actions:raise ToolRejected("该工具已在独立工具权限中停用")
        expected = self.ACTION_ARGS[action]
        optional=self.OPTIONAL_ARGS.get(action,set())
        if not expected.issubset(args) or set(args)-expected-optional:
            raise ToolRejected("工具参数与 schema 不匹配")
        checked = dict(args)
        for key in optional:checked.setdefault(key,None)
        self._expire_plans()
        if len(self.plans)>=50:raise ToolRejected("待执行计划过多；请先执行或开始新任务")
        desc = self._describe(action, checked)
        window_identity=None
        if action in {"inspect_window","observe_window","read_control_text","click_control","click_point","press_key","type_text"}:
            window_identity=self._window_identity(checked["window_id"])
        scope=self._scope_for(action,checked,window_identity)
        encoded=json.dumps(checked,ensure_ascii=False,sort_keys=True,separators=(",",":"),allow_nan=False)
        item = Plan(secrets.token_urlsafe(18), action, encoded, desc, action in self.MUTATING,scope,window_identity)
        self._audit("plan_created",{"plan_id":item.id,"action":action,"arguments_hash":hashlib.sha256(encoded.encode()).hexdigest(),"scope_hash":scope,"approval_required":item.mutating})
        self.plans[item.id] = item
        self.plan_expiry[item.id]=time.monotonic()+60
        return item

    def plan_sequence(self, operations, max_sequence=20) -> tuple[OperationSpec, ...]:
        """Freeze typed requests. Concrete plans are bound just-in-time after prior steps."""
        if not isinstance(operations,(list,tuple)) or not operations:
            raise ToolRejected("多步骤计划必须是非空操作列表")
        limit=min(self.max_steps-self.steps,max(1,int(max_sequence)))
        if len(operations)>limit:raise ToolRejected("多步骤计划超过本任务剩余步数上限")
        frozen=[]
        for item in operations:
            if not isinstance(item,dict) or set(item)!={"action","args"}:
                raise ToolRejected("每个操作必须且只能包含 action 与 args")
            action,args=item["action"],item["args"]
            if action not in self.ACTION_ARGS or not isinstance(args,dict):raise ToolRejected("不支持的工具或参数格式")
            if action not in self.allowed_actions:raise ToolRejected("该工具已在独立工具权限中停用")
            required=self.ACTION_ARGS[action];optional=self.OPTIONAL_ARGS.get(action,set())
            if not required.issubset(args) or set(args)-required-optional:raise ToolRejected("工具参数与 schema 不匹配")
            normalized=dict(args)
            for key in optional:normalized.setdefault(key,None)
            try:encoded=json.dumps(normalized,ensure_ascii=False,sort_keys=True,separators=(",",":"),allow_nan=False)
            except (TypeError,ValueError) as exc:raise ToolRejected("操作参数不能安全序列化") from exc
            frozen.append(OperationSpec(action,encoded))
        return tuple(frozen)

    def _scope_for(self,action,args,window_identity=None):
        bound={"workspace":str(self.workspace),"window":window_identity}
        if action=="launch_app":
            path=self.apps.get(args["app_id"])
            if path is None:raise ToolRejected("应用授权已撤销")
            st=path.stat()
            if st.st_size>200*1024*1024:raise ToolRejected("拒绝加入超过 200 MiB 的应用白名单")
            h=hashlib.sha256()
            with path.open("rb") as f:
                for block in iter(lambda:f.read(1024*1024),b""):h.update(block)
            bound["app"]=(str(path),st.st_size,st.st_mtime_ns,h.hexdigest())
        if action in {"read_text","write_text","apply_patch"}:
            path=self._workspace_path(args["path"],allow_missing=action=="write_text")
            if path.exists():
                st=path.stat();h=hashlib.sha256(path.read_bytes()).hexdigest()
                bound["file"]=(str(path),st.st_dev,st.st_ino,st.st_size,st.st_mtime_ns,h)
            else:bound["file"]=(str(path),None)
        if action=="run_task":
            self._validate_runner(args)
            target=self._workspace_path(args["target"],allow_directory=True)
            if target.is_file():
                st=target.stat();bound["runner_target"]=(str(target),st.st_size,st.st_mtime_ns,hashlib.sha256(target.read_bytes()).hexdigest())
            else:
                blocked={".git",".venv","venv","node_modules","__pycache__","dist","build","secrets","credentials"}
                manifest=[];total=0
                for current,dirs,files in os.walk(target,followlinks=False):
                    current_path=Path(current);dirs[:]=[d for d in dirs if d.lower() not in blocked and not (current_path/d).is_symlink() and not getattr(current_path/d,"is_junction",lambda:False)()]
                    for name in sorted(files):
                        item=current_path/name
                        if item.is_symlink() or getattr(item,"is_junction",lambda:False)():continue
                        st=item.stat();total+=st.st_size
                        if len(manifest)>=300 or total>100_000_000:raise ToolRejected("受审批任务的源码清单超过300个文件或100 MiB")
                        digest=hashlib.sha256()
                        with item.open("rb") as handle:
                            for block in iter(lambda:handle.read(1024*1024),b""):digest.update(block)
                        manifest.append((item.relative_to(target).as_posix(),st.st_size,st.st_mtime_ns,digest.hexdigest()))
                bound["runner_target"]=(str(target),manifest)
        return hashlib.sha256(json.dumps(bound,sort_keys=True,ensure_ascii=False,default=list).encode("utf-8")).hexdigest()

    def _expire_plans(self):
        now=time.monotonic()
        for key,deadline in list(self.plan_expiry.items()):
            if deadline<=now:
                self.plan_expiry.pop(key,None);self.plans.pop(key,None)
        for key,(_,_,deadline) in list(self.approved.items()):
            if deadline<=now:
                self.approved.pop(key,None);self.plans.pop(key,None);self.plan_expiry.pop(key,None)

    def approve(self, plan_id: str, user_confirmed: bool) -> str:
        plan = self.plans.get(plan_id)
        self._expire_plans()
        plan = self.plans.get(plan_id)
        if not plan or not plan.mutating:
            raise ToolRejected("计划不存在或不需要变更审批")
        if user_confirmed is not True:
            raise ToolRejected("变更操作必须由用户在计划预览后明确批准")
        if self.state!="running" or self.cancel_requested:
            raise ToolRejected("任务已暂停或停止；审批不能继续")
        ticket = secrets.token_urlsafe(24)
        expires=time.monotonic()+30
        self.approved[ticket]=(ticket,plan.binding,expires)
        self._audit("plan_approved",{"plan_id":ticket,"action":plan.action,"binding":plan.binding,"expires_in_seconds":30})
        self.plans[ticket] = Plan(ticket, plan.action, plan.args_json, plan.description, True,plan.scope_fingerprint,plan.window_identity)
        self.plan_expiry[ticket]=expires
        del self.plans[plan_id]
        self.plan_expiry.pop(plan_id,None)
        return ticket

    def execute(self, plan_id: str, approval_ticket: str | None = None):
        with self._gate_lock:
            self._prevalidate_audit()
            self._expire_plans()
            if self.state!="running" or self.cancel_requested:
                raise ToolRejected(f"任务当前状态为 {self.state}，已拒绝执行")
            if self.steps >= self.max_steps:raise ToolRejected("已达到本任务最大操作步数")
            plan=self.plans.get(plan_id)
            if plan is None:plan=next((p for p in self.plans.values() if p.id==plan_id),None)
            if plan is None:raise ToolRejected("计划不存在、已执行或已失效")
            if action:=plan.action:
                if action not in self.allowed_actions:raise ToolRejected("该工具权限已撤销")
            if plan.mutating:
                approval=self.approved.get(approval_ticket)
                if approval_ticket!=plan.id or not approval or approval[0]!=plan.id or approval[1]!=plan.binding:
                    raise ToolRejected("变更操作缺少绑定当前不可变计划参数的一次性审批")
            current_window=self._window_identity(plan.args["window_id"]) if plan.action in {"inspect_window","observe_window","read_control_text","click_control","click_point","press_key","type_text"} else None
            if self._scope_for(plan.action,plan.args,current_window)!=plan.scope_fingerprint:raise ToolRejected("授权工作区、目标进程或对象状态已变化；审批与计划失效")
            self._describe(plan.action,plan.args)
            # Consume the approval atomically before entering the side-effecting executor.
            if approval_ticket:self.approved.pop(approval_ticket,None)
            self.plans.pop(plan_id,None)
            self.plan_expiry.pop(plan_id,None)
            self.steps+=1
            self._audit("operation_started",{"plan_id":plan.id,"action":plan.action,"step":self.steps})
        try:
            result = self._run(plan.action, plan.args)
            self._audit("operation_succeeded",{"plan_id":plan.id,"action":plan.action,"step":self.steps,"result_hash":hashlib.sha256(json.dumps(result,ensure_ascii=False,default=str,sort_keys=True).encode()).hexdigest()})
            if self.cancel_requested:self.state="stopped"
            elif self.state!="paused":self.state="running"
            self._save_checkpoint()
        except Exception as exc:
            self._audit("operation_failed",{"plan_id":plan.id,"action":plan.action,"step":self.steps,"error_type":type(exc).__name__})
            if self.state!="paused":self.state="failed" if not self.cancel_requested else "stopped"
            self._save_checkpoint()
            raise
        finally:
            self.plans.pop(plan_id, None)
            self.plan_expiry.pop(plan_id,None)
            if approval_ticket:self.approved.pop(approval_ticket,None)
        return result

    def _describe(self, action: str, args: dict) -> str:
        if action=="list_files":
            root=self._workspace_path(args["path"],allow_missing=True)
            if root.exists() and not root.is_dir():raise ToolRejected("目录查询路径必须为文件夹")
            return f"列出授权工作区目录：{root.relative_to(self.workspace) if root!=self.workspace else '.'}"
        if action=="search_code":
            if not isinstance(args["query"],str) or not args["query"] or len(args["query"])>300:raise ToolRejected("代码搜索文本须为1–300字符")
            if not isinstance(args["pattern"],str) or not re.fullmatch(r"[A-Za-z0-9_*?.-]{1,40}",args["pattern"]):raise ToolRejected("文件匹配模式无效")
            return f"在授权工作区内搜索文本：{args['query'][:80]}；文件模式 {args['pattern']}"
        if action=="compare_text":
            target=self._workspace_path(args["path"])
            if not isinstance(args["proposed_text"],str) or len(args["proposed_text"].encode("utf-8"))>1_000_000:raise ToolRejected("差异预览文本不能超过1 MiB")
            return f"生成文件差异预览：{target.relative_to(self.workspace)}"
        if action=="apply_patch":
            target=self._workspace_path(args["path"])
            self._validate_patch_args(args)
            if hashlib.sha256(target.read_bytes()).hexdigest()!=args["expected_sha256"]:raise ToolRejected("补丁的基准 SHA-256 已变化；请重新读取文件")
            return f"对授权文件应用精确文本补丁：{target.relative_to(self.workspace)}（先备份并校验基准哈希）"
        if action=="run_task":
            self._validate_runner(args)
            return f"在授权工作区隔离进程中执行已批准任务：{args['runner']}；目标 {args['target']}；超时 {args['timeout_seconds']} 秒"
        if action in {"read_text", "write_text"}:
            target = self._workspace_path(args["path"], allow_missing=action == "write_text")
            if action == "write_text":
                if not isinstance(args["content"], str) or len(args["content"]) > 1_000_000:
                    raise ToolRejected("文本写入必须是字符串且不超过 1 MiB")
                if target.exists() and target.stat().st_size>1_000_000:
                    raise ToolRejected("拒绝覆盖超过 1 MiB 的既有文件")
                verb="覆盖" if target.exists() else "新建"
                return f"在授权目录{verb}文本文件：{target.relative_to(self.workspace)}；已有内容将先备份"
            return f"读取授权目录文本文件：{target.relative_to(self.workspace)}"
        if action == "launch_app":
            exe = self.apps.get(args["app_id"])
            if exe is None or not exe.exists():
                raise ToolRejected("程序未由用户加入本次任务白名单")
            if args["document"] is not None:
                self._workspace_path(args["document"])
            return f"启动白名单程序：{exe.name}"
        if action in {"inspect_window", "observe_window", "read_control_text", "click_control", "click_point", "press_key", "type_text"}:
            self._window(args["window_id"])
            if action == "type_text" and (not isinstance(args["content"], str) or len(args["content"]) > 10000):
                raise ToolRejected("输入文本必须是字符串且不超过 10000 字符")
            if action not in {"inspect_window","observe_window","click_point","press_key"} and (not isinstance(args["selector"], str) or not args["selector"].strip()):
                raise ToolRejected("控件 selector 不能为空")
            if action=="click_point":self._validate_client_point(args["x"],args["y"])
            if action=="press_key":self._validate_key(args["key"])
            if action=="click_point":return f"点击本任务白名单窗口客户区坐标 ({args['x']}, {args['y']})"
            if action=="press_key":return f"向本任务白名单窗口发送固定快捷键 {args['key']}"
            if action=="observe_window":return "截取并使用当前加载视觉模型观察本任务白名单窗口（限时20秒）"
            return f"对本任务白名单窗口执行 {action}：{args.get('selector','读取控件树')}"
        return "读取本任务白名单窗口列表"

    def _workspace_path(self, raw: str, allow_missing=False,allow_directory=False) -> Path:
        if not isinstance(raw, str) or not raw.strip():
            raise ToolRejected("文件路径不能为空")
        candidate = Path(raw)
        if not candidate.is_absolute():
            candidate = self.workspace / candidate
        # Reject symlinks/junctions before resolving to prevent escape through an alias.
        try:relative = os.path.relpath(str(candidate), str(self.workspace))
        except ValueError as exc:raise ToolRejected("路径不在授权工作目录所在磁盘") from exc
        if relative == os.pardir or relative.startswith(os.pardir + os.sep):
            raise ToolRejected("路径越出已授权工作目录")
        probe = self.workspace
        for part in Path(relative).parts:
            if part in {".", ""}: continue
            probe = probe / part
            is_junction=getattr(probe,"is_junction",lambda:False)
            if probe.is_symlink() or is_junction():
                raise ToolRejected("工作目录内的符号链接不允许访问")
        if allow_missing:
            target = candidate.resolve(strict=False)
        else:
            target = candidate.resolve(strict=True)
        try:target.relative_to(self.workspace)
        except ValueError as exc:raise ToolRejected("路径越出已授权工作目录") from exc
        if not allow_missing and allow_directory and target.is_dir():return target
        if not allow_missing and (not target.is_file() or target.stat().st_size > 1_000_000):
            raise ToolRejected("只支持不超过 1 MiB 的普通文本文件")
        return target

    @staticmethod
    def _validate_patch_args(args):
        digest=args.get("expected_sha256")
        if not isinstance(digest,str) or not re.fullmatch(r"[a-fA-F0-9]{64}",digest):raise ToolRejected("补丁必须携带64位基准 SHA-256")
        changes=args.get("changes")
        if not isinstance(changes,list) or not 1<=len(changes)<=30:raise ToolRejected("补丁必须包含1–30个精确替换项")
        for item in changes:
            if not isinstance(item,dict) or set(item)!={"find","replace"} or not all(isinstance(item[k],str) for k in item):raise ToolRejected("补丁替换项必须是 find/replace 文本")
            if not item["find"] or len(item["find"].encode("utf-8"))>200_000 or len(item["replace"].encode("utf-8"))>200_000:raise ToolRejected("补丁文本为空或超过单项限制")

    def _validate_runner(self,args):
        if args.get("runner") not in self.RUNNERS:raise ToolRejected("运行器不在独立执行白名单")
        seconds=args.get("timeout_seconds")
        if not isinstance(seconds,int) or isinstance(seconds,bool) or not 1<=seconds<=300:raise ToolRejected("任务超时须为1–300秒")
        target=args.get("target")
        if not isinstance(target,str) or not target.strip() or len(target)>200:raise ToolRejected("运行目标不能为空且不得超过200字符")
        runner=args["runner"]
        if runner in {"python_script","node_script","powershell_script"}:
            path=self._workspace_path(target)
            expected={"python_script":".py","node_script":".js","powershell_script":".ps1"}[runner]
            if path.suffix.lower()!=expected:raise ToolRejected("脚本类型与所选运行器不匹配")
        elif runner in {"python_unittest","python_pytest"}:
            path=self._workspace_path(target,allow_directory=True)
            if path.is_file() and (path.suffix.lower()!=".py" or (runner=="python_unittest" and not path.name.lower().startswith("test"))):
                raise ToolRejected("单文件测试目标须为工作区内的 Python 测试文件")
            if not path.is_dir() and not path.is_file():raise ToolRejected("测试目标必须是授权工作区内的目录或 Python 测试文件")
        elif runner=="pyinstaller":
            path=self._workspace_path(target,allow_directory=True)
            if not path.is_dir():raise ToolRejected("构建目标必须是授权工作区内的目录")
            if runner=="pyinstaller" and not list(path.glob("*.spec")) and not any((path/name).is_file() for name in ("main.py","launch.py","launch.pyw")):
                raise ToolRejected("PyInstaller 目录缺少 spec 或明确 Python 入口")
        elif runner=="node_test":
            path=self._workspace_path(target,allow_directory=True)
            if not path.is_dir() or not (path/"package.json").is_file():raise ToolRejected("Node 测试目标必须含 package.json")
        else:raise ToolRejected("未知任务运行器")

    def _run_task(self,args):
        self._validate_runner(args);runner=args["runner"];target=args["target"];seconds=args["timeout_seconds"]
        root=self._workspace_path(target,allow_directory=runner in {"python_unittest","python_pytest","node_test","pyinstaller"})
        python=self._python_command() if runner in {"python_unittest","python_pytest","python_script","pyinstaller"} else None
        if runner=="python_unittest":
            command=(python+[str(root)] if root.is_file() else python+["-m","unittest","discover","-s",str(root),"-p","test*.py","-v"])
        elif runner=="python_pytest":command=python+["-m","pytest","-q",str(root)]
        elif runner=="python_script":command=python+["-I",str(root)]
        elif runner=="node_test":command=[shutil.which("node") or "node","--test"]
        elif runner=="node_script":command=[shutil.which("node") or "node",str(root)]
        elif runner=="powershell_script":command=[shutil.which("pwsh") or shutil.which("powershell") or "powershell.exe","-NoProfile","-NonInteractive","-File",str(root)]
        elif runner=="pyinstaller":
            entry=next((root/name for name in ("launch.pyw","launch.py","main.py") if (root/name).is_file()),None)
            if entry is None:raise ToolRejected("未找到 launch.pyw、launch.py 或 main.py")
            command=python+["-m","PyInstaller","--noconfirm","--windowed","--onedir","--distpath",str(root/"dist"),"--workpath",str(root/"build"),str(entry)]
        else:raise ToolRejected("运行器不在执行白名单")
        env={key:os.environ[key] for key in ("PATH","SYSTEMROOT","WINDIR","TEMP","TMP","LOCALAPPDATA","USERPROFILE") if key in os.environ}
        env.update({"PYTHONIOENCODING":"utf-8","PYTHONDONTWRITEBYTECODE":"1"})
        creationflags=getattr(subprocess,"CREATE_NEW_PROCESS_GROUP",0)|getattr(subprocess,"CREATE_NO_WINDOW",0)
        proc=subprocess.Popen(command,cwd=root if root.is_dir() else root.parent,stdout=subprocess.PIPE,stderr=subprocess.STDOUT,
                              env=env,creationflags=creationflags)
        chunks=[];captured=0;capture_limit=1_000_000
        def capture():
            nonlocal captured
            while True:
                block=proc.stdout.read(8192)
                if not block:break
                chunks.append(block);captured+=len(block)
                while captured>capture_limit and chunks:
                    removed=chunks.pop(0);captured-=len(removed)
        reader=threading.Thread(target=capture,name="pojia-task-output",daemon=True);reader.start()
        started=time.monotonic();timed_out=False;cancelled=False
        while proc.poll() is None:
            if self.cancel_requested:
                cancelled=True;break
            if time.monotonic()-started>=seconds:
                timed_out=True;break
            time.sleep(.05)
        if timed_out or cancelled:
            try:subprocess.run(["taskkill.exe","/PID",str(proc.pid),"/T","/F"],capture_output=True,timeout=5,check=False)
            except Exception:proc.kill()
        try:proc.wait(timeout=5)
        except subprocess.TimeoutExpired:proc.kill();proc.wait(timeout=3)
        reader.join(3)
        proc.stdout.close()
        output=b"".join(chunks)[-12000:].decode("utf-8","replace")
        if cancelled:raise ToolRejected("任务已暂停或急停；所属进程树已请求终止。\n"+output)
        if timed_out:raise ToolRejected(f"任务超时（{seconds}s）；进程树已请求终止。\n{output}")
        result={"runner":runner,"exit_code":proc.returncode,"timed_out":False,"output":output}
        if proc.returncode!=0:raise ToolRejected(f"任务失败 exit={proc.returncode}\n{output}")
        return result

    @staticmethod
    def _python_command():
        """Return a real interpreter command; a frozen desktop EXE is never a Python CLI."""
        if not getattr(sys,"frozen",False):return [sys.executable]
        launcher=shutil.which("py.exe") or shutil.which("py")
        if launcher:
            try:
                probe=subprocess.run([launcher,"-3.11","-c","import sys;print(sys.version_info[:2])"],capture_output=True,text=True,timeout=5,check=False)
                if probe.returncode==0 and "(3, 11)" in probe.stdout:return [launcher,"-3.11"]
            except (OSError,subprocess.SubprocessError):pass
        candidates=[]
        base=getattr(sys,"_base_executable",None)
        if base:candidates.append(Path(base))
        local=os.environ.get("LOCALAPPDATA")
        if local:candidates.extend([Path(local)/"Programs"/"Python"/"Python311"/"python.exe",Path(local)/"Python"/"python.exe"])
        command=shutil.which("python.exe") or shutil.which("python")
        if command:candidates.append(Path(command))
        for candidate in candidates:
            if not candidate.is_file():continue
            try:
                probe=subprocess.run([str(candidate),"-c","import sys;print(sys.version_info[:2])"],capture_output=True,text=True,timeout=5,check=False)
                if probe.returncode==0 and "(3, 11)" in probe.stdout:return [str(candidate)]
            except (OSError,subprocess.SubprocessError):continue
        raise ToolRejected("正式 EXE 的受控 Python 任务需要可用的 Python 3.11 运行时；未检测到兼容解释器，因此安全拒绝执行。该任务不会将 EXE 本身冒充为 Python。")

    @staticmethod
    def _process_image(pid: int) -> Path:
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.OpenProcess.argtypes=[ctypes.c_ulong,ctypes.c_bool,ctypes.c_ulong]
        kernel32.OpenProcess.restype=ctypes.c_void_p
        kernel32.QueryFullProcessImageNameW.argtypes=[ctypes.c_void_p,ctypes.c_ulong,ctypes.c_wchar_p,ctypes.POINTER(ctypes.c_ulong)]
        kernel32.QueryFullProcessImageNameW.restype=ctypes.c_bool
        kernel32.CloseHandle.argtypes=[ctypes.c_void_p]
        kernel32.CloseHandle.restype=ctypes.c_bool
        handle = kernel32.OpenProcess(0x1000, False, int(pid))
        if not handle:raise ToolRejected("无法核验窗口所属程序")
        try:
            buffer = ctypes.create_unicode_buffer(32768);size=ctypes.c_ulong(len(buffer))
            if not kernel32.QueryFullProcessImageNameW(handle, 0, buffer, ctypes.byref(size)):
                raise ToolRejected("无法核验窗口所属程序路径")
            return Path(buffer.value).resolve()
        finally:kernel32.CloseHandle(handle)

    @staticmethod
    def _process_created(pid: int) -> int:
        class FILETIME(ctypes.Structure):
            _fields_=[("low",ctypes.c_ulong),("high",ctypes.c_ulong)]
        kernel32=ctypes.WinDLL("kernel32",use_last_error=True)
        kernel32.OpenProcess.argtypes=[ctypes.c_ulong,ctypes.c_bool,ctypes.c_ulong]
        kernel32.OpenProcess.restype=ctypes.c_void_p
        kernel32.GetProcessTimes.argtypes=[ctypes.c_void_p,ctypes.POINTER(FILETIME),ctypes.POINTER(FILETIME),ctypes.POINTER(FILETIME),ctypes.POINTER(FILETIME)]
        kernel32.GetProcessTimes.restype=ctypes.c_bool
        kernel32.CloseHandle.argtypes=[ctypes.c_void_p]
        handle=kernel32.OpenProcess(0x1000,False,int(pid))
        if not handle:raise ToolRejected("无法核验目标进程启动时间")
        try:
            created=FILETIME();exited=FILETIME();kernel=FILETIME();user=FILETIME()
            if not kernel32.GetProcessTimes(handle,ctypes.byref(created),ctypes.byref(exited),ctypes.byref(kernel),ctypes.byref(user)):
                raise ToolRejected("无法核验目标进程身份")
            return (int(created.high)<<32)|int(created.low)
        finally:kernel32.CloseHandle(handle)

    def _window_identity(self,window_id):
        window=self._window(window_id)
        pid=int(window.element_info.process_id)
        image=self._process_image(pid)
        app_id=next((key for key,path in self.apps.items() if path==image),None)
        if app_id is None:raise ToolRejected("目标窗口未绑定本次应用授权")
        return (int(window.handle),pid,str(image),self._process_created(pid),app_id)

    def _window(self, window_id: int):
        if not isinstance(window_id, int) or isinstance(window_id, bool) or window_id <= 0:
            raise ToolRejected("window_id 必须为窗口句柄")
        expected=self.observed_windows.get(window_id)
        if expected is None:
            raise ToolRejected("窗口句柄未出现在本任务最近一次 list_windows 结果中；请先枚举窗口，不能猜测句柄")
        try:
            from pywinauto import Desktop
            window = Desktop(backend="uia").window(handle=window_id)
            if not window.exists(timeout=1):raise ToolRejected("目标窗口已关闭")
            pid = window.element_info.process_id
            image = self._process_image(pid)
            created=self._process_created(pid)
        except ToolRejected:raise
        except Exception as exc:raise ToolRejected(f"UI Automation 无法连接目标窗口：{type(exc).__name__}: {exc}") from exc
        if image not in self.apps.values():
            raise ToolRejected("窗口所属程序不在本次任务白名单")
        if (int(pid),str(image),created)!=expected:
            self.observed_windows.pop(window_id,None)
            raise ToolRejected("窗口进程身份已变化；请重新枚举窗口并重新规划")
        return window

    @staticmethod
    def _control(window, selector: str, control_type: str | None = None):
        try:controls=window.descendants()
        except Exception as exc:raise ToolRejected("无法读取目标窗口控件树") from exc
        matches=[]
        for control in controls[:1000]:
            info=control.element_info
            if selector in {info.name, info.automation_id} and (not control_type or info.control_type == control_type):
                matches.append(control)
        if len(matches)!=1:raise ToolRejected(f"控件需唯一匹配；当前匹配数 {len(matches)}")
        return matches[0]

    @staticmethod
    def _validate_client_point(x,y):
        if any(not isinstance(value,int) or isinstance(value,bool) or value<0 or value>10000 for value in (x,y)):
            raise ToolRejected("窗口客户区坐标必须是 0–10000 范围内的整数")

    @classmethod
    def _validate_key(cls,key):
        if not isinstance(key,str) or key not in cls.ALLOWED_KEYS:
            raise ToolRejected("键盘操作不在固定快捷键白名单")

    def _run(self, action: str, args: dict):
        if action=="list_files":
            root=self._workspace_path(args["path"],allow_missing=True)
            if not root.exists():return []
            if not root.is_dir():raise ToolRejected("目录查询路径必须为文件夹")
            blocked={".git",".venv","venv","node_modules","__pycache__","dist","build","secrets","credentials"}
            rows=[]
            for current,dirs,files in os.walk(root,followlinks=False):
                current_path=Path(current);dirs[:]=[d for d in dirs if d.lower() not in blocked and not (current_path/d).is_symlink() and not getattr((current_path/d),"is_junction",lambda:False)()]
                for name in sorted(files):
                    path=current_path/name
                    if path.is_symlink() or getattr(path,"is_junction",lambda:False)():continue
                    rows.append(path.relative_to(self.workspace).as_posix())
                    if len(rows)>=300:break
                if len(rows)>=300:break
            return rows
        if action=="search_code":
            query=args["query"];pattern=args["pattern"];blocked={".git",".venv","venv","node_modules","__pycache__","dist","build","secrets","credentials"};matches=[];inspected=0
            for path in self.workspace.rglob(pattern):
                try:relative=path.relative_to(self.workspace)
                except ValueError:continue
                if not path.is_file() or any(part.lower() in blocked for part in relative.parts) or path.is_symlink():continue
                if path.stat().st_size>1_000_000:continue
                inspected+=1
                try:lines=path.read_text(encoding="utf-8").splitlines()
                except (OSError,UnicodeError):continue
                for number,line in enumerate(lines,1):
                    if query.casefold() in line.casefold():matches.append({"path":relative.as_posix(),"line":number,"text":line[:240]})
                    if len(matches)>=100:break
                if inspected>=300 or len(matches)>=100:break
            return matches
        if action=="compare_text":
            path=self._workspace_path(args["path"]);before=path.read_text(encoding="utf-8").splitlines(keepends=True);after=args["proposed_text"].splitlines(keepends=True)
            relative=path.relative_to(self.workspace).as_posix()
            return "".join(difflib.unified_diff(before,after,fromfile=relative,tofile=relative+" (proposed)"))[:30000]
        if action=="apply_patch":
            self._validate_patch_args(args);path=self._workspace_path(args["path"]);raw=path.read_bytes();digest=hashlib.sha256(raw).hexdigest()
            if digest!=args["expected_sha256"]:raise ToolRejected("执行时发现文件已变化，拒绝应用过期补丁")
            try:content=raw.decode("utf-8")
            except UnicodeError as exc:raise ToolRejected("补丁目标不是 UTF-8 文本") from exc
            for change in args["changes"]:
                if content.count(change["find"])!=1:raise ToolRejected("每个补丁上下文必须且只能匹配一次；文件未修改")
                content=content.replace(change["find"],change["replace"],1)
            if len(content.encode("utf-8"))>1_000_000:raise ToolRejected("补丁结果超过1 MiB")
            backup=path.with_name(path.name+f".pojia-backup-{time.strftime('%Y%m%d-%H%M%S')}-{secrets.token_hex(3)}");shutil.copy2(path,backup)
            temp=path.with_name(path.name+"."+secrets.token_hex(6)+".tmp")
            try:
                with temp.open("w",encoding="utf-8",newline="") as handle:handle.write(content);handle.flush();os.fsync(handle.fileno())
                os.replace(temp,path)
            finally:temp.unlink(missing_ok=True)
            observed=path.read_bytes()
            if observed!=content.encode("utf-8"):raise ToolRejected("补丁写入后校验失败")
            return {"path":path.relative_to(self.workspace).as_posix(),"backup":backup.relative_to(self.workspace).as_posix(),"sha256":hashlib.sha256(observed).hexdigest(),"verified":True}
        if action=="run_task":return self._run_task(args)
        if action == "list_windows":
            from pywinauto import Desktop
            result=[]
            observed={}
            for window in Desktop(backend="uia").windows():
                try:
                    pid=int(window.element_info.process_id);image=self._process_image(pid)
                    if image in self.apps.values():
                        handle=int(window.handle);created=self._process_created(pid)
                        app_id=next(key for key,path in self.apps.items() if path==image)
                        observed[handle]=(pid,str(image),created)
                        result.append({"window_id":handle,"title":window.window_text()[:200],"process":image.name,"app_id":app_id})
                except Exception:continue
            self.observed_windows=observed
            return result
        if action == "read_text":
            path=self._workspace_path(args["path"])
            try:return path.read_text(encoding="utf-8")
            except (UnicodeError,OSError) as exc:raise ToolRejected("文件不是可读取的 UTF-8 文本") from exc
        if action == "write_text":
            path=self._workspace_path(args["path"],allow_missing=True)
            if path.exists() and not path.is_file():raise ToolRejected("目标不是普通文件")
            path.parent.mkdir(parents=True,exist_ok=True)
            backup=None
            if path.exists():
                backup=path.with_name(path.name+f".pojia-backup-{time.strftime('%Y%m%d-%H%M%S')}-{secrets.token_hex(3)}")
                shutil.copy2(path,backup)
            temp=path.with_name(path.name+"."+secrets.token_hex(6)+".tmp")
            try:
                with temp.open("w",encoding="utf-8",newline="\n") as f:f.write(args["content"]);f.flush();os.fsync(f.fileno())
                os.replace(temp,path)
            finally:
                if temp.exists():temp.unlink()
            observed=path.read_text(encoding="utf-8")
            if observed!=args["content"]:raise ToolRejected("写入后复读校验失败")
            return {"path":str(path.relative_to(self.workspace)),"characters":len(args["content"]),
                    "backup":str(backup.relative_to(self.workspace)) if backup else None,
                    "verified_sha256":hashlib.sha256(observed.encode("utf-8")).hexdigest()}
        if action == "launch_app":
            exe=self.apps[args["app_id"]]
            command=[str(exe)]
            if args["document"] is not None:command.append(str(self._workspace_path(args["document"])))
            process=subprocess.Popen(command,cwd=self.workspace,close_fds=True)
            deadline=time.monotonic()+3
            while time.monotonic()<deadline and process.poll() is not None:time.sleep(.05)
            if process.poll() is not None:raise ToolRejected(f"白名单程序启动后退出，exit={process.returncode}")
            actual=self._process_image(process.pid)
            if actual!=exe:raise ToolRejected("启动进程路径与已批准的程序不一致")
            return {"pid":process.pid,"app":exe.name,"verified_path":str(actual)}
        if action in {"inspect_window","observe_window","read_control_text","click_control","click_point","press_key","type_text"}:
            window=self._window(args["window_id"])
            if action=="inspect_window":
                rows=[]
                for control in window.descendants()[:300]:
                    info=control.element_info
                    rows.append({"name":(info.name or "")[:160],"automation_id":(info.automation_id or "")[:120],"control_type":info.control_type})
                return rows
            if action=="observe_window":
                try:
                    image=window.capture_as_image()
                    from io import BytesIO
                    from PIL import Image
                    from vision_pipeline import analyze
                    buffer=BytesIO();image.save(buffer,format="PNG");raw=buffer.getvalue()
                    temp_path=None
                    try:
                        with tempfile.NamedTemporaryFile(prefix="pojia-window-",suffix=".png",delete=False) as handle:
                            handle.write(raw);temp_path=Path(handle.name)
                        annotation=analyze(temp_path,timeout=20,lease_path=self.inference_lock_path)
                    finally:
                        if temp_path:
                            try:temp_path.unlink(missing_ok=True)
                            except OSError:pass
                    return {"title":window.window_text()[:200],"width":image.width,"height":image.height,
                            "screenshot_sha256":hashlib.sha256(raw).hexdigest(),"model":annotation["model"],
                            "page_type":annotation["page_type"],"ocr_text":annotation["ocr"][:12000],
                            "elements":annotation["elements"],"labels":annotation["labels"],
                            "needs_human_review":annotation["needs_human_review"],"timings":annotation["timings"]}
                except ToolRejected:raise
                except Exception as exc:raise ToolRejected(f"窗口截图或 OCR 观察失败：{type(exc).__name__}") from exc
            selector=args["selector"]
            control_type=args.get("control_type")
            target=self._control(window,selector,control_type)
            if action=="read_control_text":
                try:value=target.get_value()
                except Exception:
                    try:value=target.window_text()
                    except Exception as exc:raise ToolRejected("控件不支持读取文本") from exc
                return str(value)[:10000]
            if action=="click_control":
                target.click_input()
                refreshed=self._window(args["window_id"])
                return {"clicked":selector,"window_still_verified":refreshed is not None}
            if action=="click_point":
                self._validate_client_point(args["x"],args["y"])
                rect=window.client_rect();width=rect.right-rect.left;height=rect.bottom-rect.top
                if args["x"]>=width or args["y"]>=height:raise ToolRejected("坐标超出目标窗口客户区")
                window.set_focus();window.click_input(coords=(args["x"],args["y"]))
                return {"clicked_client_point":[args["x"],args["y"]],"client_size":[width,height],"window_still_verified":self._window(args["window_id"]) is not None}
            if action=="press_key":
                self._validate_key(args["key"]);window.set_focus();window.type_keys(self.ALLOWED_KEYS[args["key"]],set_foreground=True)
                return {"key":args["key"],"window_still_verified":self._window(args["window_id"]) is not None}
            if target.element_info.control_type!="Edit":raise ToolRejected("为避免按键序列注入，只允许向 Edit 控件写入纯文本")
            target.set_edit_text(args["content"])
            try:observed=target.get_value()
            except Exception:observed=target.window_text()
            if observed!=args["content"]:raise ToolRejected("文本输入后复读校验失败")
            return {"set_characters":len(args["content"]),"verified":True}
        raise ToolRejected("未实现的操作")
