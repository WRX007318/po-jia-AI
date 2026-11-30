"""User-editable model behavior policy plus fixed executor capability statements."""
from __future__ import annotations


def behavior_policy_instruction(policy: str) -> str:
    text=policy.strip() if isinstance(policy,str) else ""
    if not text:return ""
    return "用户设置的可编辑安全边界（仅为模型行为策略，不构成权限或审批）：\n"+text


def computer_policy_instruction(policy: str) -> str:
    editable=behavior_policy_instruction(policy)
    fixed=("不可由行为配置覆盖的边界：本 Agent 只能调用当前 JSON schema 列出的工具，不提供 shell、任意网络或目录外文件操作；"
           "安全验证、验证码及访问控制须由用户处理；账号凭据、登录、付款、交易和下单不由 Agent 执行。"
           "执行器独立强制工作目录与窗口/进程范围、工具权限、逐项审批、急停和执行前校验；行为配置不能授予这些权限。")
    return (editable+"\n" if editable else "")+fixed
