# n8n CI Triage Agent

An automated CI failure triage system that watches GitHub Actions for failed runs, fetches and analyzes the failure logs using an LLM, checks the failure against a history of past incidents, and posts a plain-language diagnosis to Slack — all without manual intervention.

## What it does

When a GitHub Actions workflow fails, this system automatically fetches the failure logs, extracts the relevant error output, and uses an LLM agent to diagnose the likely root cause and suggest a fix. It cross-references the failure against a small history of previously logged incidents to surface recurring patterns, then posts a concise summary to Slack — turning what would normally be a few minutes of manually digging through CI logs into an instant, readable diagnosis.

## Architecture

```
GitHub Actions (failed run)
        │
        ▼
GitHub Webhook (workflow_run: completed, conclusion: failure)
        │
        ▼
n8n (Webhook Trigger → IF filter → AI Agent)
        │
        ▼
MCP Server (Python, FastMCP)
   ├── get_failed_run_logs    → fetches & extracts errors from GitHub Actions logs
   ├── search_past_incidents  → keyword-matches against logged incident history
   └── log_incident           → records a resolved incident for future matching
        │
        ▼
LLM (via n8n AI Agent node) → diagnosis + suggested fix
        │
        ▼
Slack (posted via Incoming Webhook)
```

**Flow in plain terms:** GitHub notifies n8n the moment a workflow run finishes. An IF node filters out everything except genuine failures. The AI Agent node then uses tools exposed by a custom MCP server — running in its own Docker container — to fetch the actual failure logs from GitHub's API, check for similar past incidents, and produce a summary. That summary is posted to a Slack channel.

## Tech stack

- **n8n** — workflow orchestration, webhook handling, AI Agent node
- **MCP (Model Context Protocol)** — Python SDK (`mcp[cli]`), exposing tools over SSE transport
- **Docker Compose** — running n8n and the MCP server as networked containers
- **GitHub Actions API** — fetching workflow run logs
- **Slack Incoming Webhooks** — notification delivery
- **Python** (`httpx`, `zipfile`) — log fetching and parsing

## Setup

### Prerequisites
- Docker and Docker Compose
- A GitHub repository with Actions enabled
- A GitHub fine-grained Personal Access Token (Contents, Actions, Workflows: read/write)
- A Slack workspace with an Incoming Webhook configured
- (For local development) [ngrok](https://ngrok.com) or another tunnel, since GitHub needs a public URL to deliver webhooks

### 1. Clone and configure
```bash
git clone https://github.com/VenkyPatelBonagiri/n8n-ci-triage-agent.git
cd n8n-ci-triage-agent
cp .env.example .env
```
Edit `.env` and add your GitHub token:
```
GITHUB_TOKEN=your_github_personal_access_token_here
```

### 2. Start the containers
```bash
docker compose up -d --build
```
This starts:
- `n8n` on `http://localhost:5678`
- `mcp-server` on `http://localhost:8000` (SSE endpoint at `/sse`)

### 3. Expose n8n publicly (for the GitHub webhook)
```bash
ngrok http 5678
```
Copy the forwarding URL ngrok gives you.

### 4. Configure the workflow in n8n
- Import `CI_Triage_Agent_n8n_worflow.json` (or build the workflow: Webhook Trigger → IF (action=completed AND conclusion=failure) → Set → AI Agent with MCP Client Tool + Chat Model → HTTP Request to Slack)
- Point the MCP Client Tool node at `http://mcp-server:8000/sse`
- Publish the workflow to get a production webhook URL

### 5. Add the webhook to your GitHub repository
Repo → Settings → Webhooks → Add webhook:
- Payload URL: your ngrok/production n8n webhook URL
- Content type: `application/json`
- Events: **Workflow runs** only

### 6. Add your Slack Incoming Webhook URL
Create one at [api.slack.com/apps](https://api.slack.com/apps) → Incoming Webhooks, and use it in the HTTP Request node at the end of the n8n workflow.

## The debugging journey

This project's real value wasn't the initial setup — it was diagnosing a chain of realistic, layered infrastructure issues along the way. Briefly, in the order they were found:

1. **MCP SDK breaking change** — a fresh `pip install mcp[cli]` pulled the newly released v2.0.0 SDK, which renamed `FastMCP` and restructured imports. Fixed by pinning to `mcp[cli]>=1.9.0,<2`.
2. **Auth header surviving a redirect** — GitHub's Actions logs endpoint responds with a signed redirect to blob storage; the client was forwarding the `Authorization` header onto that second request, which the pre-signed URL rejected. Fixed by manually handling the redirect (`follow_redirects=False`) and stripping the auth header on the second hop.
3. **Environment variable propagation bugs** — a token pasted directly into `docker-compose.yml`'s `${...}` syntax (instead of referencing the variable name) silently resolved to an empty string, with no clear error beyond a generic Compose warning. Diagnosed by comparing `docker compose config` output against the raw `.env` file.
4. **MySQL host restrictions in CI** — GitHub Actions service containers reach the app over a Docker bridge IP, not `localhost`, and MySQL's default root account only permits `localhost` connections — producing an `Access denied for user 'root'@'172.18.0.1'` error. Fixed with `MYSQL_ROOT_HOST: '%'`.
5. **Schema validation failures** — an empty CI database meant Hibernate's schema validation failed on startup (`missing table [categories]`). Resolved by switching to an H2 in-memory database for tests, which builds its schema automatically from the JPA entities.
6. **JWT bean creation failure** — the H2 test profile didn't carry over the app's JWT configuration (`app.jwt.secret`, `app.jwt.expiration`), causing Spring's dependency injection to fail before the app context could even start. Fixed by adding matching test-scoped properties.
7. **Webhook delivery semantics** — GitHub sends a `workflow_run` webhook twice per run (`action: requested`, then `action: completed`); the workflow needed an explicit filter on both `action` and `conclusion` to avoid triaging runs that hadn't finished yet.

Each of these was a genuine "why doesn't this work" investigation rather than a scripted setup step — the agent itself was used at several points to help diagnose its own pipeline's failures, which was a fun bit of dogfooding.

## Known limitations

- **`search_past_incidents` uses simple keyword overlap, not semantic search.** It matches on shared words (5+ characters) between the current error and logged incidents, which can produce both false positives (unrelated incidents sharing a common word like "database") and false negatives (semantically similar failures with no literal word overlap). A natural next step would be embedding-based similarity search instead of literal keyword matching.
- **ngrok is a local-development bridge, not a production setup.** It works well for demoing and testing, but a real deployment would need n8n hosted somewhere with a stable public URL (e.g., a small VPS or n8n's own cloud hosting) rather than a tunnel that changes URL on every restart.
- **Incident history is a flat JSON file**, not a database — fine for a portfolio-scale project, but wouldn't scale to a team with a high volume of CI failures.
- **The GitHub token is broadly scoped** (read/write across Contents, Actions, Workflows) for development convenience; a production setup would narrow this per the principle of least privilege.

## License

MIT
