import tempfile
import threading
import unittest
import json
from unittest.mock import patch
from pathlib import Path
import sys

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"app"))
from runtime import Runtime, MODEL_PROFILES
from inference_lock import InferenceLease


class RuntimeProfileTests(unittest.TestCase):
    def test_actual_service_flag_parser_handles_aliases_and_quoted_values(self):
        command='llama-server.exe -m "D:\\PoJiaAI\\models\\IQ2_M model.gguf" -ngl 97 -c 4096 -t 4 --n-cpu-moe 0 --reasoning off --reasoning-budget 64'
        self.assertEqual(Runtime._flag_value(command,["-ngl","--n-gpu-layers"]),"97")
        self.assertEqual(Runtime._flag_value(command,["-c","--ctx-size"]),"4096")
        self.assertEqual(Runtime._flag_value(command,["-m","--model"]),"D:\\PoJiaAI\\models\\IQ2_M model.gguf")
        self.assertEqual(Runtime._flag_value(command,["--reasoning"]),"off")

    def test_unknown_active_backend_is_not_reported_ready_or_started_twice(self):
        with tempfile.TemporaryDirectory() as td:
            root=Path(td);runtime=Runtime(root,root/"models")
            (root/"runtime").mkdir();(root/"runtime"/"llama-server.exe").touch()
            (root/"models").mkdir();runtime.model_path.touch();(root/"models"/"mmproj-Inkling-2-Mini-Uncensored-F16.gguf").touch()
            props={"model_path":str(runtime.model_path),"modalities":{"vision":True},
                   "default_generation_settings":{"n_ctx":runtime.context_size}}
            with patch("app.runtime.check_model_dir",return_value=True),patch("app.runtime.urllib.request.urlopen") as request,patch.object(runtime,"actual_service_details",return_value={"verified":False}),patch("app.runtime.subprocess.Popen") as popen:
                response=type("Response",(),{"status":200,"__enter__":lambda s:s,"__exit__":lambda *a:False,"read":lambda s:json.dumps(props).encode()})()
                request.side_effect=[response,response,response,response]
                self.assertEqual(runtime.status(),"unverified")
                with self.assertRaisesRegex(RuntimeError,"身份与所选配置不匹配"):
                    runtime.start()
                popen.assert_not_called()

    def test_iq2_cuda_is_primary_and_rollbacks_are_explicit(self):
        with tempfile.TemporaryDirectory() as td:
            root=Path(td);runtime=Runtime(root,root/"models")
            self.assertEqual(runtime.profile_id,"iq2_m_cuda")
            self.assertEqual(runtime.profile["model"],"Inkling-2-Mini-Uncensored-AD-IQ2_M.gguf")
            self.assertEqual((runtime.profile["gpu_layers"],runtime.profile["cpu_moe"],runtime.context_size,runtime.profile["threads"]),(99,0,4096,4))
            runtime.set_profile("iq3_s_cuda")
            self.assertIn("IQ3_S",runtime.profile["model"])
            runtime.set_profile("iq3_s_vulkan")
            self.assertEqual(runtime.profile["backend"],"Vulkan")
            self.assertIn("vulkan",runtime.profile["runtime"])
            runtime.set_profile("iq2_m_vulkan")
            self.assertEqual(runtime.profile["backend"],"Vulkan")
            self.assertEqual(runtime.profile["model"],MODEL_PROFILES["iq2_m_cuda"]["model"])
            self.assertEqual(runtime.context_size,MODEL_PROFILES["iq2_m_cuda"]["context"])
            with self.assertRaises(ValueError):runtime.set_profile("unknown")

    def test_context_uses_exact_counter_and_keeps_first_constraint_and_latest_turn(self):
        with tempfile.TemporaryDirectory() as td:
            root=Path(td);runtime=Runtime(root,root/"models")
            calls=[]
            def counter(messages,timeout=15,image_path=None):
                calls.append(messages)
                return sum(len(m["content"]) for m in messages)
            runtime.count_tokens=counter
            messages=[{"role":"system","content":"sys"},
                      {"role":"user","content":"PIN"},{"role":"assistant","content":"old answer"},
                      {"role":"user","content":"middle question"},{"role":"assistant","content":"middle answer"},
                      {"role":"user","content":"LATEST"}]
            selected=runtime.build_context(messages,token_budget=27,output_tokens=512)
            self.assertEqual(selected[0]["content"],"sys")
            self.assertIn("PIN",[m["content"] for m in selected])
            self.assertIn("LATEST",[m["content"] for m in selected])
            self.assertNotIn("middle answer",[m["content"] for m in selected])
            self.assertGreaterEqual(len(calls),2)
            with self.assertRaisesRegex(ValueError,"超过"):
                runtime.build_context(messages,token_budget=4000,output_tokens=512)

    def test_inference_lease_serializes_local_threads_and_observes_cancel(self):
        with tempfile.TemporaryDirectory() as td:
            path=Path(td)/"inference.lock";first=InferenceLease(path)
            self.assertTrue(first.acquire(timeout=.2))
            results=[]
            def contender():results.append(InferenceLease(path).acquire(timeout=.15))
            thread=threading.Thread(target=contender);thread.start();thread.join()
            self.assertEqual(results,[False])
            first.release()
            cancel=threading.Event();cancel.set()
            self.assertFalse(InferenceLease(path).acquire(cancel_event=cancel,timeout=.2))
            next_lease=InferenceLease(path)
            self.assertTrue(next_lease.acquire(timeout=.2));next_lease.release()


if __name__=="__main__":unittest.main()
