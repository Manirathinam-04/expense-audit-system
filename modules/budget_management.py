"""
Backward compatibility redirect to modules.admin.budget_management.
Canonical module: modules.admin.budget_management
"""
import sys
from modules.admin import budget_management as _target

sys.modules[__name__] = _target
