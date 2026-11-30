import sys
import unittest
from pathlib import Path

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"app"))
from behavior_policy import behavior_policy_instruction, computer_policy_instruction


class BehaviorPolicyTests(unittest.TestCase):
    def test_editable_boundary_is_prompt_policy_not_permission(self):
        text=behavior_policy_instruction("本任务允许整理已授权工作目录内的文档")
        self.assertIn("本任务允许整理已授权工作目录内的文档",text)
        self.assertIn("不构成权限或审批",text)

    def test_computer_agent_keeps_executor_scope_and_approval_constraints(self):
        text=computer_policy_instruction("本任务允许编辑授权工作区中的文本")
        self.assertIn("本任务允许编辑授权工作区中的文本",text)
        self.assertIn("当前 JSON schema 列出的工具",text)
        self.assertIn("工作目录与窗口/进程范围",text)
        self.assertIn("逐项审批",text)
        self.assertIn("不能授予这些权限",text)

    def test_empty_policy_does_not_remove_fixed_computer_boundary(self):
        text=computer_policy_instruction("")
        self.assertIn("验证码",text)
        self.assertIn("急停",text)


if __name__=="__main__":unittest.main()
