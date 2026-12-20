"""Deterministic accessibility checks."""

from threading import Lock
from types import ModuleType

_language_profiles_lock = Lock()


def language_detector() -> ModuleType:
    """Wait for complete language profiles before page or PDF workers use them."""
    import langdetect
    from langdetect.detector_factory import init_factory

    # langdetect exposes its factory before load_profile finishes. Serialize
    # initialization only. Each detect call then creates its own detector.
    with _language_profiles_lock:
        langdetect.DetectorFactory.seed = 0
        init_factory()
    return langdetect
