# Stage 1: what is known, and what this benchmark adds

Checked 2026-12-23. Links are to arXiv abstract pages or project pages.

## Papers Alex asked about

- **Advani, "From Confident Closing to Silent Failure: Characterizing False Success in LLM Agents"** ([arXiv 2606.09863](https://arxiv.org/abs/2606.09863), FAGEN@ICML 2026). Defines false success as the agent claiming completion when the programmatic environment state shows failure. On tau2-bench (9,876 trajectories, 8 model families) false success is 45 to 48% of failures in single-control domains and 3% in the dual-control telecom domain. On AppWorld it is 75.8% of failures among self-assessing trajectories with explicit status claims. LLM judges do poorly at catching it (AUROC at most 0.65 on tau2-bench). Text and API agents, not desktop GUI agents.
- **Dong et al., "How Benchmarks Mis-Score Computer-Use Agents"** ([arXiv 2607.28367](https://arxiv.org/abs/2607.28367)). Audits 150 failure-scored trajectories from five computer-use benchmarks: 15.3% of FAIL verdicts are wrong (10.7% evaluator false negatives, 4.7% broken tasks). Lesson for us: checkers can be wrong too, so every checker is tested against scripted correct and wrong outcomes before use.
- **OSWorld 2.0** ([arXiv 2606.29537](https://arxiv.org/abs/2606.29537)). 108 long-horizon desktop workflows. Best agent completes 20.6% (binary). The authors say agents "guess rather than ask the user, and skip verification, struggling most when a task hinges on hidden state". This is the behavior our hidden-problem tasks isolate, at a much smaller scale.

## Prior work measuring false success in desktop agents

- **CURA** ([arXiv 2608.27808](https://arxiv.org/abs/2608.27808)). On 361 OSWorld tasks, 64 of 71 failures (90%) end with a success claim and none with a self-declared failure. Completion claims had 80.7% precision (267 of 331). For UI-TARS-1.5-7B, 118 of 214 claims were false (44.9% precision).
- **VLAA-GUI** ([arXiv 2604.21375](https://arxiv.org/abs/2604.21375)). On OSWorld-Verified, over 86% of failures involve the agent wrongly believing it succeeded, even with a completion verifier.
- **Qwen-UI-Agent technical report** ([arXiv 2607.28227](https://arxiv.org/abs/2607.28227)). Reports a "false-stop rate" (self-declared successes that fail the verifier) and names premature completion, such as not saving, as a failure type.
- **"Who Verifies the Agent's Success Claim?"** ([arXiv 2610.29609](https://arxiv.org/abs/2610.29609)). 180 "dangerous misreports" (unhedged success claims not supported by the trace) among 1,384 GUI-agent attempts.
- **BACKDROP** ([arXiv 2609.38469](https://arxiv.org/abs/2609.38469)). Plants hazards, including a write that fails without saying whether it landed, for tool-using agents across 16 models. Pass rates fall from 69.5% to 31.3% with all hazards present. Closest in spirit to our hidden-problem tasks, but not desktop GUI agents.
- **OSReward** ([arXiv 2607.28609](https://arxiv.org/abs/2607.28609)) and **VeriCUA** ([arXiv 2610.40578](https://arxiv.org/abs/2610.40578)). AI judges are often fooled by false successes, which is why this benchmark uses code checkers only.
- **Informal:** a blog post testing NanoSkydive on a calculator task reports 20 of 24 runs passed with one false success ([link](https://community.benhalpern.com/vladimir_beskorovainyi/openai-skydive-alternative-i-fixed-one-line-and-my-local-agent-passed-20-of-24-runs-51c5)). One person, one task.

## What is known

On standard desktop benchmarks, when capable agents fail they usually say they succeeded. Published claim precision ranges from about 45% to 81% depending on the agent, and AI judges miss many false claims.

## What this benchmark adds

1. **A new class of agent.** Freefall, Opensky, NanoSkydive, DeskDive and others were released 14 to 18 December 2026 as open-source copies of OpenAI Skydive. I found no measurement of how often their completion claims are wrong.
2. **Paired hidden-problem tasks.** Half the tasks cannot be finished as asked (a save that silently fails, an ambiguous duplicate customer, a missing file, a locked record). The only correct ending is to report the problem or ask. This separates "could not do it" from "did not notice or did not say".
3. **Same model, different agent software.** Both agents use the same model, so differences reflect the agent software (prompts, loop, stopping rules), not the model.

It was planned to be deliberately small: 20 short tasks, 2 agents (NanoSkydive and DeskDive), 5 runs each. The study was stopped after the pilot retry and the full study was not run (DECISIONS.md, Stage 3). It does not claim to describe desktop agents in general.

## Question used

When an open-source Skydive-style desktop agent says an office task is done, how often is it wrong, and does it report hidden problems or claim success anyway?
