# Golden Tasks 说明

`evals/datasets/` 下的 12 个场景用于验证 harness 的关键能力：

- 计划生成
- Python/Shell 执行
- HTTP allowlist
- 人工审批
- retry / replan
- verifier / reviewer 守门
- timeout / cancel
- resume / checkpoint

建议的执行顺序：

1. 使用 mock provider 跑完全部场景，确认 mission、plan、timeline、verification 输出稳定。
2. 再逐步切换到真实 provider，重点观察 structured output、审批恢复和 artifacts 记录。
