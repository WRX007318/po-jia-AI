import unittest

from pa010_evidence_policy import formal_probe_status


class PerformanceProbePolicyTests(unittest.TestCase):
    def test_successful_single_profile_probe_remains_unverified_for_pa10(self):
        self.assertEqual(formal_probe_status("PASS"),"UNVERIFIED")

    def test_actual_sample_failure_and_blocker_are_preserved(self):
        self.assertEqual(formal_probe_status("FAIL"),"FAIL")
        self.assertEqual(formal_probe_status("BLOCKED"),"BLOCKED")


if __name__=="__main__":
    unittest.main()
