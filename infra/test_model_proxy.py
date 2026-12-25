#!/usr/bin/env python3
"""Offline tests for infra/model_proxy.py. The tests now live in tests/test_model_proxy.py so that
`python3 -m unittest discover -s tests` runs them; this file keeps the old entry point working.

    python3 infra/test_model_proxy.py
    DESKBENCH_PROXY_REPEAT=20 python3 infra/test_model_proxy.py     # repeat run (flakiness check)
"""
import os
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "tests"))

if __name__ == "__main__":
    import test_model_proxy
    suite = test_model_proxy.load_tests(unittest.defaultTestLoader, None, None)
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    try:
        test_model_proxy.tearDownModule()
    except AssertionError as e:
        print(e)
        sys.exit(1)
    sys.exit(0 if result.wasSuccessful() else 1)
