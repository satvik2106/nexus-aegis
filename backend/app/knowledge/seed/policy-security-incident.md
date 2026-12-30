---
title: Policy - Security incident handling
kind: policy
min_rank: 30
---
## Classification
A possible account compromise (successful login after a brute-force burst) is high severity. Failed attempts alone are medium.

## Handling
Preserve evidence: keep the auth logs and security events for the incident window. Notify the security owner. Contain by blocking sources, not by disabling authentication.
