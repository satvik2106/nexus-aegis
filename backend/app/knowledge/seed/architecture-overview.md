---
title: Architecture - Simulated commerce estate
kind: architecture
min_rank: 10
---
## Topology
api-gateway is the only entry point and calls auth-service, user-service, payment-service and inventory-service. auth-service, user-service and inventory-service depend on postgres. payment-service depends on auth-service, postgres and message-queue. notification-service consumes from message-queue.

## Failure domains
postgres is a shared dependency of four services, so a database outage cascades widely. message-queue failures affect payment-service writes and notification-service only.

## Limits
Each simulated node runs with 256 MB of memory. Status turns degraded above 5 percent errors or 800 ms p95 latency, and down when the health check fails.
