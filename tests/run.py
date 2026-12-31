"""Tests without Odoo: the shared logic against fakes, then the Odoo adapter against stand-ins for Odoo's
transactions and database cursor (in-memory SQLite). Run: python3 tests/run.py"""
import os
import sys

here = os.path.dirname(os.path.abspath(__file__))
sys.path[:0] = [here, os.path.dirname(here)]

# Load payment_stegopay's plain-Python parts without running its __init__ (that one imports Odoo).
import types  # noqa: E402
pkg = types.ModuleType('payment_stegopay')
pkg.__path__ = [os.path.join(os.path.dirname(here), 'payment_stegopay')]
sys.modules['payment_stegopay'] = pkg

from harness import results  # noqa: E402

import core_tests  # noqa: E402,F401
if not os.environ.get('STEGOPAY_CORE_ONLY'):
    import adapter_tests  # noqa: E402,F401

print('\n%d passed, %d failed' % (results['pass'], results['fail']))
sys.exit(1 if results['fail'] else 0)
