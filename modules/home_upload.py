"""
Backward compatibility redirect to modules.employee.home_upload.
Canonical module: modules.employee.home_upload
"""
import sys
from modules.employee import home_upload as _target

sys.modules[__name__] = _target
