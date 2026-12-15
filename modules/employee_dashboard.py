"""
Backward compatibility redirect to modules.employee.employee_dashboard.
Canonical module: modules.employee.employee_dashboard
"""
import sys
from modules.employee import employee_dashboard as _target

sys.modules[__name__] = _target
