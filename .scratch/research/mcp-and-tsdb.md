# Research: MCP and time-series DB choice (as of 2026-12-06)

Primary sources only (official docs, specs, repos, package indexes). Each claim carries its source in brackets; the URL list is at the bottom.

## Key takeaways for the plan

1. MCP spec: the **current revision is `2026-07-28`**. It drops the `initialize` handshake and sessions, and every request carries its protocol version. `2025-11-25` and earlier are the "legacy" revisions [S1][S3].
2. SDK: use `mcp` (PyPI, **v2.3.0**, 2026-10-02). The v2 SDK renamed `FastMCP` to **`MCPServer`** (`from mcp.server import MCPServer`), and the old import path is gone. Pin `mcp>=2,<3` [S4][S5][S6].
3. Transports: **stdio** for a local client such as Claude Desktop or Claude Code, **Streamable HTTP** (`/mcp`, default port 8000) for anything deployed. Don't build anything new on SSE [S2][S8].
4. Tools get their input schema from type hints and their output schema from the return annotation. Return Pydantic models from tools so they return typed, validated `structured_content` [S7].
5. Test MCP tools in memory with `async with Client(mcp) as c` plus pytest-anyio. You don't need a subprocess or a port [S9].
6. Clients: Claude Code needs a paid plan or an API key. Claude Desktop can run local servers as desktop extensions. A **local model can act as the agent** through LM Studio (an MCP host) or goose (Apache-2.0) with Ollama [S10][S11][S12][S13][S14].
7. TimescaleDB: hypertables are Apache-2.0. **Continuous aggregates, columnstore (compression), retention policies and jobs are TSL ("Community Edition")**. TSL is free to self-host and only bans offering it as a DBaaS. The default Docker images ship the Community build, so they're fine for a personal project [S15][S17].
8. Image: `timescale/timescaledb:latest-pg18` (Alpine, light) or `timescale/timescaledb-ha:pg18` (includes Toolkit). Pin a tag; there is no `latest` [S17][S18]. TimescaleDB is at **2.32.2** and supports PG 16–18 [S16].
9. Resume angle: **TimescaleDB on Postgres** best shows schema and SQL design (hypertables, segmentby, CAGG rollups, retention) and stays plain SQL that's easy to test. Plain Postgres with pg_partman shows the most raw engineering. InfluxDB 3 Core and VictoriaMetrics are the easiest to stand up but hide the schema work.
10. Testing: testcontainers-python **4.15.0**. Pass `PostgresContainer("timescale/timescaledb:latest-pg18")`; there's no dedicated Python Timescale module. It works on GitHub Actions `ubuntu-latest`, which ships Docker 28 [S25][S26][S27][S28].

---

## 1. Model Context Protocol

### Spec version
- Version IDs are `YYYY-MM-DD` dates marking the last backwards-incompatible change. "The current protocol version is 2026-07-28." [S1]
- In 2026-07-28, every request declares its version in `_meta` (`io.modelcontextprotocol/protocolVersion`). On HTTP the same value also goes in the `MCP-Protocol-Version` header. A `server/discover` RPC returns the versions the server supports. Servers using the handshake-based revisions (`2025-11-25` and earlier) are handled through backward-compat rules [S1].
- Servers no longer initiate JSON-RPC requests ("servers do not initiate JSON-RPC requests and clients do not send JSON-RPC responses") [S2]. Sampling and elicitation become multi-round-trip requests [S5].

### Official Python SDK
- The package is `mcp`; install it with `pip install "mcp[cli]"` or `uv add "mcp[cli]"` [S4]. PyPI latest is **2.3.0** [S6], and the GitHub release v2.3.0 was published 2026-10-02 [S6b].
- The README asks for Python 3.11+ [S4], but PyPI metadata says `>=3.10` [S6]. Use 3.11+ to be safe.
- **The FastMCP-style API is now `MCPServer`**: "The `FastMCP` class has been renamed to `MCPServer`." Old `mcp.server.fastmcp` imports become `mcp.server.mcpserver`, and the old path was removed rather than deprecated. `@mcp.tool()`, `@mcp.resource()` and `@mcp.prompt()` work unchanged [S5][S5b].
- v2 implements 2026-07-28 and still answers 2025-era `initialize` clients on the same endpoint [S5].
- v1.x "keeps receiving critical bug fixes and security patches." The guide recommends a `<2` upper bound for code that hasn't migrated [S5b].
- A separate **standalone `fastmcp` package** (PrefectHQ, v4.2.7, gofastmcp.com) also exists [S6c]. It is not the official SDK, so don't mix the two in tutorials or imports.
- Minimal shape [S4]:
  ```python
  from mcp.server import MCPServer
  mcp = MCPServer("Demo")
  @mcp.tool()
  def add(a: int, b: int) -> int: ...
  ```

### Transports
- The spec defines two standard bindings [S2]:
  - **stdio**: newline-delimited JSON-RPC over the stdin and stdout of a subprocess the client launches.
  - **Streamable HTTP**: each message is a POST to one MCP endpoint, and the reply comes back as JSON or a request-scoped SSE stream.
- Custom transports are allowed [S2].
- SDK: `mcp.run()` defaults to stdio. Use `mcp.run(transport="streamable-http")` for a deployed server; it defaults to `127.0.0.1:8000/mcp` [S8].
  - Transport options go to `run()`, not to the constructor. Passing `port=` to `MCPServer(...)` raises a TypeError [S8][S5b].
  - `stateless_http=True` and `json_response=True` are available [S8].
  - SSE is superseded: "Don't build anything new on it" [S8].
  - The WebSocket transport was removed in v2 [S5].
- To serve alongside FastAPI, build the ASGI app (`streamable_http_app()`) and mount it, because `mount_path` was removed [S5][S8].
- Rule of thumb [S8]: use stdio when a host launches the server on the same machine, and Streamable HTTP when you deploy it or serve clients over a network.

### Input/output schemas (structured output)
- Input schema comes from the function parameters' type hints. As the README puts it, "`a: int, b: int` _is_ the schema" [S4].
- Output schema comes from the **return annotation** and is published as `output_schema` in `tools/list` [S7]:
  - Pydantic `BaseModel`, `TypedDict`, dataclasses and `dict[str, ...]` are used as the object schema as-is.
  - Scalars and lists are wrapped as `{"result": ...}`.
  - `Field(description=...)` text appears in the schema.
- `@mcp.tool(structured_output=False)` turns it off. `structured_output=True` raises at import time if the return type can't produce a schema. A class with no annotations silently produces no schema [S7].
- Clients read the result from `result.structured_content` [S4][S7].

### Testing
- The recommended approach is an in-memory `Client(mcp)` "pass it your server object and it talks to it directly", used with pytest plus the anyio plugin [S9]:
  ```python
  @pytest.fixture
  async def client():
      async with Client(mcp, raise_exceptions=True) as c:
          yield c
  ```
- v1's `create_connected_server_and_client_session()` was removed in v2 [S5][S5b].
- `Client(mcp)` negotiates 2026-07-28 by default. Use `mode="legacy"` only to test sampling or elicitation [S5][S9].
- For manual checks, use the MCP Inspector (`uv run mcp dev server.py`) [S4].

### Clients for a solo developer
- **Claude Code** "requires a Pro, Max, Ultra, Team, Enterprise, or Console account. The free claude.ai plan does not include Claude Code access" [S10].
  - Add a local server with `claude mcp add <name> -- <cmd>` (stdio) or `claude mcp add --transport http <name> <url>` [S11].
  - `--scope project` writes `.mcp.json` at the repo root, which is good for committing a demo config [S11].
- **Claude Desktop** [S12][S12b]:
  - Local stdio servers go in `claude_desktop_config.json` (on macOS: `~/Library/Application Support/Claude/`), or are installed as `.mcpb` desktop extensions in the desktop app "when you're signed in to claude.ai."
  - Remote custom connectors by URL work on "Free, Pro, Max, Ultra, Team, and Enterprise plans", with only one custom connector on Free. Claude reaches that URL from Anthropic's infrastructure, so it must be public on port 443.
- **VS Code (Copilot)** and **Cursor** also support MCP servers [S13a]. Copilot plan and pricing details aren't on the MCP page.
- **Local open-source model as the agent: yes.**
  - **LM Studio** "acts as an Model Context Protocol (MCP) Host" (0.3.17 and later). It uses Cursor-style `mcp.json`, and tool calling depends on the model being tool-capable [S13].
  - **goose** is an Apache-2.0 agent (Linux Foundation AAIF) with an Ollama provider and MCP "extensions" [S14][S14b].
  - Caveat: small local models call tools far less reliably, so keep tool schemas tight.

## 2. TimescaleDB

### Licensing
- There are two editions [S15]:
  - **Apache 2** ("completely unrestricted").
  - **Community Edition** under the **Tiger Data License (TSL)**, "the most feature complete version."
- Community Edition is "completely free if you manage your own service." TSL forbids selling it, or a modified copy, *as a service* [S15].
- **TSL/Community-only features** per the feature table [S15]:
  - Continuous aggregates (`CREATE MATERIALIZED VIEW … WITH (timescaledb.continuous)`)
  - Hypercore/columnstore, i.e. compression (`convert_to_columnstore`, `add_columnstore_policy`)
  - Data retention (`add_retention_policy`)
  - Jobs (`add_job`, …)
  - `time_bucket_gapfill`, SkipScan, `reorder_chunk`/`split_chunk`, Toolkit functions
- Available in the Apache edition: `CREATE TABLE` and `create_hypertable`, i.e. hypertables and chunking [S15].
- **For a personal or portfolio project, TSL is fine.** You only break it by reselling TimescaleDB as a hosted DB [S15].

### Version and Docker image
- The latest release is **2.32.2** (2026-12-01). It is compatible with PG 16, 17 and 18. PG 15 support was removed in 2.29.0 [S16].
- Docker [S17][S18]:
  - Light image: `timescale/timescaledb:latest-pg18` (Alpine, no Toolkit/PostGIS/Patroni).
  - HA image: `timescale/timescaledb-ha:pg18` (Ubuntu, includes Toolkit).
  - The sample `\dx` output shows the extension as "(Community Edition)", so TSL features are available.
  - There is no `latest` tag; "be explicit about the version." Pin e.g. `2.32.2-pg18`.

### Basics
- **Hypertable (since 2.20)** [S19]:
  ```sql
  CREATE TABLE readings (time timestamptz NOT NULL, device_id text, watts double precision, ...)
  WITH (tsdb.hypertable, tsdb.segmentby='device_id', tsdb.orderby='time DESC');
  ```
  - `tsdb.columnstore` defaults to true and creates a columnstore policy automatically. That policy is TSL, so on an Apache-only build set it to false.
  - `tsdb.partition_column` is auto-detected from v2.23.
  - `create_hypertable()` still converts existing tables [S19].
- **Continuous aggregate** [S20]: `CREATE MATERIALIZED VIEW … WITH (timescaledb.continuous) AS SELECT device, time_bucket(INTERVAL '1 day', time) AS bucket, AVG(...) … GROUP BY device, bucket;`
  - Add a refresh with `add_continuous_aggregate_policy('view', start_offset => INTERVAL '1 month', end_offset => INTERVAL '1 day', schedule_interval => INTERVAL '1 hour')`.
  - It requires `time_bucket` on the partition column.
  - Caggs can be stacked, e.g. 1-minute → 1-hour → 1-day.
- **Retention** [S21]: `SELECT add_retention_policy('conditions', drop_after => INTERVAL '6 months');` drops whole chunks.
  - Retention on raw data can break caggs if the refresh window reaches into dropped data. Keep `start_offset` smaller than `drop_after` [S21b].

## 3. Alternatives

| Option | Trade-off | Source |
|---|---|---|
| **Plain Postgres native partitioning (+ pg_partman)** | `PARTITION BY RANGE` plus partition pruning. Partitions **aren't created automatically**, and an insert with no matching partition errors. Retention is `DROP TABLE` or `DETACH PARTITION … CONCURRENTLY`. pg_partman (v5.5.1, PostgreSQL License, PG ≥14) automates creating and dropping partitions with a background worker. You hand-roll rollups (materialized views plus cron) and compression. Most "engineering" to show, most work. | [S22][S23] |
| **InfluxDB 3 Core** | MIT/Apache-2.0, GA since April 2025, latest v3.12.3. Stores Parquet on local disk or object storage, queried with SQL or InfluxQL. "Purpose-built for … recent data." Query plans are capped at 432 Parquet files (about 72 h by default; configurable through a query-file-limit option). Historical analysis is an Enterprise feature. Schema-on-write line protocol means little schema design to show. | [S24][S24b][S24c] |
| **Prometheus** | **Pull** over HTTP (scrape). Push only through Pushgateway for short-lived jobs. "If you need 100% accuracy, such as for per-request billing, Prometheus is not a good choice." Standalone server. Wrong fit for an ingest API that receives pushed telemetry. | [S29] |
| **VictoriaMetrics (single-node)** | Apache-2.0. Takes **push** (Prometheus remote_write, Influx line protocol, JSON, CSV) and **pull** (`-promscrape.config`). Queried with MetricsQL (PromQL-like). Retention is one flag, `-retentionPeriod`. Very easy, but it's a metrics store with no relational schema. | [S30] |
| **ClickHouse** | Apache-2.0, columnar MergeTree. Design centres on the `ORDER BY` sorting key (partitioning is "not a query optimization tool"). `TTL` gives retention. Inserts should be batched: "at least 1,000 rows, ideally 10,000–100,000", or use `async_insert=1, wait_for_async_insert=1`. Powerful OLAP, but heavier to run and overkill at hobby scale. | [S31][S32][S33] |

**Recommendation (my judgement, not from a source):**
- **Best for showing SWE and schema design: TimescaleDB.** You design the hypertable, chunk interval, segmentby/orderby, cagg hierarchy and retention vs. cagg windows. It's all plain SQL you can migrate (Alembic) and integration-test, and the FastAPI and MCP layers speak ordinary Postgres.
- A stretch variant: plain Postgres with pg_partman, which shows you understand what Timescale automates, at the cost of hand-built rollups.
- **Easiest:** VictoriaMetrics single-node or InfluxDB 3 Core (write line protocol, query, done). They show less design.

## 4. Testcontainers for Python
- `testcontainers` on PyPI is **v4.15.0** (2026-07-24), Python ≥3.10 [S25].
- `PostgresContainer(image='postgres:latest', port=5432, username, password, dbname, driver='psycopg2', **kwargs)`. Pass `driver=None` for a driver-less URL, then `get_connection_url()` [S26].
- **No dedicated Timescale module for Python.** testcontainers.com lists Timescale modules only for Java, Go, .NET and Node, all using the Postgres module with a Timescale image [S27].
- In Python, pass the image string to `PostgresContainer`, e.g. `"timescale/timescaledb:2.32.2-pg18"`. This is inferred from the signature, not a documented Python example; verify with a smoke test that runs `CREATE EXTENSION IF NOT EXISTS timescaledb`.
- **GitHub Actions** [S28][S34]:
  - The `ubuntu-latest` (24.04) runner ships Docker Client/Server 28.0.4 and Compose 2.38.2, so Testcontainers runs with no extra setup.
  - Service containers and Docker container actions "must use a Linux runner". Don't use macOS or Windows runners for DB tests.
  - The alternative is a `services: postgres` block with `--health-cmd pg_isready`. Testcontainers keeps local and CI identical.

## Open questions
- Can Claude Desktop **Free** run local stdio servers or `.mcpb` extensions? The docs state plans only for URL connectors (Free allows 1) [S12b]. The desktop-extension row just says "signed in to claude.ai". Verify in-app.
- The InfluxDB 3 Core limit should be checked against the current Core docs if Influx is seriously considered; only the file-count mechanism (432 files) is confirmed.
- Python Testcontainers with a Timescale image needs a quick smoke test.

## Sources
- [S1] https://modelcontextprotocol.io/specification/versioning
- [S2] https://modelcontextprotocol.io/specification/2026-07-28/basic/transports
- [S3] https://modelcontextprotocol.io/specification/2026-07-28/basic/versioning (backward compatibility, linked from S1)
- [S4] https://github.com/modelcontextprotocol/python-sdk (README)
- [S5] https://py.sdk.modelcontextprotocol.io/whats-new/
- [S5b] https://py.sdk.modelcontextprotocol.io/migration/
- [S6] https://pypi.org/pypi/mcp/json · [S6b] https://github.com/modelcontextprotocol/python-sdk/releases/tag/v2.3.0 · [S6c] https://pypi.org/project/fastmcp/
- [S7] https://py.sdk.modelcontextprotocol.io/servers/structured-output/
- [S8] https://py.sdk.modelcontextprotocol.io/run/
- [S9] https://py.sdk.modelcontextprotocol.io/get-started/testing/
- [S10] https://code.claude.com/docs/en/setup
- [S11] https://code.claude.com/docs/en/mcp
- [S12] https://modelcontextprotocol.io/docs/2026-07-28/develop/connect-local-servers
- [S12b] https://claude.com/docs/connectors/custom/desktop-extensions
- [S13] https://lmstudio.ai/docs/app/mcp
- [S13a] https://modelcontextprotocol.io/ (ecosystem list) · https://code.visualstudio.com/docs/copilot/chat/mcp-servers
- [S14] https://goose-docs.ai/docs/getting-started/providers · [S14b] https://github.com/aaif-goose/goose (license Apache-2.0 via GitHub API)
- [S15] https://www.tigerdata.com/docs/about/latest/timescaledb-editions
- [S16] https://github.com/timescale/timescaledb/releases
- [S17] https://www.tigerdata.com/docs/self-hosted/latest/install/installation-docker
- [S18] https://hub.docker.com/r/timescale/timescaledb
- [S19] https://www.tigerdata.com/docs/api/latest/hypertable/create_table
- [S20] https://tigerdata.com/docs/build/continuous-aggregates/create-a-continuous-aggregate
- [S21] https://www.tigerdata.com/docs/api/latest/data-retention/add_retention_policy/ · [S21b] https://www.tigerdata.com/blog/how-retention-policies-silently-break-continuous-aggregates (first-party blog)
- [S22] https://www.postgresql.org/docs/current/ddl-partitioning.html (PostgreSQL 19 docs)
- [S23] https://github.com/pgpartman/pg_partman (README, LICENSE.txt, release v5.5.1)
- [S24] https://github.com/influxdata/influxdb (README; release v3.12.3) · [S24b] https://docs.influxdata.com/influxdb3/core/ · [S24c] https://docs.influxdata.com/influxdb3/core/get-started/query/ and https://www.influxdata.com/blog/influxdb3-open-source-public-alpha-jan-27/
- [S25] https://pypi.org/pypi/testcontainers/json
- [S26] https://testcontainers-python.readthedocs.io/en/latest/modules/postgres/README.html
- [S27] https://testcontainers.com/modules/timescale/
- [S28] https://github.com/actions/runner-images/blob/main/images/ubuntu/Ubuntu2404-Readme.md
- [S29] https://prometheus.io/docs/introduction/overview/
- [S30] https://docs.victoriametrics.com/victoriametrics/single-server-victoriametrics/
- [S31] https://clickhouse.com/docs/engines/table-engines/mergetree-family/mergetree
- [S32] https://clickhouse.com/docs/best-practices/selecting-an-insert-strategy
- [S33] https://github.com/ClickHouse/ClickHouse (license Apache-2.0 via GitHub API)
- [S34] https://docs.github.com/en/actions/tutorials/use-containerized-services/create-postgresql-service-containers
