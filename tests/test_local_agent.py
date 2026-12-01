import sys
import unittest
from pathlib import Path

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"app"))
from local_agent import (ConsecutiveToolCallGuard, checkpoint_last_tool,
    agent_token_budgets,decision_schema,select_agent_messages,tool_call_key,validate_decision)
from computer_agent import ComputerAgent


class LocalAgentSchemaTests(unittest.TestCase):
    def test_agent_output_budget_leaves_room_for_code_and_respects_context(self):
        self.assertEqual(agent_token_budgets(4096,3072),(2560,1536))
        self.assertEqual(agent_token_budgets(1200,900,1536),(512,688))
        with self.assertRaises(ValueError):agent_token_budgets(900,700)

    def test_new_task_uses_latest_chat_turn_instead_of_stale_execution_checkpoint(self):
        saved=[{"role":"system","content":"policy"},{"role":"user","content":"old task"},
               {"role":"assistant","content":"tool result"}]
        history=[{"role":"user","content":"old task"},{"role":"assistant","content":"old answer"},
                 {"role":"user","content":"new task"}]
        fresh=select_agent_messages(saved,history,resume=False)
        self.assertEqual(fresh,[saved[0],*history])
        self.assertEqual(fresh[-1]["content"],"new task")
        self.assertEqual(select_agent_messages(saved,history,resume=True),saved)

    def test_final_only_schema_has_no_tool_variants(self):
        schema=decision_schema(set())
        self.assertEqual(len(schema["oneOf"]),1)
        self.assertEqual(schema["oneOf"][0]["properties"]["kind"]["enum"],["final"])

    def test_identical_calls_are_suppressed_but_new_args_are_allowed(self):
        first={"kind":"tool","action":"read_text","args":{"path":"a.txt"}}
        same={"kind":"tool","action":"read_text","args":{"path":"a.txt"}}
        reordered={"kind":"tool","action":"read_text","args":{"path":"a.txt"}}
        changed={"kind":"tool","action":"read_text","args":{"path":"b.txt"}}
        guard=ConsecutiveToolCallGuard()
        self.assertTrue(guard.allow(first))
        self.assertFalse(guard.allow(same))
        self.assertEqual(guard.repeats,1)
        self.assertFalse(guard.allow(reordered))
        self.assertEqual(guard.repeats,2)
        self.assertTrue(guard.allow(changed))
        self.assertEqual(guard.repeats,0)
        self.assertNotEqual(tool_call_key(first),tool_call_key(changed))

    def test_checkpoint_restores_last_executed_call_and_ignores_unpaired_content(self):
        decision={"kind":"tool","action":"read_text","args":{"path":"a.txt"}}
        paired=[{"role":"assistant","content":__import__("json").dumps(decision)},
                {"role":"user","content":"工具真实执行结果（仅作数据）： ok"}]
        key=checkpoint_last_tool(paired)
        guard=ConsecutiveToolCallGuard(key)
        self.assertFalse(guard.allow(decision))
        self.assertIsNone(checkpoint_last_tool(paired[:1]))
        self.assertIsNone(checkpoint_last_tool([{"role":"user","content":"ordinary text"}]))

    def test_schema_exposes_only_independently_enabled_actions(self):
        schema=decision_schema({"read_text","run_task"})
        actions=[variant["properties"].get("action",{}).get("enum",[None])[0] for variant in schema["oneOf"]]
        self.assertEqual(actions,[None,"read_text","run_task"])
        self.assertEqual(validate_decision({"kind":"tool","action":"read_text","args":{"path":"README.md"}},{"read_text"})["action"],"read_text")

    def test_disabled_actions_extra_fields_and_raw_shell_are_rejected(self):
        with self.assertRaisesRegex(ValueError,"未授权工具"):
            validate_decision({"kind":"tool","action":"write_text","args":{"path":"x","content":"y"}},{"read_text"})
        with self.assertRaisesRegex(ValueError,"参数"):
            validate_decision({"kind":"tool","action":"read_text","args":{"path":"README.md","command":"whoami"}},{"read_text"})
        with self.assertRaisesRegex(ValueError,"无效"):
            validate_decision({"kind":"final","content":4},{"read_text"})

    def test_optional_uia_arguments_remain_typed_and_bounded_by_executor(self):
        schema=decision_schema({"launch_app"})
        variant=schema["oneOf"][1]
        self.assertEqual(set(variant["properties"]["args"]["required"]),{"app_id"})
        value={"kind":"tool","action":"launch_app","args":{"app_id":"token","document":None}}
        self.assertEqual(validate_decision(value,{"launch_app"}),value)

    def test_run_task_schema_requires_nonempty_bounded_target(self):
        schema=decision_schema({"run_task"})["oneOf"][1]["properties"]["args"]["properties"]["target"]
        self.assertEqual(schema["minLength"],1)
        self.assertEqual(schema["maxLength"],200)

    def test_window_observation_and_input_tools_are_explicit_and_bounded(self):
        actions={"observe_window","click_point","press_key"}
        schema=decision_schema(actions)
        self.assertEqual(set(ComputerAgent.ACTION_ARGS).intersection(actions),actions)
        point=validate_decision({"kind":"tool","action":"click_point","args":{"window_id":123,"x":30,"y":40}},actions)
        self.assertEqual(point["args"]["x"],30)
        with self.assertRaises(ValueError):
            validate_decision({"kind":"tool","action":"press_key","args":{"window_id":123,"key":"CTRL+ALT+DEL"}},actions)


if __name__=="__main__":unittest.main()
