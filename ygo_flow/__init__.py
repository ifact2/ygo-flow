# SPDX-License-Identifier: MIT
# Copyright (c) 2026 YgoPlayer contributors
"""ygo-flow: a declarative plan DSL and conservative static checker.

The package is standard-library only and has no import-time side effects.
"""
from . import conditions
from . import flow
from . import flow_check

__all__ = ["conditions", "flow", "flow_check"]
__version__ = "0.1.0"
