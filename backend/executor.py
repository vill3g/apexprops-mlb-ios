"""
Crypto AutoExecutor Re-export Module.
Re-exported from backend.btc.auto_executor.executor for backwards compatibility.
"""
from backend.btc.auto_executor.executor import AutoExecutor

try:
    from backend.core.registry import get_auto_executor
except ImportError:
    get_auto_executor = None

__all__ = ["AutoExecutor", "get_auto_executor"]
