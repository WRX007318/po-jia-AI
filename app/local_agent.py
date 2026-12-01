"""Strict local-model tool-call schemas for the chat execution loop."""
from __future__ import annotations

import json
from computer_agent import ComputerAgent


def _string():return {"type":"string"}
def _integer():return {"type":"integer"}
def _nullable_string():return {"type":["string","null"]}


def _args_schema(action):
    common={
        "list_files":{"path":_string()},
        "search_code":{"query":_string(),"pattern":_string()},
        "read_text":{"path":_string()},
        "compare_text":{"path":_string(),"proposed_text":_string()},
        "write_text":{"path":_string(),"content":_string()},
        "apply_patch":{"path":_string(),"expected_sha256":_string(),"changes":{"type":"array","items":{"type":"object","properties":{"find":_string(),"replace":_string()},"required":["find","replace"],"additionalProperties":False}}},
        "run_task":{"runner":{"type":"string","enum":sorted(ComputerAgent.RUNNERS)},"target":{"type":"string","minLength":1,"maxLength":200},"timeout_seconds":{"type":"integer","minimum":1,"maximum":300}},
        "list_windows":{},
        "inspect_window":{"window_id":_integer()},
        "observe_window":{"window_id":_integer()},
        "read_control_text":{"window_id":_integer(),"selector":_string(),"control_type":_nullable_string()},
        "launch_app":{"app_id":_string(),"document":_nullable_string()},
        "click_control":{"window_id":_integer(),"selector":_string(),"control_type":_nullable_string()},
        "click_point":{"window_id":_integer(),"x":{"type":"integer","minimum":0,"maximum":10000},"y":{"type":"integer","minimum":0,"maximum":10000}},
        "press_key":{"window_id":_integer(),"key":{"type":"string","enum":sorted(ComputerAgent.ALLOWED_KEYS)}},
        "type_text":{"window_id":_integer(),"selector":_string(),"content":_string(),"control_type":_nullable_string()},
    }
    fields=dict(common[action])
    if action in {"launch_app","click_control","type_text","read_control_text"}:
        for key in ComputerAgent.OPTIONAL_ARGS.get(action,set()):fields[key]=_nullable_string() if key in {"document","control_type"} else _string()
    return {"type":"object","properties":fields,"required":list(ComputerAgent.ACTION_ARGS[action]),"additionalProperties":False}


def decision_schema(enabled_actions):
    actions=sorted(set(enabled_actions)&set(ComputerAgent.ACTION_ARGS))
    variants=[{"type":"object","properties":{"kind":{"type":"string","enum":["final"]},"content":_string()},"required":["kind","content"],"additionalProperties":False}]
    for action in actions:
        variants.append({"type":"object","properties":{"kind":{"type":"string","enum":["tool"]},"action":{"type":"string","enum":[action]},"args":_args_schema(action)},"required":["kind","action","args"],"additionalProperties":False})
    return {"type":"object","oneOf":variants}


def validate_decision(value,enabled_actions):
    if not isinstance(value,dict) or value.get("kind") not in {"final","tool"}:raise ValueError("模型决策结构无效")
    if value["kind"]=="final":
        if set(value)!={"kind","content"} or not isinstance(value["content"],str):raise ValueError("最终回答格式无效")
        return value
    if set(value)!={"kind","action","args"} or value["action"] not in set(enabled_actions):raise ValueError("模型请求了未授权工具")
    required=ComputerAgent.ACTION_ARGS[value["action"]];optional=ComputerAgent.OPTIONAL_ARGS.get(value["action"],set())
    if not isinstance(value["args"],dict) or not required.issubset(value["args"]) or set(value["args"])-required-optional:raise ValueError("模型工具参数与注册的工具 schema 不匹配")
    args=value["args"]
    if value["action"]=="click_point":
        for name in ("x","y"):
            number=args[name]
            if not isinstance(number,int) or isinstance(number,bool) or not 0<=number<=10000:raise ValueError("窗口客户区坐标无效")
    if value["action"]=="press_key" and args["key"] not in ComputerAgent.ALLOWED_KEYS:raise ValueError("快捷键不在执行白名单")
    return value


def tool_call_key(decision):
    """Canonical key for one structured action, independent of object key order."""
    if not isinstance(decision,dict) or decision.get("kind")!="tool":return None
    return json.dumps([decision.get("action"),decision.get("args")],ensure_ascii=False,sort_keys=True,separators=(",",":"))


class ConsecutiveToolCallGuard:
    """Suppress repeated identical model calls and require replanning after feedback."""
    def __init__(self,last_key=None):self.last_key=last_key;self.repeats=0
    def allow(self,decision):
        key=tool_call_key(decision)
        if key is None:return True
        if key==self.last_key:
            self.repeats+=1
            return False
        self.last_key=key;self.repeats=0
        return True


def checkpoint_last_tool(messages):
    """Recover the most recent completed tool call from a persisted message pair."""
    if len(messages)<2 or messages[-1].get("role")!="user" or not str(messages[-1].get("content","")).startswith("工具真实执行结果"):
        return None
    previous=messages[-2]
    if previous.get("role")!="assistant":return None
    try:return tool_call_key(json.loads(previous.get("content","")))
    except (TypeError,ValueError):return None


def select_agent_messages(saved_messages,history_messages,*,resume):
    """Use execution checkpoint only for explicit resume; new turns use chat history."""
    saved=list(saved_messages or [])
    if resume and saved:return [dict(message) for message in saved]
    systems=[dict(message) for message in saved if message.get("role")=="system"]
    return systems+[dict(message) for message in history_messages]


def agent_token_budgets(context_size,requested_input,preferred_output=1536):
    """Reserve enough generation room for code-bearing JSON tool decisions."""
    if any(not isinstance(value,int) or isinstance(value,bool) for value in (context_size,requested_input,preferred_output)):
        raise ValueError("Agent token budget values must be integers")
    if context_size<1024 or requested_input<512 or preferred_output<256:
        raise ValueError("Agent context and output budgets are below safe minimums")
    output=min(preferred_output,context_size-512)
    input_budget=max(512,min(requested_input,context_size-output))
    return input_budget,output
