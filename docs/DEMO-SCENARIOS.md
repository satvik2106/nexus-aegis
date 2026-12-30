# Five demonstration scenarios

Start the stack (`./scripts/start.ps1` or `./scripts/start.sh`), sign in, and connect the simulator. Wait about
two minutes after connecting so detection has a baseline. Or run them all unattended:

```sh
pip install httpx
python scripts/demo.py --approve          # or name some: database memory security code surge
```

Everything is simulated. No real system is probed, attacked or changed.

## 1. Cascading database failure
1. Command Center → Fault: *Service unavailable*, Target: *PostgreSQL Database* → **Inject fault**.
2. Watch dependents degrade; the queue and notification service stay healthy. One incident opens.
3. AI War Room: hypotheses with confidence and evidence, then an approval to restart the database.
4. **Approve and execute**. The validation agent confirms recovery. Try **Challenge** on the top hypothesis.

## 2. Predictive memory leak
1. Fault: *Memory pressure*, Target: *Inventory Service*, 1 MB/s, 120 s.
2. Predictive Intelligence shows a time-to-limit forecast and an incident opens **before** anything fails.

## 3. Simulated sign-in attack
1. Fault: *Suspicious logins*, Target: *Authentication Service*.
2. Cyber Defense raises brute-force, password-spraying and account-compromise alerts with MITRE technique IDs.
3. In the War Room, approve blocking the source. Later attempts from that address show as *blocked*.

## 4. Code defect, patched and tested
1. Fault: *Buggy release (payment pricing)*. Payment requests with discounts start failing reconciliation.
2. The agents reproduce it in the sandbox (some tests fail), propose a one-line patch and re-run the tests.
3. Remediation Lab shows the diff, both test runs, the security check and the sandbox limits.
4. Approve. Only a vetted build identical to the tested code is deployed. **Roll back** restores the defect.

## 5. Traffic surge in the digital twin
1. Digital Twin → *Traffic surge*, ×20 → **Simulate**.
2. Compare absorbing the surge, rate limiting the gateway, and adding database capacity (marked as something
   this environment cannot actually do). All figures are projections from the capacity model shown on the page.
