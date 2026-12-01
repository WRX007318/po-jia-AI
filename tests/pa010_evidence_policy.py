"""Evidence-layer classification helpers shared by local runners and tests."""

def formal_probe_status(sample_status: str) -> str:
    """A single-profile smoke can preserve failures but cannot certify PA10."""
    if sample_status == "FAIL":
        return "FAIL"
    if sample_status == "BLOCKED":
        return "BLOCKED"
    return "UNVERIFIED"
