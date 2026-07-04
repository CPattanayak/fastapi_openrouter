# User Agentic System — OpenRouter + LangGraph + FastAPI + Keycloak

A standalone (no Modal) FastAPI app, organized as multiple routers/modules:
dynamic SQLAlchemy CRUD over Postgres, plus **three separate agent endpoints**
backed by OpenRouter — plain tool-calling, human-in-the-loop, and MCP Toolbox.
All endpoints are protected by **Keycloak JWT authorization**; Swagger's
Authorize button handles the full OAuth2 PKCE flow so you can test without
writing a single line of auth client code.

## Layout

```
app/
  main.py             FastAPI app: builds all graphs at startup, includes routers,
                       configures Swagger OAuth2 init for Keycloak
  auth.py             JWT validation dependency — validates Bearer tokens against
                       Keycloak's JWKS endpoint; exposes OAuth2AuthorizationCodeBearer
                       for Swagger's Authorize button
  dependencies.py     Request -> app.state graph getters (used by Depends())
  db/
    models.py         SQLAlchemy User model
    session.py        lazy engine/session init (reads DATABASE_URL)
    crud.py           dynamic query builder: any combo of fields for search/update
  agent/
    tools.py          LangChain @tool defs: create_user / search_user / update_user
    graph_simple.py   Module 1: agent -> tools_condition -> ToolNode -> END
    graph_hitl.py     Module 2: agent -> {human_review, tools, END}
                       Postgres-checkpointed; interrupt() pauses mutating tool calls
    graph_mcp.py      Module 3: same shape as Module 1, tools from MCP Toolbox
    human_loop.py     Shared interrupt()/routing/run+resume helpers for graph_hitl.py
    checkpointer.py   Postgres-backed LangGraph checkpointer (psycopg v3 pool)
  routers/
    users.py          POST /create, GET /search, PUT /update
    agent_simple.py   POST /agent             (Module 1: no confirmation)
    agent_hitl.py     POST /agent-hitl        (Module 2: human-in-the-loop)
                      POST /agent-hitl/resume
    agent_mcp.py      POST /agent-mcp         (Module 3: MCP Toolbox tools)
keycloak/
  realm-export.json   Auto-imported by Keycloak on first start:
                       realm "agentic", public client "agentic-swagger",
                       test user testuser/testpass
Dockerfile
toolbox.Dockerfile    MCP Toolbox sidecar (downloads binary, runs tools.yaml)
entrypoint.sh         envsubst resolves DB_* vars before toolbox reads tools.yaml
docker-compose.yml    postgres + toolbox + keycloak + api
tools.yaml            MCP Toolbox SQL tool definitions (flat kind: format, v0.27+)
.do/app.yaml          DigitalOcean App Platform spec
requirements.txt
.env.example
```

## Authentication — Keycloak JWT

Every endpoint (except `GET /health`) requires a valid Keycloak Bearer token
in the `Authorization: Bearer <token>` header.

### How it works

```
Browser / Client
      │
      │  1. GET /docs  →  Swagger UI loads
      │  2. Click 🔒 Authorize
      │  3. Redirect to Keycloak login (http://localhost:8080/realms/agentic/...)
      │  4. Login: testuser / testpass
      │  5. Keycloak issues JWT (RS256-signed)
      │  6. Swagger stores token, injects it into every request
      │
      ▼
FastAPI  app/auth.py
      │  get_current_user(token=Depends(oauth2_scheme))
      │     fetches JWKS from Keycloak (cached, with key-rotation retry)
      │     validates RS256 signature + expiry
      │     returns decoded payload (sub, email, realm_access, ...)
      │
      ▼  (on success)
   Router handler runs normally
```

### Why two Keycloak URLs

`app/auth.py` uses two environment variables:

| Variable | Default | Used for |
|---|---|---|
| `KEYCLOAK_INTERNAL_URL` | `http://keycloak:8080` | JWKS fetch inside Docker (container-to-container) |
| `KEYCLOAK_EXTERNAL_URL` | `http://localhost:8080` | Swagger Authorize button URLs (browser-facing) |

Inside Docker, containers reach each other by service name (`keycloak`).
Browsers have no idea what `keycloak` means — they need `localhost:8080`.
In production with a real domain both would be the same URL.

### Default test credentials

| Field | Value |
|---|---|
| Keycloak admin UI | http://localhost:8080 — `admin` / `admin` |
| API test user | `testuser` / `testpass` |
| Realm | `agentic` |
| Swagger client | `agentic-swagger` (public, PKCE) |

## Endpoints

All endpoints except `/health` return `401 Unauthorized` without a valid Bearer token.

### CRUD (`app/routers/users.py`)
- `POST /create` `{"name": "...", "address": "...", "email": "...", "phone": "..."}`
- `GET /search?name=...&phone=...` — any subset of `id, name, address, email, phone`
- `PUT /update` `{"lookup": {"email": "x@y.com"}, "data": {"phone": "999..."}}`

### Module 1 — plain tool-calling (`app/routers/agent_simple.py`)
- `POST /agent` `{"prompt": "add user chandan, email chandan@x.com, phone 9876543210"}`
  The LLM picks one of `create_user`/`search_user`/`update_user` via real OpenAI-style
  tool-calling and runs it **immediately**, no confirmation step.

### Module 2 — human-in-the-loop (`app/routers/agent_hitl.py`)
- `POST /agent-hitl` `{"prompt": "add user chandan, email chandan@x.com, phone 9876543210"}`
  If the model picks a **mutating** tool (`create_user`/`update_user`), execution
  pauses via LangGraph's `interrupt()`:
  ```json
  {"result": {"status": "needs_confirmation", "thread_id": "1a2b...",
              "tool": "create_user", "arguments": {"name": "chandan", ...},
              "question": "Confirm running 'create_user' with {...}?"}}
  ```
  `search_user` (read-only) skips confirmation and returns `status: "done"` directly.
- `POST /agent-hitl/resume` `{"thread_id": "1a2b...", "approved": true}`
  Resumes from Postgres-persisted state and executes (or skips) the tool call.
  `thread_id` is auto-generated (uuid4) if not supplied; pause survives restarts.

### Module 3 — MCP Toolbox (`app/routers/agent_mcp.py`)
- `POST /agent-mcp` `{"prompt": "add user chandan, email chandan@x.com, phone 9876543210"}`
  Same routing as `/agent` but tools come from the **MCP Toolbox for Databases**
  sidecar (`tools.yaml`). SQL lives in `tools.yaml`; MCP Toolbox handles connection
  pooling and OpenTelemetry observability.

### Meta
- `GET /health` — returns `{"status": "ok", "mcp_toolbox": "connected"|"unavailable"}` *(no auth required)*

Interactive API docs at `/docs` — the 🔒 **Authorize** button handles the full Keycloak login flow.

## Architecture

### Overall request flow

```mermaid
flowchart TB
    Browser["Browser / Client"]

    subgraph Auth["Keycloak (port 8080)"]
        KC["realm: agentic\nclient: agentic-swagger\nJWKS endpoint"]
    end

    subgraph FastAPI["FastAPI app (port 8000)"]
        AuthDep["app/auth.py\nget_current_user()\nvalidates JWT via JWKS"]
        Users["/create  /search  /update"]
        Simple["/agent"]
        Hitl["/agent-hitl  /agent-hitl/resume"]
        McpR["/agent-mcp"]
    end

    OpenRouter["OpenRouter API"]

    subgraph PyTools["Module 1 & 2 tools (app/agent/tools.py)"]
        T["create_user / search_user / update_user\n(SQLAlchemy parameterized SQL)"]
    end

    subgraph McpStack["Module 3 tools (MCP Toolbox)"]
        TB["MCP Toolbox binary\n(tools.yaml  port 5000)"]
    end

    DB[("Postgres\nusers table")]
    CkptDB[("Postgres\ncheckpoints\n(HITL only)")]

    Browser -->|"1. login"| KC
    KC -->|"2. JWT"| Browser
    Browser -->|"3. Bearer token"| AuthDep
    AuthDep -->|"4. validates via JWKS"| KC
    AuthDep --> Users & Simple & Hitl & McpR

    Users --> T --> DB
    Simple & Hitl --> OpenRouter -.tool call.-> T
    McpR --> OpenRouter -.tool call.-> TB --> DB
    Hitl <-.persist/resume.-> CkptDB
```

### Module 1 — plain tool-calling (`/agent`)

```mermaid
flowchart LR
    Start(["POST /agent\n{prompt}"]) --> Auth["auth.py\nvalidate JWT"]
    Auth --> Agent["agent node\nChatOpenAI.bind_tools\npicks ONE tool + args"]
    Agent -->|"tool_calls"| ToolNode["ToolNode\n@tool SQLAlchemy functions"]
    Agent -->|"no tool_calls"| End1(["END"])
    ToolNode --> End2(["END\ntool_used, arguments, output"])
```

### Module 2 — human-in-the-loop (`/agent-hitl`)

```mermaid
flowchart TB
    Start(["POST /agent-hitl\n{prompt, thread_id?}"]) --> Auth["auth.py\nvalidate JWT"]
    Auth --> Agent["agent node\npicks ONE tool + args"]
    Agent --> Route{"route_after_agent"}
    Route -->|"search_user"| ToolNode["ToolNode"]
    Route -->|"create_user\nupdate_user"| Review["human_review\ninterrupt()"]
    Route -->|"no tool_calls"| End1(["END: done"])

    Review -.->|"PAUSES — state saved\nto Postgres checkpoints"| Pause(["needs_confirmation\nthread_id, tool, arguments"])
    Pause -.->|"POST /agent-hitl/resume\n{thread_id, approved}"| Review

    Review -->|"approved"| ToolNode --> End2(["END: done"])
    Review -->|"rejected"| End3(["END: done\n(no DB write)"])
```

### Module 3 — MCP Toolbox (`/agent-mcp`)

```mermaid
flowchart LR
    Start(["POST /agent-mcp\n{prompt}"]) --> Auth["auth.py\nvalidate JWT"]
    Auth --> Agent["agent node\nbind_tools(mcp_tools)"]
    Agent -->|"tool_calls"| ToolNode["ToolNode\nHTTP → toolbox:5000 → Postgres"]
    Agent -->|"no tool_calls"| End1(["END"])
    ToolNode --> End2(["END\ntool_used, arguments, output"])
```

### Module comparison

| | `/agent` | `/agent-hitl` | `/agent-mcp` |
|---|---|---|---|
| **Auth** | ✓ Keycloak JWT | ✓ Keycloak JWT | ✓ Keycloak JWT |
| **Tools source** | `app/agent/tools.py` SQLAlchemy | same | `tools.yaml` MCP Toolbox |
| **SQL lives in** | Python | Python | `tools.yaml` |
| **Connection pool** | SQLAlchemy | SQLAlchemy | MCP Toolbox |
| **Human confirmation** | ✗ | ✓ `interrupt()` | ✗ |
| **State persistence** | ✗ | Postgres checkpoints | ✗ |
| **Thread ID** | ✗ | ✓ auto uuid4 | ✗ |
| **Observability** | manual | manual | built-in OpenTelemetry |

## Quick start

### With Docker Compose (recommended)

```bash
cp .env.example .env
# Edit .env: set OPENROUTER_API_KEY at minimum

docker compose up --build
```

Services that start:
- `postgres` on port 5432
- `keycloak` on port 8080 (first start imports `keycloak/realm-export.json`)
- `toolbox` on port 5000
- `api` on port 8000

Then open http://localhost:8000/docs, click 🔒 **Authorize**, log in as
`testuser` / `testpass`, and all endpoints are ready to test.

### Locally (without Docker)

```bash
cp .env.example .env
pip install -r requirements.txt
export $(cat .env | xargs)

# Start MCP Toolbox binary separately:
./toolbox --tools-file tools.yaml

uvicorn app.main:app --reload
```

Keycloak must be running and reachable at `KEYCLOAK_INTERNAL_URL` for JWT
validation to work. For local dev without Keycloak, temporarily remove
`Depends(get_current_user)` from the routers.

## Environment variables

```bash
# Postgres
DATABASE_URL=postgresql://agentic:agentic@localhost:5432/agentic
DB_HOST=localhost
DB_PORT=5432
DB_NAME=agentic
DB_USER=agentic
DB_PASS=agentic

# MCP Toolbox
TOOLBOX_URL=http://localhost:5000

# OpenRouter
OPENROUTER_API_KEY=sk-or-xxxxxxxxxxxxxxxx
OPENROUTER_MODEL=qwen/qwen-2.5-7b-instruct

# Keycloak
KEYCLOAK_ADMIN=admin
KEYCLOAK_ADMIN_PASSWORD=admin
KEYCLOAK_REALM=agentic
KEYCLOAK_CLIENT_ID=agentic-swagger
KEYCLOAK_EXTERNAL_URL=http://localhost:8080   # browser-facing (Swagger Authorize button)
# KEYCLOAK_INTERNAL_URL is set automatically to http://keycloak:8080 inside Docker
```

## Deploy to DigitalOcean

### Option A: App Platform

1. Push this repo to GitHub/GitLab.
2. Edit `.do/app.yaml`: set `github.repo` to your repo.
3. Set `DATABASE_URL`, `OPENROUTER_API_KEY`, and Keycloak vars as encrypted
   secrets in the App Platform dashboard (Settings → App-Level Environment Variables).
4. Deploy:
   ```bash
   doctl apps create --spec .do/app.yaml
   ```

For production Keycloak, deploy it separately (e.g. on a dedicated Droplet or
a managed identity service), set `KEYCLOAK_EXTERNAL_URL` to its public HTTPS
URL, and update the `agentic-swagger` client's redirect URIs to match your
deployed API domain.

### Option B: Droplet

```bash
docker compose up --build -d
```

Add Caddy or nginx in front for TLS. Update `KEYCLOAK_EXTERNAL_URL` and the
Keycloak client's redirect URIs to your real domain before going to production.

## Notes

- **Auth in production**: tighten `options={"verify_aud": False}` in `app/auth.py`
  to `options={"verify_aud": True}` and set `audience=KEYCLOAK_CLIENT_ID` once
  your Keycloak client is configured to include the audience claim.
- **Key rotation**: `_fetch_jwks()` is cached per process. If Keycloak rotates
  keys and a JWT has an unknown `kid`, the cache is cleared and retried once
  automatically.
- **Adding a new module**: new `app/agent/graph_*.py` + `app/routers/*.py` +
  a slot in `main.py` lifespan + a getter in `dependencies.py`. Add
  `Depends(get_current_user)` to any new endpoint to keep it protected.
- **Tool routing accuracy**: `qwen/qwen-2.5-7b-instruct` is a cheap default.
  Swap `OPENROUTER_MODEL` for a stronger model if routing accuracy matters more
  than cost. All DB writes go through parameterized SQLAlchemy — the LLM only
  decides *which* tool and arguments to use, never generates SQL.
