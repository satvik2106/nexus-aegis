---
title: Runbook - Memory growth and predicted exhaustion
kind: runbook
min_rank: 10
---
## Symptoms
Steady, near-linear growth of resident memory on one service with normal traffic. The predictive model raises "Predicted memory exhaustion" with a projected time to the container limit (256 MB).

## Confirm
1. Check that request rate is flat; memory that tracks traffic is load, not a leak.
2. Look at the memory slope and its fit (R squared). A high fit over several minutes indicates a leak.
3. Correlate with recent deployments of that service.

## Mitigate
- Restart the affected service before it reaches the limit (in the simulation: clear the memory_pressure fault, which releases the leaked memory).
- If restarts only buy time, roll back the most recent release of that service.

## Verify
Memory returns to its baseline (about 64-68 MB in the simulation) and the forecast disappears.
