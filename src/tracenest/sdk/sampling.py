"""Head-based trace sampling (decision taken once at the trace root)."""

from __future__ import annotations

import random


class Sampler:
    def __init__(self, rate: float = 1.0) -> None:
        self.rate = min(1.0, max(0.0, float(rate)))

    def should_sample(self) -> bool:
        if self.rate >= 1.0:
            return True
        if self.rate <= 0.0:
            return False
        return random.random() < self.rate
