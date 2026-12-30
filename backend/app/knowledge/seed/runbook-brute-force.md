---
title: Runbook - Brute-force and credential stuffing on auth-service
kind: runbook
min_rank: 10
---
## Symptoms
A burst of failed logins on auth-service, many from one source address (brute force) or many usernames from few addresses (credential stuffing). Authentication latency may rise.

## Confirm
1. Group failed logins by source IP and by username over the last 10 minutes.
2. Check whether any of those sources later logged in successfully: that is a possible account compromise and raises severity.
3. Check the source against known test ranges; 198.51.100.0/24 is a documentation range used by the simulator.

## Mitigate
- Block or rate-limit the offending source at the gateway.
- Force a password reset for any account with a successful login from the attacking source.
- Do not lock out all users; target the source.

## Verify
Failed-login rate returns to baseline and no new successful logins from the blocked source.
