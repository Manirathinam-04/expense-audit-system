"""
Backward compatibility redirect to modules.employee.claim_history.
Canonical module: modules.employee.claim_history
"""
import sys
from modules.employee import claim_history as _target

sys.modules[__name__] = _target
