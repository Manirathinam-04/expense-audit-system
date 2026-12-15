"""
Backward compatibility redirect to modules.common.ui.
Canonical module: modules.common.ui
"""
import sys
from modules.common import ui as _target

sys.modules[__name__] = _target
