import unittest
import math

from window_identity_checks import correlate_capture,EXPECTED_CAPTURE_SOURCE


class WindowIdentityCorrelationTests(unittest.TestCase):
    def setUp(self):
        self.target={"hwnd":101,"pid":202,"title_sha256":"title-hash","foreground":True,
            "process":{"verified":True,"created_at_utc":"2026-12-01T00:00:00+00:00",
                        "executable":r"D:\PoJiaAI\PoJiaAI.exe"}}
        self.uia={"available":True,"pid":202,"pid_matches_win32":True,"title_sha256":"title-hash"}

    def evaluate(self,**overrides):
        values={"target":self.target,"uia":self.uia,"foreground_hwnd":101,
            "overlapping_windows":[],"target_z_order":0,"cua_window_id":101,"cua_z_index":0,
            "screenshot_id":"capture-1","screenshot_source":EXPECTED_CAPTURE_SOURCE,
            "screenshot_sha256":"a"*64,"capture_age_seconds":1.2,"capture_coverage":0.99,
            "expected_executable":r"D:\PoJiaAI\PoJiaAI.exe"}
        values.update(overrides)
        return correlate_capture(**values)

    def test_correlated_target_still_does_not_claim_visual_pixel_verification(self):
        matched,reasons=self.evaluate()
        self.assertTrue(matched)
        self.assertEqual(reasons,[])

    def test_refuses_capture_when_hwnd_or_foreground_is_mismatched(self):
        for changes in ({"cua_window_id":303},{"foreground_hwnd":303},{"target":{"hwnd":101,"pid":202,"title_sha256":"title-hash","foreground":False,"process":self.target["process"]}}):
            with self.subTest(changes=changes):
                matched,reasons=self.evaluate(**changes)
                self.assertFalse(matched)
                self.assertTrue(reasons)

    def test_refuses_pid_executable_process_lifetime_or_uia_tree_mismatch(self):
        bad_target={**self.target,"process":{**self.target["process"],"created_at_utc":None}}
        bad_uia={**self.uia,"pid":999}
        for changes in ({"target":bad_target},{"expected_executable":r"D:\Other\app.exe"},{"uia":bad_uia},{"uia":{"available":True,"pid_matches_win32":False,"pid":202,"title_sha256":"different"}}):
            with self.subTest(changes=changes):
                matched,reasons=self.evaluate(**changes)
                self.assertFalse(matched)
                self.assertTrue(reasons)

    def test_refuses_occlusion_stale_capture_bad_coverage_and_unknown_source(self):
        blocked_window={"hwnd":909,"pid":808}
        for changes in ({"overlapping_windows":[blocked_window]},
                        {"target_z_order":2,"cua_z_index":2},
                        {"capture_age_seconds":16},
                        {"capture_age_seconds":math.nan},
                        {"capture_coverage":0.8},
                        {"capture_coverage":math.nan},
                        {"screenshot_source":"unknown capture source"},
                        {"screenshot_sha256":"not-a-hash"}):
            with self.subTest(changes=changes):
                matched,reasons=self.evaluate(**changes)
                self.assertFalse(matched)
                self.assertTrue(reasons)


if __name__=="__main__":
    unittest.main()
