"""desktop-control v7.0 Microkernel core package."""
from .element_ir import ElementIR, WindowSnapshotIR, make_stable_id
from .privacy_guard import (
    PrivacyVerdict,
    check_window_privacy,
    get_process_name,
    get_privacy_policy,
    is_sensitive_control,
    mask_sensitive_regions,
    redact_text,
    update_privacy_policy,
)

__all__ = [
    "ElementIR",
    "WindowSnapshotIR",
    "make_stable_id",
    "PrivacyVerdict",
    "check_window_privacy",
    "get_process_name",
    "get_privacy_policy",
    "is_sensitive_control",
    "mask_sensitive_regions",
    "redact_text",
    "update_privacy_policy",
]
