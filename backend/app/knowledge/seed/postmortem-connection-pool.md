---
title: Postmortem (sample) - Database connection refusal cascade
kind: postmortem
min_rank: 10
---
## Summary
Sample postmortem for training the team. The database stopped accepting connections for 6 minutes. auth-service, user-service, inventory-service and payment-service degraded; the gateway error rate peaked near 60 percent.

## Root cause
postgres refused connections. Dependent services were healthy but could not serve requests that need the database.

## What went well
Traces pointed at failing `db.query` spans within seconds.

## What to change
Alert on the shared dependency first and suppress duplicate alerts from its dependents. Restarting dependents wasted time; the database restart alone resolved the incident.
