"""
Backward compatibility redirect to modules.admin.admin_dashboard.
Canonical module: modules.admin.admin_dashboard
"""
import sys
from modules.admin import admin_dashboard as _target

sys.modules[__name__] = _target
