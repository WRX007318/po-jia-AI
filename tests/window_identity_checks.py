"""Pure fail-closed correlation predicates shared by the Win32 probe/tests."""
from __future__ import annotations
import math
import re

EXPECTED_CAPTURE_SOURCE="@oai/sky get_window_state exact returned window"


def correlate_capture(*, target: dict, uia: dict, foreground_hwnd: int,
                      overlapping_windows: list[dict], target_z_order: int | None,
                      cua_window_id: int, cua_z_index: int, screenshot_id: str,
                      screenshot_source: str, screenshot_sha256: str, capture_age_seconds: float,
                      capture_coverage: float, expected_executable: str) -> tuple[bool, list[str]]:
    reasons=[]
    process=target.get("process") or {}
    if target.get("hwnd")!=cua_window_id:reasons.append("hwnd_mismatch")
    if not process.get("verified") or not process.get("created_at_utc"):reasons.append("process_lifetime_unverified")
    if (process.get("executable") or "").casefold()!=expected_executable.casefold():reasons.append("executable_mismatch")
    if target.get("foreground") is not True or foreground_hwnd!=target.get("hwnd"):reasons.append("target_not_foreground")
    if not uia.get("available") or not uia.get("pid_matches_win32"):reasons.append("uia_pid_mismatch")
    if uia.get("pid")!=target.get("pid"):reasons.append("uia_pid_not_target")
    if uia.get("title_sha256")!=target.get("title_sha256"):reasons.append("uia_title_mismatch")
    if (not screenshot_id or screenshot_source!=EXPECTED_CAPTURE_SOURCE
        or not re.fullmatch(r"[0-9a-fA-F]{64}",screenshot_sha256)):
        reasons.append("capture_identity_missing")
    if target_z_order!=0 or cua_z_index!=0:reasons.append("target_not_topmost")
    if overlapping_windows:reasons.append("window_occludes_capture")
    if not math.isfinite(capture_age_seconds) or capture_age_seconds<0 or capture_age_seconds>15:
        reasons.append("capture_stale")
    if not math.isfinite(capture_coverage) or capture_coverage<0.97:
        reasons.append("capture_does_not_cover_target")
    return not reasons,reasons
