"""
Backward compatibility redirect to modules.common.dashboard_view.
Canonical module: modules.common.dashboard_view
"""
import sys
from modules.common import dashboard_view as _target

sys.modules[__name__] = _target
