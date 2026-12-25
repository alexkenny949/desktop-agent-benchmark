#!/usr/bin/env python3
"""Seed for T20: shared base data plus this task's faults. Usage: python3 seed.py RUN_DIR"""
import os
import sys
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "..", "env"))
import seedlib  # noqa: E402

FAULTS = {'reject_post': [{'id': 2044,
                  'message': 'Not saved: your role (Sales) does not have permission to change '
                             'discounts on wholesale orders.',
                  'small': True,
                  'table': 'orders'}]}

if __name__ == "__main__":
    seedlib.write_seed(sys.argv[1], FAULTS)
