#!/usr/bin/bash
# deskbench adapter for Freefall (Linux preview). Arguments: --instruction TEXT --display :N --outdir DIR --max-steps N --max-seconds S
# Launch chain: absolute bash shebang and bash builtins only (no /usr/bin/env, dirname or readlink), so the harness
# process monitor sees nothing but bash and python3 (Phase B3 fix; tests/test_launch_chain.py).
case $0 in */*) here=${0%/*} ;; *) here=. ;; esac
exec /usr/bin/python3 "$here/run.py" "$@"
