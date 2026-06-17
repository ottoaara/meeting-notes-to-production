# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Project Overview

<!-- Describe what this project does and its primary goals -->

## Tech Stack

- **Python 3.11+** — `src/python/` — data processing / AI logic
- **Node.js (ESM)** — `src/node/` — runtime / API layer
- **Neo4j 5** — graph database (runs via Docker)
- **Brave Search MCP** — web search via MCP server
- **Anthropic Claude** — LLM backbone

## Development Commands

### Setup

```bash
# Copy env and fill in keys
cp .env.example .env

# Start Neo4j
docker compose up -d

# Python env
python -m venv .venv && source .venv/bin/activate
pip install -e ".[dev]"

# Node deps
cd src/node && npm install
```

### Run

```bash
# Python entry
python -m context_work

# Node entry
cd src/node && npm start

# Node dev (watch mode)
cd src/node && npm run dev
```

### Test

```bash
# Python
pytest

# Single Python test
pytest tests/python/test_foo.py::test_bar

# Node
cd src/node && npm test
```

### Lint / Format

```bash
# Python
ruff check src/python/ && ruff format src/python/

# Node
cd src/node && npm run lint
```

## Architecture

```
context_work/
├── src/
│   ├── python/context_work/   # Python package
│   └── node/src/              # Node.js entry and modules
├── tests/
│   ├── python/
│   └── node/
├── .claude/settings.json      # MCP server config (Brave + Neo4j)
├── docker-compose.yml         # Neo4j 5 with APOC plugin
└── .env                       # All secrets/connection strings (gitignored)
```

### MCP Servers

Configured in `.claude/settings.json`. Claude Code will auto-start them:

- **brave-search** — Brave Search API via `@modelcontextprotocol/server-brave-search`. Requires `BRAVE_API_KEY` in `.env`.
- **neo4j** — Neo4j query access via `@neo4j-labs/mcp-server-neo4j`. Connects to the local Docker instance.

### Neo4j

- Browser UI: `http://localhost:7474`
- Bolt: `bolt://localhost:7687`
- Default creds: `neo4j / password` (set in `docker-compose.yml` and `.env`)
- APOC plugin is enabled.

## Key Conventions

<!-- Add project-specific patterns as they emerge -->
