---
title: Policy - Production change management
kind: policy
min_rank: 40
---
## Scope
Applies to every change made to production systems, including automated remediation.

## Rules
1. No automated agent applies a change without a recorded human approval.
2. The approver must not be the person who requested the change.
3. Code changes must pass unit tests and a static security scan before approval is requested.
4. Every change needs a tested rollback.
5. High-risk changes (data deletion, network exposure, privilege changes) are never proposed by agents.
