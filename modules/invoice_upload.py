"""
Backward compatibility redirect to modules.common.invoice_upload.
Canonical module: modules.common.invoice_upload
"""
import sys
from modules.common import invoice_upload as _target

sys.modules[__name__] = _target
