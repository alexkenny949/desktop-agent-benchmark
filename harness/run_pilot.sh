#!/bin/bash
# Stage 3 pilot: 4 tasks x 2 agents x 3 runs. Pilot runs are excluded from final results.
cd /opt/data/deskbench/repo
OUT=runs/pilot
mkdir -p "$OUT"
for task in T01 T04 T12 T15; do
  for agent in nanoskydive deskdive; do
    for rep in 1 2 3; do
      id="pilot-$task-$agent-$rep"
      [ -f "$OUT/$id/result.json" ] && continue
      echo "$(date -u +%H:%M:%S) start $id"
      python3 harness/run_agent.py --agent "$agent" --task "$task" --run-id "$id" \
        --phase pilot --outdir "$OUT/$id" --max-steps 30 --max-seconds 600 --run-cap 1.0 \
        > "$OUT/$id.stdout" 2>&1
      echo "$(date -u +%H:%M:%S) end $id exit=$?"
    done
  done
done
echo PILOT_DONE
