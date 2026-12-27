# Tomato architecture

[Reviewer access](README.md#reviewer-access) · [Feature status](README.md#feature-status)

## Runtime boundaries

A container runs several Python processes. The gateway is the public listener on port 8080. The control service listens on loopback 8081. In simulation, a separate listener on 8082 stands in for the providers. The public sample page works in either mode.

```mermaid
flowchart TD
    Reviewer[Reviewer] -->|GET /demo| Gateway
    Admin[Administrator] --> Gateway
    Clients[Chat clients] --> Gateway
    Agent[Refund agent] -->|Tool rounds| Gateway
    Agent -->|Order state| DB
    Gateway -->|Management and UI| Control[Control service]
    Control --> Sample[Static sample HTML]
    Control -->|Teams, prompts and jobs| DB[(Neon PostgreSQL or local SQLite)]
    Worker[Evaluation worker] -->|Claim job and write results| DB
    Worker -->|Compare versions| Gateway
    Gateway -->|Auth and accounting| DB
    Gateway --> Cache[In-memory MiniLM cache]
    Gateway --> Providers[Gemini and Groq]
    Gateway -->|Sample eligible calls| Shadow[Shadow task]
    Shadow --> Providers
    Shadow --> Q[Bounded queue]
    Gateway -->|Trace metadata| Q
    Q --> Writer[Trace writer]
    Writer --> DB
```

## One chat completion

1. Hash the bearer key, resolve its team and check the per-key rolling minute window. Resolve any prompt variables and enforce the team's input policies. Redact patterned phone numbers, email, PAN and Aadhaar before sending text upstream. Pattern matching can miss unfamiliar formats.
2. Select the team's route for unknown model names including auto. An explicit provider starts there. Check eligible cache entries before reserving estimated usage. The cache keeps local, normalized 384-dimensional MiniLM vectors. Team and request context partition entries. TTL, protected terms, negation checks and similarity constrain reuse. For example, a delivery-fee answer must not be reused for a negated question. Tools, streams and structured outputs bypass caching. Similarity alone cannot guarantee correctness.
3. Check the token and estimated INR budgets, then call the selected provider. Retry a transient failure once after 80 ms. Three consecutive retryable attempt failures open the circuit for 15 seconds by default. After cooldown, one probe can close it on success or reopen it on failure. The chaos header skips the requested provider for that request. Once SSE output begins, mid-stream failure cannot safely restart on another model.
4. Forward the response or stream, account for reported usage and attempt nonblocking trace enqueue. The response path includes authentication, provider I/O and ledger updates. The trace writer and sampled shadow comparison run independently. A full queue or stopped process can lose telemetry. The queue holds 10,000 events per instance.
5. The refund app uses the same gateway for every model call. The application validates the lookup and refund tools and uses a conditional update from eligible to refunded. Repeating order 101 returns its existing state. Order 102 is expired. No payment system is connected.

## Data model

The schema is in core.setup. Relationships use application-level team IDs. The schema does not enforce foreign keys.

| Table | Key | Contents |
|---|---|---|
| teams | id | JSON configuration, cumulative tokens and estimated INR spend |
| keys | hash | SHA-256 digest of a random team key and team ID |
| prompts | team, name, v | Template body and live flag |
| jobs | id | Team, status, evaluation inputs and result JSON |
| orders | team, num | Mock order state scoped to the team |
| traces | id | JSON event including request ID, team, routing, latency, tokens and cost |
| comparisons | id | JSON summary of sampled primary and candidate calls |

The evaluation worker claims a queued job with a conditional status update. It uses a temporary team key to call the gateway, records accuracy, latency and estimated spend, then removes the key on normal cleanup. A stopped PostgreSQL worker can leave a job running. A production version needs leases and recovery.

## Trade-offs and operations

- Neon persists the tables across redeployments. SQLite WAL simplifies local setup. Switching storage does not copy existing data. The PostgreSQL adapter uses a small process-local pool. Synchronous queries can stall the event loop.
- The cache, rate windows, budget reservations, circuit state and queues are process-local. With multiple replicas, concurrent requests can exceed shared limits. At 10× traffic, measure database latency, provider throttling and queue saturation first. Move reservations into atomic shared transactions, RPM into a shared limiter, and traces to a durable broker with independent workers. Consider a tenant-scoped vector store if cache locality falls.
- A container may pause between requests. Background evaluations and trace delivery depend on process lifetime. For guaranteed execution, run supervised workers outside request-serving instances.
- The dashboard summarizes recent traces. The ledger also includes shadow traffic. MCP aggregates recorded primary traces for the previous day in Asia/Kolkata. Missing events or shadow costs can make the totals differ.
- The demo is an isolated static document using fictional data. It has no admin session, database reads, scripts or provider calls. Admin routes require the server's admin key. Public evaluation hooks separately allow team creation and can consume live quota. Restrict the evaluation window and enforce provider-side limits.
