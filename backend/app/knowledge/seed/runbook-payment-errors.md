---
title: Runbook - payment-service errors or wrong totals
kind: runbook
min_rank: 10
---
## Symptoms
payment-service returns errors or incorrect amounts while its dependencies (auth-service, postgres, message-queue) are healthy. This points at the service's own code, not infrastructure.

## Confirm
1. Confirm dependencies are healthy; if postgres is down, use the database runbook instead.
2. Read payment-service error logs for the failing operation and its inputs.
3. Reproduce with the service's unit tests in the remediation sandbox.

## Mitigate
- Prepare a patch in the remediation lab; it runs tests and a security scan in an isolated container with no network.
- Deploy only after approval by someone other than the requester. Keep the previous build for rollback.

## Verify
Unit tests pass, payment-service error rate below 5 percent, and totals match expected values.
