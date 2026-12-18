"""
Centralized Multi-Universe Portfolio Governor.
Re-exported from backend.engine.portfolio_governor for backwards compatibility.
"""
from backend.engine.portfolio_governor import (
    PortfolioGovernor,
    get_portfolio_governor,
)

__all__ = ["PortfolioGovernor", "get_portfolio_governor"]
