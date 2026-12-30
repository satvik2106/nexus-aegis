---
title: Runbook - Traffic surge at the gateway
kind: runbook
min_rank: 10
---
## Symptoms
Request rate at api-gateway several times its baseline; latency rises across services in proportion to their share of the load; errors appear when downstream capacity is exceeded.

## Confirm
1. Compare gateway request rate with its baseline; a multiple above 3 is a surge.
2. Use the digital twin to project which service saturates first and the expected latency at the current rate.

## Mitigate
- Apply a gateway rate limit to protect downstream services.
- Scale the first service to saturate (projected by the twin) before scaling others.

## Verify
Latency and error rate back within thresholds while the surge continues.
