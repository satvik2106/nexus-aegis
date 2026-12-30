# Interview notes

## Two-minute summary
An estate of eight simulated services does real work against its own database and queue. A worker collects
metrics, logs and traces; detectors open incidents; a graph of agents gathers evidence through typed tools,
ranks root causes and proposes a fix; a policy engine and a human decide; the fix runs and is verified.

## Design decisions and why

**Modular monolith plus one worker, not microservices.** One team, one database, one deployment. Boundaries are
modules. The worker is separate because collection and agent runs must not compete with requests.

**Row-level security as well as query filters.** A missed `WHERE` should return nothing, not another tenant's
data. It needs the API to connect as a role that does not own the tables.

**LangGraph with a checkpointer.** An approval can take hours. The graph pauses, the state is in PostgreSQL,
and any worker can resume it.

**A deterministic provider by default.** The demo works without a key, tests are repeatable, and a model
failure degrades to rules instead of stopping the investigation. The cost: its "reasoning" is only as good as
the rules, which is why it is labelled.

**Tools, not free text, produce evidence.** Every finding cites numbered tool results, so citations can be
checked mechanically and a claim with no source is counted as a hallucination.

**The model never holds the keys.** Proposals are from an allow list, OPA checks them and fails closed, a
second person approves. For code, the deployable artifact is matched to the tested one by fingerprint.

**Plain PostgreSQL for vectors and graphs.** pgvector and recursive traversal are enough at this size; another
database would add operations without changing behaviour.

**An analytical digital twin.** An M/M/1 capacity model is explainable and instant. It ignores retries,
connection pools and bursts, so it is shown beside observed latency and labelled a projection.

## Problems actually hit
- **Recovery reported during an outage.** Idle windows with no requests looked healthy. Fixed by keeping the
  previous state when there is no traffic and requiring consecutive healthy readings.
- **A forecast that never fired.** A long, mostly flat window hid a fresh leak. Fixed by fitting several window
  lengths.
- **A recurrence nobody investigated.** A mitigated incident reopened but no agent run started.
- **The model loaded inside a request**, stalling the API for seconds; it now loads at startup.
- **One Redis timeout killed the worker** under memory pressure; the queue consumer now retries.

## What I would do next
Real telemetry ingestion (OTLP) alongside the simulator, a second simulator per tenant, semantic embeddings,
human-labelled evaluation data, a microVM sandbox, SSO and MFA.

## Likely questions
- *How do you know the root cause is right?* In the simulator the injected fault is known, so accuracy is
  scored against it. That says nothing about production accuracy.
- *What stops prompt injection through logs?* Nothing makes a model immune. The model has no tools and a fixed
  output schema; the worst case is a bad proposal that policy and a human must still accept.
- *Why not let low-risk fixes run automatically?* Easy to add as a policy rule; not done, because the risk
  ratings have not earned that trust.
