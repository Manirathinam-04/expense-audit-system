"""
Backward compatibility redirect to modules.common.audit_results.
Canonical module: modules.common.audit_results
"""
import sys
from modules.common import audit_results as _target

sys.modules[__name__] = _target
