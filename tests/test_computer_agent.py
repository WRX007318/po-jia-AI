import tempfile
import threading
import unittest
import hashlib
import time
from unittest.mock import patch
from pathlib import Path
import sys

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"app"))
from computer_agent import ComputerAgent, ToolRejected, export_audit_log


class ComputerAgentTests(unittest.TestCase):
    def test_window_coordinate_and_key_actions_have_tight_validation(self):
        ComputerAgent._validate_client_point(0,0)
        ComputerAgent._validate_client_point(10000,10000)
        for point in [(-1,0),(0,-1),(10001,0),(True,0),(0,1.5)]:
            with self.subTest(point=point),self.assertRaises(ToolRejected):
                ComputerAgent._validate_client_point(*point)
        ComputerAgent._validate_key("CTRL+S")
        for key in ["CTRL+ALT+DEL","arbitrary text","{ENTER}",""]:
            with self.subTest(key=key),self.assertRaises(ToolRejected):ComputerAgent._validate_key(key)

    def test_window_handles_must_be_observed_in_current_task_before_use(self):
        agent=ComputerAgent.__new__(ComputerAgent)
        agent.observed_windows={}
        with self.assertRaisesRegex(ToolRejected,"先枚举窗口"):
            agent._window(1)

    def test_frozen_agent_never_uses_desktop_exe_as_python_interpreter(self):
        with patch("computer_agent.sys.frozen",True,create=True), patch("computer_agent.sys._base_executable","",create=True), patch("computer_agent.shutil.which",return_value=None), patch.dict("computer_agent.os.environ",{"LOCALAPPDATA":""},clear=False):
            with self.assertRaisesRegex(ToolRejected,"不会将 EXE 本身冒充为 Python"):
                ComputerAgent._python_command()

    def test_frozen_agent_prefers_installed_python_311_launcher(self):
        class Result:
            returncode=0
            stdout="(3, 11)\n"
        with patch("computer_agent.sys.frozen",True,create=True), patch("computer_agent.shutil.which",side_effect=lambda name:"py.exe" if name in {"py.exe","py"} else None), patch("computer_agent.subprocess.run",return_value=Result()) as run:
            self.assertEqual(ComputerAgent._python_command(),["py.exe","-3.11"])
            self.assertEqual(run.call_args.args[0], ["py.exe","-3.11","-c","import sys;print(sys.version_info[:2])"])

    def test_audit_export_copies_original_without_overwriting_or_mutating_it(self):
        with tempfile.TemporaryDirectory() as td:
            root=Path(td);source=root/"protected.jsonl";destination=root/"exports"/"audit.jsonl"
            source.write_bytes(b'{"event":"one"}\n')
            original=source.read_bytes()
            self.assertEqual(export_audit_log(source,destination),len(original))
            self.assertEqual(destination.read_bytes(),original)
            self.assertEqual(source.read_bytes(),original)
            with self.assertRaisesRegex(ValueError,"不能覆盖"):
                export_audit_log(source,source)
            with self.assertRaisesRegex(ValueError,"20 MiB"):
                export_audit_log(source,destination,max_bytes=1)
            self.assertEqual(source.read_bytes(),original)

    def test_write_requires_one_time_explicit_approval_and_stays_in_workspace(self):
        with tempfile.TemporaryDirectory() as td:
            root=Path(td);agent=ComputerAgent(root);agent.begin_task()
            plan=agent.plan("write_text",{"path":"notes.txt","content":"UIA smoke test"})
            with self.assertRaisesRegex(ToolRejected,"审批"):
                agent.execute(plan.id)
            with self.assertRaisesRegex(ToolRejected,"明确批准"):
                agent.approve(plan.id,user_confirmed=False)
            ticket=agent.approve(plan.id,user_confirmed=True)
            result=agent.execute(ticket,approval_ticket=ticket)
            self.assertEqual(result["characters"],14)
            self.assertEqual((root/"notes.txt").read_text(encoding="utf-8"),"UIA smoke test")
            replace=agent.plan("write_text",{"path":"notes.txt","content":"replacement"})
            replace_ticket=agent.approve(replace.id,user_confirmed=True)
            replaced=agent.execute(replace_ticket,approval_ticket=replace_ticket)
            self.assertEqual((root/replaced["backup"]).read_text(encoding="utf-8"),"UIA smoke test")
            self.assertEqual((root/"notes.txt").read_text(encoding="utf-8"),"replacement")
            with self.assertRaisesRegex(ToolRejected,"不存在"):
                agent.execute(ticket,approval_ticket=ticket)

    def test_bounded_sequence_keeps_each_operation_immutable_and_approves_each_write(self):
        with tempfile.TemporaryDirectory() as td:
            root=Path(td);agent=ComputerAgent(root,max_steps=3);agent.begin_task()
            specs=agent.plan_sequence([
                {"action":"write_text","args":{"path":"one.txt","content":"one"}},
                {"action":"write_text","args":{"path":"one.txt","content":"two"}},
                {"action":"read_text","args":{"path":"one.txt"}},
            ])
            self.assertEqual(len(specs),3)
            results=[]
            for spec in specs:
                plan=agent.plan(spec.action,spec.args)
                if not plan.mutating:
                    results.append(agent.execute(plan.id));continue
                ticket=agent.approve(plan.id,user_confirmed=True)
                results.append(agent.execute(ticket,approval_ticket=ticket))
            self.assertEqual((root/"one.txt").read_text(encoding="utf-8"),"two")
            self.assertEqual(results[-1],"two")
            self.assertEqual(agent.steps,3)
            self.assertTrue(agent.complete_task())
            with self.assertRaisesRegex(ToolRejected,"剩余步数"):
                agent.plan_sequence([{"action":"read_text","args":{"path":"one.txt"}}]*2)

    def test_invalid_sequence_rolls_back_all_reserved_plans(self):
        with tempfile.TemporaryDirectory() as td:
            root=Path(td);(root/"readme.txt").write_text("ok",encoding="utf-8")
            agent=ComputerAgent(root);agent.begin_task()
            with self.assertRaisesRegex(ToolRejected,"不支持"):
                agent.plan_sequence([
                    {"action":"read_text","args":{"path":"readme.txt"}},
                    {"action":"run_shell","args":{"command":"forbidden"}},
                ])
            self.assertEqual(agent.plans,{})

    def test_paths_and_action_schema_are_restricted(self):
        with tempfile.TemporaryDirectory() as td:
            root=Path(td);agent=ComputerAgent(root);agent.begin_task()
            with self.assertRaisesRegex(ToolRejected,"越出"):
                agent.plan("read_text",{"path":"../outside.txt"})
            with self.assertRaisesRegex(ToolRejected,"不支持"):
                agent.plan("exec_shell",{"command":"whoami"})
            with self.assertRaisesRegex(ToolRejected,"schema"):
                agent.plan("list_windows",{"process_id":1})
            with self.assertRaisesRegex(ToolRejected,"1 MiB"):
                agent.plan("write_text",{"path":"large.txt","content":"x"*(1_000_001)})

    def test_independent_tool_permissions_are_enforced_by_executor(self):
        with tempfile.TemporaryDirectory() as td:
            root=Path(td);(root/"a.txt").write_text("read",encoding="utf-8")
            agent=ComputerAgent(root,allowed_actions={"read_text"});agent.begin_task()
            self.assertEqual(agent.execute(agent.plan("read_text",{"path":"a.txt"}).id),"read")
            with self.assertRaisesRegex(ToolRejected,"独立工具权限"):
                agent.plan("write_text",{"path":"a.txt","content":"no"})

    def test_allowlisted_launch_and_window_controls_require_review(self):
        with tempfile.TemporaryDirectory() as td:
            root=Path(td);fake=root/"safe-test.exe";fake.write_bytes(b"MZ")
            agent=ComputerAgent(root);agent.begin_task();app_id=agent.add_allowed_app(fake)
            plan=agent.plan("launch_app",{"app_id":app_id,"document":None})
            self.assertTrue(plan.mutating)
            with self.assertRaisesRegex(ToolRejected,"white|白名单"):
                agent.plan("launch_app",{"app_id":"unknown","document":None})

    def test_per_task_step_budget(self):
        with tempfile.TemporaryDirectory() as td:
            root=Path(td);(root/"a.txt").write_text("a",encoding="utf-8")
            agent=ComputerAgent(root,max_steps=1);agent.begin_task()
            first=agent.plan("read_text",{"path":"a.txt"})
            self.assertEqual(agent.execute(first.id),"a")
            second=agent.plan("read_text",{"path":"a.txt"})
            with self.assertRaisesRegex(ToolRejected,"最大操作步数"):
                agent.execute(second.id)
            agent.begin_task()
            third=agent.plan("read_text",{"path":"a.txt"})
            self.assertEqual(agent.execute(third.id),"a")

    def test_plan_arguments_are_immutable_and_approval_dies_on_pause(self):
        with tempfile.TemporaryDirectory() as td:
            root=Path(td);agent=ComputerAgent(root);agent.begin_task()
            plan=agent.plan("write_text",{"path":"a.txt","content":"original"})
            leaked=plan.args;leaked["content"]="tampered"
            self.assertEqual(plan.args["content"],"original")
            ticket=agent.approve(plan.id,True)
            self.assertTrue(agent.pause())
            self.assertEqual(agent.state,"paused")
            self.assertTrue(agent.resume())
            with self.assertRaisesRegex(ToolRejected,"不存在|已失效"):
                agent.execute(ticket,approval_ticket=ticket)

    def test_checkpoint_resume_and_workspace_binding(self):
        with tempfile.TemporaryDirectory() as td:
            root=Path(td);checkpoint=root/"agent.json";agent=ComputerAgent(root,checkpoint_path=checkpoint)
            agent.begin_task();agent.steps=3;agent.pause()
            restored=ComputerAgent(root,checkpoint_path=checkpoint)
            self.assertTrue(restored.restore_checkpoint())
            self.assertEqual((restored.state,restored.steps),("paused",3))
            with tempfile.TemporaryDirectory() as other:
                foreign=ComputerAgent(Path(other),checkpoint_path=checkpoint)
                with self.assertRaisesRegex(ToolRejected,"工作目录"):
                    foreign.restore_checkpoint()

    def test_terminal_checkpoint_is_preserved_but_starts_a_fresh_task(self):
        with tempfile.TemporaryDirectory() as td:
            root=Path(td);checkpoint=root/"agent.json";agent=ComputerAgent(root,checkpoint_path=checkpoint)
            agent.begin_task();agent.steps=4;agent.complete_task();old_task=agent.task_id
            restored=ComputerAgent(root,checkpoint_path=checkpoint)
            self.assertFalse(restored.restore_checkpoint())
            self.assertEqual(restored.state,"idle")
            restored.begin_task()
            self.assertEqual(restored.state,"running")
            self.assertEqual(restored.steps,0)
            self.assertNotEqual(restored.task_id,old_task)
            self.assertEqual(__import__("json").loads(checkpoint.read_text(encoding="utf-8"))["task_id"],restored.task_id)

    def test_checkpoint_with_unknown_state_fails_closed(self):
        with tempfile.TemporaryDirectory() as td:
            root=Path(td);checkpoint=root/"agent.json"
            checkpoint.write_text(__import__("json").dumps({"workspace":str(root.resolve()),"state":"surprise"}),encoding="utf-8")
            agent=ComputerAgent(root,checkpoint_path=checkpoint)
            with self.assertRaisesRegex(ToolRejected,"状态无效"):
                agent.restore_checkpoint()

    def test_audit_chain_detects_manual_tampering_and_records_approved_effect(self):
        with tempfile.TemporaryDirectory() as td:
            root=Path(td);checkpoint=root/"state"/"agent.json"
            agent=ComputerAgent(root,checkpoint_path=checkpoint);agent.begin_task()
            plan=agent.plan("write_text",{"path":"note.txt","content":"approved"})
            ticket=agent.approve(plan.id,True)
            agent.execute(ticket,approval_ticket=ticket)
            audit=checkpoint.parent/"computer-agent-audit.jsonl"
            records=[__import__("json").loads(line) for line in audit.read_text(encoding="utf-8").splitlines()]
            self.assertIn("plan_approved",[row["event"] for row in records])
            self.assertIn("operation_succeeded",[row["event"] for row in records])
            audit.write_text(audit.read_text(encoding="utf-8").replace("operation_succeeded","tampered"),encoding="utf-8")
            with self.assertRaisesRegex(ToolRejected,"审计日志"):
                ComputerAgent(root,checkpoint_path=checkpoint)

    def test_revoking_app_invalidates_plans_and_stops_future_steps(self):
        with tempfile.TemporaryDirectory() as td:
            root=Path(td);fake=root/"safe-test.exe";fake.write_bytes(b"MZ")
            agent=ComputerAgent(root);agent.begin_task();app_id=agent.add_allowed_app(fake)
            plan=agent.plan("launch_app",{"app_id":app_id,"document":None})
            self.assertTrue(agent.revoke_app(app_id))
            with self.assertRaisesRegex(ToolRejected,"paused"):
                agent.execute(plan.id)

    def test_execute_prevalidates_audit_and_consumes_ticket_atomically(self):
        with tempfile.TemporaryDirectory() as td:
            root=Path(td);checkpoint=root/"state"/"agent.json";agent=ComputerAgent(root,checkpoint_path=checkpoint)
            agent.begin_task();plan=agent.plan("write_text",{"path":"approved.txt","content":"safe"})
            ticket=agent.approve(plan.id,True);audit=checkpoint.parent/"computer-agent-audit.jsonl"
            audit.write_text(audit.read_text(encoding="utf-8").replace("task_started","task_broken"),encoding="utf-8")
            with self.assertRaisesRegex(ToolRejected,"审计日志"):
                agent.execute(ticket,approval_ticket=ticket)
            self.assertFalse((root/"approved.txt").exists())

    def test_workspace_search_and_patch_are_scoped_hashed_and_backed_up(self):
        with tempfile.TemporaryDirectory() as td:
            root=Path(td);(root/"src").mkdir();target=root/"src"/"app.py";target.write_text("VALUE = 1\n",encoding="utf-8")
            agent=ComputerAgent(root,allowed_actions={"list_files","search_code","read_text","compare_text","apply_patch"});agent.begin_task()
            self.assertIn("src/app.py",agent.execute(agent.plan("list_files",{"path":"."}).id))
            found=agent.execute(agent.plan("search_code",{"query":"VALUE","pattern":"*.py"}).id)
            self.assertEqual((found[0]["path"],found[0]["line"]),("src/app.py",1))
            digest=hashlib.sha256(target.read_bytes()).hexdigest()
            args={"path":"src/app.py","expected_sha256":digest,"changes":[{"find":"VALUE = 1","replace":"VALUE = 2"}]}
            plan=agent.plan("apply_patch",args);ticket=agent.approve(plan.id,True);result=agent.execute(ticket,approval_ticket=ticket)
            self.assertTrue(result["verified"]);self.assertEqual(target.read_text(encoding="utf-8"),"VALUE = 2\n")
            self.assertEqual((root/result["backup"]).read_text(encoding="utf-8"),"VALUE = 1\n")
            with self.assertRaisesRegex(ToolRejected,"基准 SHA-256"):
                agent.plan("apply_patch",args)

    def test_run_task_uses_fixed_runner_and_requires_one_time_approval(self):
        with tempfile.TemporaryDirectory() as td:
            root=Path(td);script=root/"hello.py";script.write_text("print('agent-task-ok')\n",encoding="utf-8")
            agent=ComputerAgent(root,allowed_actions={"run_task"});agent.begin_task()
            plan=agent.plan("run_task",{"runner":"python_script","target":"hello.py","timeout_seconds":10})
            with self.assertRaisesRegex(ToolRejected,"审批"):
                agent.execute(plan.id)
            ticket=agent.approve(plan.id,True);result=agent.execute(ticket,approval_ticket=ticket)
            self.assertEqual((result["exit_code"],result["output"].strip()),(0,"agent-task-ok"))
            with self.assertRaisesRegex(ToolRejected,"执行白名单"):
                agent.plan("run_task",{"runner":"raw_shell","target":"whoami","timeout_seconds":10})

    def test_unittest_runner_accepts_only_an_exact_workspace_test_file(self):
        with tempfile.TemporaryDirectory() as td:
            root=Path(td)
            test_file=root/"test_calculator.py"
            test_file.write_text("""import unittest
class T(unittest.TestCase):
    def test_ok(self): self.assertEqual(2+2,4)
if __name__ == '__main__': unittest.main()
""",encoding="utf-8")
            agent=ComputerAgent(root,allowed_actions={"run_task"});agent.begin_task()
            with self.assertRaisesRegex(ToolRejected,"不能为空"):
                agent.plan("run_task",{"runner":"python_unittest","target":"","timeout_seconds":10})
            plan=agent.plan("run_task",{"runner":"python_unittest","target":"test_calculator.py","timeout_seconds":10})
            ticket=agent.approve(plan.id,True);result=agent.execute(ticket,approval_ticket=ticket)
            self.assertEqual(result["exit_code"],0,result["output"])
            self.assertIn("Ran 1 test",result["output"])
            unrelated=root/"helper.py";unrelated.write_text("print('bad')\n",encoding="utf-8")
            with self.assertRaisesRegex(ToolRejected,"测试文件"):
                agent.plan("run_task",{"runner":"python_unittest","target":"helper.py","timeout_seconds":10})

    def test_approved_runner_ticket_expires_when_source_tree_changes(self):
        with tempfile.TemporaryDirectory() as td:
            root=Path(td);script=root/"test_demo.py";script.write_text("print('old')\n",encoding="utf-8")
            agent=ComputerAgent(root,allowed_actions={"run_task"});agent.begin_task()
            plan=agent.plan("run_task",{"runner":"python_unittest","target":".","timeout_seconds":20});ticket=agent.approve(plan.id,True)
            script.write_text("print('changed after approval')\n",encoding="utf-8")
            with self.assertRaisesRegex(ToolRejected,"审批与计划失效"):
                agent.execute(ticket,approval_ticket=ticket)
            self.assertEqual(agent.steps,0)

    def test_pausing_kills_the_owned_child_process_tree(self):
        if not hasattr(__import__("subprocess"),"CREATE_NEW_PROCESS_GROUP"):
            self.skipTest("Windows process-group cancellation behavior")
        # The cancel event is checked by the actual bounded runner between process polls.
        with tempfile.TemporaryDirectory() as td:
            root=Path(td);script=root/"wait.py";script.write_text("import time\ntime.sleep(5)\n",encoding="utf-8")
            agent=ComputerAgent(root,allowed_actions={"run_task"});agent.begin_task()
            plan=agent.plan("run_task",{"runner":"python_script","target":"wait.py","timeout_seconds":10});ticket=agent.approve(plan.id,True)
            errors=[]
            def execute():
                try:agent.execute(ticket,approval_ticket=ticket)
                except Exception as exc:errors.append(str(exc))
            worker=threading.Thread(target=execute);worker.start();time.sleep(.3);agent.pause();worker.join(5)
            self.assertFalse(worker.is_alive());self.assertTrue(any("暂停或急停" in item for item in errors));self.assertEqual(agent.state,"paused")

    def test_approval_ticket_is_consumed_once_under_concurrent_execute(self):
        with tempfile.TemporaryDirectory() as td:
            root=Path(td);agent=ComputerAgent(root);agent.begin_task()
            plan=agent.plan("write_text",{"path":"once.txt","content":"once"})
            ticket=agent.approve(plan.id,True);barrier=threading.Barrier(3);results=[]
            def run():
                barrier.wait()
                try:results.append(("ok",agent.execute(ticket,approval_ticket=ticket)))
                except ToolRejected as exc:results.append(("rejected",str(exc)))
            threads=[threading.Thread(target=run) for _ in range(2)]
            for thread in threads:thread.start()
            barrier.wait()
            for thread in threads:thread.join(5)
            self.assertTrue(all(not thread.is_alive() for thread in threads))
            self.assertEqual([item[0] for item in results].count("ok"),1)
            self.assertEqual((root/"once.txt").read_text(encoding="utf-8"),"once")

    def test_emergency_stop_is_terminal_and_recovery_stays_paused(self):
        with tempfile.TemporaryDirectory() as td:
            root=Path(td);checkpoint=root/"state"/"agent.json"
            agent=ComputerAgent(root,checkpoint_path=checkpoint);agent.begin_task()
            plan=agent.plan("write_text",{"path":"blocked.txt","content":"no"})
            ticket=agent.approve(plan.id,True)
            self.assertTrue(agent.stop());self.assertEqual(agent.state,"stopped")
            self.assertFalse(agent.resume())
            with self.assertRaisesRegex(ToolRejected,"stopped"):
                agent.execute(ticket,approval_ticket=ticket)
            self.assertFalse((root/"blocked.txt").exists())
            restored=ComputerAgent(root,checkpoint_path=checkpoint)
            with self.assertRaisesRegex(ToolRejected,"状态不可恢复"):
                restored.restore_checkpoint()


if __name__=="__main__":unittest.main()
