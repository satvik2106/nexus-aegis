---
title: Runbook - PostgreSQL unavailable or slow
kind: runbook
min_rank: 10
---
## Symptoms
auth-service, user-service, inventory-service and payment-service degrade together while message-queue and notification-service stay healthy. Spans show `db.query` failures or long waits. Gateway error rate rises because most routes need the database.

## Confirm
1. Check postgres health and its p95 latency. A failed health check means the database or its proxy refuses connections.
2. Inspect a failed trace from api-gateway: the deepest failing span names the dependency that failed first.
3. Rule out a single-service bug: if only one service degrades, the database is not the cause.

## Mitigate
- Restart the postgres node (in the simulation: clear its injected fault). Expect dependents to recover within two collection cycles.
- If latency, not refusal, is the problem, shed load at the gateway with a rate limit while the database recovers.
- Do not restart every dependent service; they recover once the database does.

## Verify
All services healthy for at least two consecutive readings, gateway error rate below 5 percent, p95 below 800 ms.
