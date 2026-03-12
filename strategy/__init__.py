"""
strategy/__init__.py
====================
Export các class chính và tự động đăng ký các strategy có sẵn.
"""
from strategy.base import BaseStrategy, BaseSignal, StrategyRegistry
from strategy.rsi_strategy import RSIStrategy
from strategy.smc_cci_strategy import SMCCCIStrategy

# Đăng ký các strategy mặc định vào registry
_registry = StrategyRegistry.get_instance()
_registry.register(RSIStrategy())
_registry.register(SMCCCIStrategy())

__all__ = [
    "BaseStrategy", "BaseSignal", "StrategyRegistry",
    "RSIStrategy",
    "SMCCCIStrategy",
]
