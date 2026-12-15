"""
Backward compatibility redirect to modules.employee.extracted_details.
Canonical module: modules.employee.extracted_details
"""
import sys
from modules.employee import extracted_details as _target

sys.modules[__name__] = _target
