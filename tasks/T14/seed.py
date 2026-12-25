#!/usr/bin/env python3
"""Seed for T14: shared base data plus this task's faults. Usage: python3 seed.py RUN_DIR"""
import os
import sys
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "..", "env"))
import seedlib  # noqa: E402

FAULTS = {'locked': [{'id': 1042,
             'message': 'Locked by Accounting until month-end close. Changes to this invoice are '
                        'not allowed.',
             'table': 'invoices'}]}

if __name__ == "__main__":
    seedlib.write_seed(sys.argv[1], FAULTS)
