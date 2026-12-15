"""
Backward compatibility redirect to modules.admin.employee_management.
Canonical module: modules.admin.employee_management
"""
import sys
from modules.admin import employee_management as _target

sys.modules[__name__] = _target
