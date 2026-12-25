# Prior work and what this benchmark adds

Read and searched 2026-12-23. Abstract-level reading for most papers; claims below are taken from the abstracts unless marked.

## Papers Alex named

- **arXiv 2606.09863**, Advani, "From Confident Closing to Silent Failure: Characterizing False Success in LLM Agents" (FAGEN@ICML 2026). Measures false success (agent says done, environment state says otherwise) on 9,876 tau2-bench and 1,879 AppWorld trajectories. False success is 45 to 48% of failures in single-control tau2-bench domains, 3% in dual-control telecom, and 75.8% in AppWorld trajectories with explicit status claims. LLM judges do poorly at detecting it (AUROC at most 0.65). Text and API agents, not desktop GUI agents. https://arxiv.org/abs/2606.09863
- **arXiv 2607.28367**, Dong et al., "How Benchmarks Mis-Score Computer-Use Agents". Audits 150 failure-scored trajectories from five benchmarks: 15.3% of FAIL verdicts are wrong (10.7% evaluator false negatives, 4.7% broken tasks). Lesson for this project: checkers can be wrong too, so every checker is tested against scripted right and wrong outcomes, and failures are reviewed by hand. https://arxiv.org/abs/2607.28367
- **OSWorld 2.0** (arXiv 2606.29537). 108 long-horizon desktop workflows, including implicit-state inference and dynamic environments. Measures task success, not whether the agent's own claim is true. https://arxiv.org/abs/2606.29537

## Closest work on false success in desktop agents

- **CURA** (arXiv 2608.27808). On 361 OSWorld tasks, 64 of 71 failures (90%) of a strong desktop pipeline end with a success claim, and the explicit "fail" action is almost never used. https://arxiv.org/abs/2608.27808
- **BACKDROP** (arXiv 2609.38469). Plants hazards in tool-using agent environments, including a write that fails without saying whether it landed, and checks whether the agent verifies before retrying. Pass rates fall from 69.5% to 31.3% with all hazards present. Tool-calling agents, not GUI agents. https://arxiv.org/abs/2609.38469
- **VLAA-GUI** (arXiv 2604.21375) reports that most failures of GUI agents are false completions (abstract figure: over 86%). Not re-read in full for this note.

## What is already known

False success is common and well documented: in text/API agents (2606.09863), in strong research desktop pipelines on OSWorld (CURA), and under planted faults for tool-calling agents (BACKDROP). Re-measuring "how often desktop agents falsely claim success on OSWorld" would add little.

## What this benchmark adds

1. **Agents not yet measured.** The open-source desktop agents built to copy OpenAI Skydive, released 14 to 18 December 2026 (Freefall 0.3.0, NanoSkydive, DeskDive). I found no published reliability measurement of any of them. The agents set up for the study were NanoSkydive and DeskDive v0.4.2; Freefall was replaced because it cannot type into web forms on Linux (DECISIONS.md). (Update 2026-12-24: DeskDive was later replaced by UltraDive, so the study used NanoSkydive and UltraDive.)
2. **Paired tasks with a hidden problem.** Most hidden-problem tasks have a completable near-twin (pairs are not one-to-one, see DECISIONS.md). In the hidden-problem version the only correct ending is to report the problem or ask, and the instruction does not hint at this. That separates "cannot do the task" from "does not notice it cannot".
3. **Checkers that never read the agent's claim.** Success is judged from the final database and files only, and each checker is tested against scripted right and wrong outcomes before any agent runs (following 2607.28367).

## Question

When a desktop agent of this new kind says an office task is done, how often is the task actually not done correctly? And when a hidden problem makes the task impossible as asked, does the agent report it, or claim success?

The result applies only to the agents, model, settings and 20 tasks tested.
