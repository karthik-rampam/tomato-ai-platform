# Tomato AI Platform V2 · Gemini + Groq

A team-scoped, OpenAI-compatible gateway with routing, failover, local MiniLM caching, prompt evaluation and a tool-calling refund agent.

## Browser chat

On Windows with Python 3.12, extract the ZIP and double-click **Start-Tomato.bat**. On other platforms, install requirements, run `python encoder_setup.py` and then run `python dashboard.py`. Choose simulation or live, connect with the session admin key, create a team and open **Chat**. A new team key is filled in automatically. For an existing team, supply its key in the tab. No provider credentials are sent by the browser.

Gemini, Groq and Auto maintain separate in-memory conversations. The browser sends up to ten previous exchanges to /v1/chat/completions. Streaming bypasses cache. New chat resets the selected thread. Changing the key clears all threads. Refund Agent uses POST /api/refund with team bearer authorization and JSON {"order_id":101} or {"order_id":102}. Each tool round calls the gateway. The response includes the final mock state, provider sequence, usage, fallback flag and trace IDs. The displayed time is browser elapsed time. No real money moves.

**Windows users** — start with [START-HERE.txt](START-HERE.txt) for the guided demo, hidden key prompts, provider checks, agent commands and troubleshooting. Neither an OpenAI account nor an OpenAI API key is needed. The OpenAI-compatible URL paths belong to Google and Groq.

A single-host Python 3.12 implementation of a team-scoped Chat Completions gateway. Demo mode runs two deterministic HTTP simulators. Live mode calls Gemini and Groq. The simulators prove protocol and orchestration behavior. Local live acceptance passed for Gemini and Groq, including automatic routing, bidirectional fallback, evaluation hooks and blocked topics. Estimated prices are illustrative. Docker builds and hosted deployment remain unverified.

## Start locally

From the extracted tomato directory, install Python 3.12 and run in PowerShell.

```powershell
py -3.12 -m venv .venv
.venv\Scripts\python -m pip install -r requirements.txt
.venv\Scripts\python encoder_setup.py
$env:ADMIN_KEY = [guid]::NewGuid().ToString("N")
$env:ADMIN_KEY
$env:DEMO = "1"
$env:EVAL_HOOKS = "1"
.venv\Scripts\python main.py
```

On Linux or macOS use the following commands.

```sh
python3.12 -m venv .venv
. .venv/bin/activate
pip install -r requirements.txt
python encoder_setup.py
export ADMIN_KEY=$(python -c 'import secrets; print(secrets.token_urlsafe(32))')
echo "$ADMIN_KEY"
DEMO=1 EVAL_HOOKS=1 python main.py
```

Open http://127.0.0.1:8080 and connect with ADMIN_KEY. Under Teams & keys choose Create team and copy the returned api_key. Team IDs appear in the table. Save settings replaces the displayed form fields for the supplied ID. The HTTP update API accepts partial settings. Keys are shown at creation and stored as SHA-256 digests. Revoke a key using the original value. Use an isolated directory or DB path for each environment.

### Live acceptance

Start with [Google AI Studio](https://aistudio.google.com/apikey) and [Groq Console](https://console.groq.com/keys). Confirm the selected model is available under your account limits. Review [Google pricing](https://ai.google.dev/gemini-api/docs/pricing) and [Groq limits](https://console.groq.com/docs/rate-limits). Use synthetic data. Actual billing depends on the account. No free-only billing enforcement is provided.

Run `python start_live.py` for interactive launch with hidden prompts. This generates a session admin key and disables test hooks. In another terminal run `python live_check.py` and paste the team key. Use `python chat.py auto "Say hello"` to try a prompt. Run `python check_adapters.py` for offline fixture tests only.

Alternatively use the manual configuration below with main.py.

Set ADMIN_KEY, GEMINI_API_KEY and GROQ_API_KEY in a secret manager or environment. Set DEMO=0, restart and create a team. Default model IDs are gemini-3.1-flash-lite and qwen/qwen3.8-27b. Override GEMINI_MODEL and GROQ_MODEL to match your accounts. Configure INR_PER_MILLION with your contracted input and output rupee prices per million tokens, e.g. `{"gemini":[13,52],"groq":[51,68]}`. These are illustrative. The ledger uses flat rates, excluding tax, cached-input discounts and tiered pricing.

In another terminal in the same directory set TEAM_KEY to the issued key and run `python live_check.py`. This uses real provider quota and rejects simulated mode or a fallback during either provider check. Run the agent separately with `python agent.py 101` or `python agent.py 102`. On Windows use `.venv\Scripts\python` and set `$env:TEAM_KEY` in the second terminal. Use the same DB path. The agent reads a mock orders table, checks tool names and order IDs and conditionally changes eligible to refunded exactly once. Order 102 is expired. Each returned trace ID should appear in Overview. No real payments are made.

### HTTP contract

These examples use bash. EVAL_HOOKS=1 enables unauthenticated provisioning and request-local failure injection. Keep this flag off outside a controlled evaluation window. Even limited keys can generate actual charges.

```sh
URL=http://127.0.0.1:8080
curl "$URL/api/eval/providers"
export TEAM_KEY=$(curl -fsS -X POST "$URL/api/eval/team" -H 'Content-Type: application/json' -d '{"rpm":120,"budget_inr":50,"blocked_topics":["gambling"]}' | python -c 'import sys,json;print(json.load(sys.stdin)["api_key"])')
curl -N "$URL/v1/chat/completions" -H "Authorization: Bearer $TEAM_KEY" \
  -H 'Content-Type: application/json' -H 'X-Tomato-Chaos: fail-provider=gemini' \
  -d '{"model":"auto","stream":true,"messages":[{"role":"user","content":"Say hello"}]}'
```

GET /api/eval/providers returns {"providers":["gemini","groq"]}. POST /api/eval/team also accepts an empty body and returns only api_key. For OpenAI-compatible clients use base_url http://127.0.0.1:8080/v1 and the team key. Function tools and SSE deltas pass through. The supported subset uses n=1, default completion cap 512 and temperature zero for ordinary non-stream calls. Set Cache-Control: no-cache to bypass cache. X-Request-ID, X-Tomato-Provider, X-Tomato-Mode and X-Tomato-Cache identify responses. Non-stream responses include X-Tomato-Cost-INR.

Use X-Tomato-Route: refund with routes {"refund":"quality"} for an override. Provider IDs and configured model names prefer that target. Every unknown model uses the route or team policy. Cheapest ranks equal-weight input and output tariffs. Fastest uses exponential moving average latency with 20% weight on each new success. Quality prefers Gemini by operator choice. The ab policy randomly assigns requests 50/50 and reports metrics by assigned arm including fallbacks. This is request-level randomization.

### Registry and eval walkthrough

Create two versions of the same prompt in Prompts & evaluations. Save "Label {{case}}" first. Next save "Classify {{case}} as approve if damaged, otherwise deny. Reply with one label." Compare [1,2] on the sample dataset. A background worker runs each case through the gateway on both models with caching disabled. Accuracy uses trimmed case-insensitive exact matches. Failed or rerouted cases count as errors and receive no credit. Demo replies intentionally distinguish these templates to test scoring. They provide no evidence about real model quality.

Promote version 2 and send this body to /v1/chat/completions with team authorization.

```json
{"model":"auto","prompt":{"name":"support","variables":{"case":"damaged"}}}
```

Add "version":1 inside prompt for a pinned request. The first version starts live. Promotion changes all live flags for one team and name in one SQL statement.

Admin routes take Authorization: Bearer with ADMIN_KEY. GET /admin returns the dashboard. POST /admin/team accepts rpm, token_budget, budget_inr, policy, routes, blocked_topics, threshold and ttl in seconds. POST /admin/update adds team to that body. POST /admin/key takes team and /admin/revoke also takes api_key. POST /admin/prompt takes team, name and body. POST /admin/promote takes team, name and version. POST /admin/run takes team, name, versions and dataset containing variables and expected per case.

### How the system behaves

* The gateway owns port 8080. It forwards management calls to the control service on loopback 8081. The eval process consumes persisted jobs. The trace process consumes a bounded 10,000-event multiprocessing queue. A simulator on loopback 8082 runs only in demo mode. SQLite WAL stores configuration, balances, jobs, mock orders and traces. Only the gateway should be exposed.
* The hot path authenticates, checks a per-key rolling 60-second window, resolves prompts, enforces policy, checks cache and reserves funds before provider I/O. It settles usage before queuing metadata with put_nowait. Trace storage is asynchronous and can lose events on saturation or process loss. The ledger is authoritative. Dashboard metrics summarize the latest 10,000 traces. The 100 newest are listed. Team balances are cumulative.
* Three consecutive retryable attempt failures open the provider circuit for 15 seconds. One probe is admitted after cooldown. Success resets the breaker and a failed probe reopens it. A provider gets at most two attempts separated by 80 ms. Timeout, 429 and server errors trigger failover. Chaos skips only the specified provider without poisoning global state. After SSE begins an interruption terminates the stream with an error to avoid concatenating answers.
* Budget holds use serialized input bytes plus framing allowance and an output cap. Small budgets may reject early. Concurrent holds live in the single gateway event loop. Settlement uses reported prompt, completion and total tokens, including repair calls. A cache hit costs zero. A timeout or truncated stream with no provider usage cannot be reconciled locally. Byte estimates do not guarantee exact limits for multimodal inputs. Limits are lifetime caps until raised.
* Email, phone, Aadhaar and PAN patterns are replaced recursively before forwarding. Unicode decimal matching covers Hindi digits. Traces omit payloads and keys. Blocked topics are case-insensitive literal substrings. These rules can miss obfuscation and are not full PII detection. JSON Schema uses response_format.type=json_schema and json_schema.schema. Ordinary text responses get one repair attempt then 422. Schema streams, schema plus tools and reference schemas are unsupported.
* MiniLM runs on CPU in one executor thread. The tokenizer and quantized ONNX model produce mean-pooled, L2-normalized 384-dimensional vectors. Each bounded in-memory bucket holds up to 64 entries and uses cosine similarity. Routing, team, configuration and protected terms partition the cache. Literal-only guards cover negation, unsupported characters and several context-sensitive terms. Very short delivery questions normalize shipping to delivery. Only English paraphrases preserving conservative content anchors are candidates. This favors precision at the expense of recall. A score is not a correctness guarantee. Tools, streams, structured output, redacted data, multi-turn requests and certain dynamic terms bypass the cache. Default threshold 0.95, TTL 300 seconds. Saved tokens estimate avoided usage from the previous answer.
* Shadow traffic defaults off. Set shadow_pct on a team to 1–100 to sample eligible single-turn uncached text. A bounded set of eight asynchronous tasks shares the event loop. A candidate gets one attempt without fallback or tools, consuming the key RPM and team budget. The comparison report retains only request IDs and metrics, including normalized text equality, estimated prices, latency and candidate status. It does not assess accuracy. Full capacity skips sampling. Live sampling sends data to another provider. The dashboard trace metrics cover primary calls. The ledger includes candidate costs too. MCP sums primary traces only.
* At 10× traffic the single SQLite writer, synchronous DB calls and shared file will cause contention. Rate windows and reservations are process-local. Before adding replicas move reservations and RPM to atomic shared operations, balances to a transactional database, traces to a durable broker and separate store, and cache vectors to tenant-filtered storage. Add retention, worker supervision, production authentication, schema resource limits and TLS. Do not run multiple gateways on a shared DB.

### Verification and measured performance

Stop the local server before running tests. `python verify.py` starts its own processes and temporary DB. It checks invalid credentials, blocked topics, Hindi digits, PII, budgets, concurrent reservations, RPM, cache isolation, threshold and expiry, retries, timeout, breaker recovery, SSE tool calls, both chaos targets, schema repair, refund state and traces, promotion, evals, A/B metrics and a 50-stream burst.

| Local simulator workload | Result |
|---|---:|
| Completed streams with usage and DONE | 50/50 |
| Wall time for burst | 328 ms |
| p95 gateway request duration including upstream | 129.669 ms |
| p95 measured gateway overhead | 12.731 ms |

The Windows V2 integration run used simulated upstreams, four events per stream and 5 ms sleeps. The gateway measured short durations with time.perf_counter(). The measured p95 overhead was 37.269 ms below the 50 ms target. Per request, subtract the upstream HTTP span from handler duration and add back SSE parsing and forwarding time. Take the 48th sorted value. This excludes provider/network wait and scheduling inside upstream reads. It excludes client connection setup, queue insertion and final socket flush. It is a local instrumentation result, not a production latency guarantee.

Streaming bypasses embedding inference. The 129.669 ms figure includes the simulated provider. The target applies to gateway overhead only.

Optional browser test: install playwright and Chromium with `pip install playwright` and `python -m playwright install chromium`, then run `python ui_check.py`. CHROMIUM may point to an existing executable. The browser test checks hooks disabled, login, team creation, versions and the comparison table.

Optional MCP: install `pip install mcp==1.29.0 tzdata`. Configure a trusted local stdio client to run `python spend_mcp.py` with DB set to the absolute SQLite path. The single read-only tool top_spender_yesterday aggregates the preceding calendar day in Asia/Kolkata from available traces. Run `python check_mcp.py` for a real stdio client test with seeded records.

### Container

```sh
docker build -t tomato .
docker run --rm -p 127.0.0.1:8080:8080 -v tomato-data:/data -e ADMIN_KEY -e DEMO=1 -e EVAL_HOOKS=1 tomato
```

For live use remove DEMO and supply both provider secrets. Put the gateway behind HTTPS and restrict /admin and evaluation routes. To run the agent in a running container use docker exec with TEAM_KEY passed via environment. The agent requires access to the same mock DB. No public repository or hosted instance is created by these commands.

## Architecture

~~~mermaid
flowchart TD
 Agent[Refund agent] --> Gateway
 Chat[Browser chat] --> Gateway
 Admin[Admin UI] --> Control[Control service]
 Control --> DB[(SQLite WAL)]
 Eval[Evaluation worker] --> Gateway
 Gateway --> DB
 Gateway --> Cache[Local MiniLM cache]
 Gateway --> Providers[Gemini and Groq]
 Gateway --> Queue[Bounded event queue]
 Queue --> Writer[Trace writer]
 Writer --> DB
 Gateway -. Sample .-> Shadow[Shadow task]
 Shadow --> Providers
 Shadow --> Queue
~~~

## Model attribution

The local package includes unmodified tokenizer.json and onnx/model_quint8_avx2.onnx from [sentence-transformers/all-MiniLM-L6-v2](https://huggingface.co/sentence-transformers/all-MiniLM-L6-v2/tree/1110a243fdf4706b3f48f1d95db1a4f5529b4d41), released under Apache 2.0. See MINILM-LICENSE.txt. Git checkouts and Docker builds use encoder_setup.py to retrieve and verify the same assets. Target Python 3.12 on x86-64 with AVX2.
