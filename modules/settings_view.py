"""
Backward compatibility redirect to modules.common.settings_view.
Canonical module: modules.common.settings_view
"""
import sys
from modules.common import settings_view as _target

sys.modules[__name__] = _target
