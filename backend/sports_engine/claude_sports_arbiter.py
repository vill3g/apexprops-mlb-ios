"""
Redirect shim: routes ClaudeSportsArbiter imports to GeminiSportsArbiter.
Ensures zero breakage for legacy references while running 100% Google Gemini.
"""
from backend.sports_engine.gemini_sports_arbiter import (
    GeminiSportsArbiter as ClaudeSportsArbiter,
    GeminiSportsArbiter,
    is_sports_ai_available as is_sports_claude_available,
    is_sports_ai_available,
    get_sports_gemini_key,
    get_sports_gemini_model,
)

__all__ = [
    "ClaudeSportsArbiter",
    "GeminiSportsArbiter",
    "is_sports_claude_available",
    "is_sports_ai_available",
    "get_sports_gemini_key",
    "get_sports_gemini_model",
]
