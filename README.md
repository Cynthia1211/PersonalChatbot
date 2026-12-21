# Personal Chatbot API

A FastAPI and LangGraph backend for Yue Zhang (Cynthia)'s personal website. The assistant answers questions about her background and projects, handles greetings and general conversation, and helps visitors get in touch. Personal information can be loaded from local Markdown or retrieved from Supabase using Gemini embeddings.

## Project structure

```text
chat/                       Chat API, routing, retrieval context, and model calls
contact/                    Contact endpoint, email notifications, and SQL
knowledge_sources/
  data/                     Private Markdown sources (ignored by Git)
  scripts/                  Source insertion and updates
  sql/                      Supabase schema
  embedding.py              Embedding generation
  knowledge.py              Retrieval entry point
  markdown.py, supabase.py  Markdown parsing and database access
  tests/                    Knowledge base tests
tests/                      Chat and contact tests
deploy/                     EC2 deployment and environment sync
```

`knowledge_sources/data/` contains personal information and is excluded from Git. After cloning, create the directory and add Markdown files if using the local backend, or configure an existing Supabase knowledge base.

## Installation and configuration

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env  # Do not overwrite an existing .env.
uvicorn chat.main:app --reload --port 8000
```

Set `GEMINI_API_KEY`, `SUPABASE_URL`, `SUPABASE_SECRET_KEY`, and `ALLOWED_ORIGINS` in `.env` as needed. The Gemini key is used for chat and embeddings; numbered backup keys are supported. The legacy `SUPABASE_SERVICE_ROLE_KEY` is also accepted, but `SUPABASE_SECRET_KEY` takes precedence. Keep `.env` private and out of Git.

Chat requests try the next key on HTTP 401, 403, or 429. A key receiving HTTP 429 is put on a 24-hour cooldown for that model in the current process. HTTP 503 is retried up to twice with short backoff on the same key; it does not trigger the quota cooldown. Streaming requests retry an initial HTTP 503 before reading answer text, and never replay a partial answer. Set `KNOWLEDGE_BACKEND=local` to read local Markdown without a database, or `KNOWLEDGE_BACKEND=supabase` to use vector or hybrid search.

## Supabase schema and migration

Run `knowledge_sources/sql/schema.sql` in the Supabase SQL Editor. It requires pgvector and creates:

- `sources`: source IDs, target tables, and current versions.
- `source_versions`: version status (`active` or `superseded`), file hash, and embedding model information.
- `knowledge_documents`: one row per `##` section, with `name`, `section`, `content`, embedding, and version association.

If the original whole-file `knowledge_documents` table exists, the script renames it to `knowledge_documents_legacy` and creates the new table. Old data is retained but not imported automatically; import the Markdown files with the scripts below. Do not create a conflicting legacy table. Test database changes in a test project first. The tables use RLS, and the RPC functions are restricted to the backend service role.

## Hybrid knowledge search

Supabase hybrid mode combines Gemini vector search with PostgreSQL English full-text keyword search and uses reciprocal rank fusion (RRF) to rank the combined results. This is PostgreSQL `ts_rank_cd`, not BM25. Both searches include only active sources from registered tables using the configured embedding model. Results are merged globally across tables; up to 20 candidates per method and table are considered, with up to eight final sections sent to the assistant. If the query contains only English stop words, keyword search returns no candidates and vector results remain available. English stemming is used; Chinese word segmentation and some technical tokens such as `C++` are limited, although vector search remains available.

For an **existing** database, first run `knowledge_sources/sql/add_hybrid_search.sql` in the Supabase SQL Editor. It adds a keyword RPC and GIN indexes to registered knowledge tables without changing or re-embedding existing source data. The migration can be run again to add indexes for newly registered tables. For a **new** database, `knowledge_sources/sql/schema.sql` already includes the same function and index setup. The migration creates indexes in a transaction, which can briefly lock writes to those tables; plan the migration accordingly.

Deploy the updated application with `KNOWLEDGE_SEARCH_MODE=vector` first. After the migration is successful, set `KNOWLEDGE_SEARCH_MODE=hybrid` in `.env` and restart; for EC2 use `bash deploy/sync-env.sh`. The mode defaults to `vector` when unset, so existing deployments continue using the old RPC until explicitly changed. To roll back, set the mode to `vector` and restart; the database migration need not be reversed. The `local` backend continues to load local documents directly and does not use hybrid ranking. If the keyword RPC is unavailable in hybrid mode, the request fails instead of silently falling back to vector search.

## Markdown format

```markdown
# Profile

## Personal profile

### Name
Cynthia

### Skills
Python, JavaScript
```

Each file has one `#` name. Each `##` section becomes a record and must contain at least one `###` heading. Its `content` stores the complete section text, including third-level headings. Section names must be unique within a file. Do not add information that should remain private: the content is sent to Gemini and may appear in answers.

## Insert and update sources

Configure `.env` and run the SQL schema first. In `knowledge_sources/scripts/insert_source.py`, set the variables for the source:

```python
MARKDOWN_FILE = PROJECT_ROOT / 'knowledge_sources' / 'data' / 'profile.md'
TABLE_NAME = 'knowledge_documents'
SOURCE_ID = 'profile.md'
```

Run `python knowledge_sources/scripts/insert_source.py`. To update a source, set the same `SOURCE_ID` and target `TABLE_NAME`, plus the corresponding `MARKDOWN_FILE`, in `knowledge_sources/scripts/update_source.py`, then run `python knowledge_sources/scripts/update_source.py`. These paths are based on the project directory and do not depend on the terminal's current directory.

Arguments can temporarily override the script settings:

```bash
python knowledge_sources/scripts/insert_source.py knowledge_sources/data/about.md --source-id about.md
python knowledge_sources/scripts/update_source.py knowledge_sources/data/about.md --source-id about.md
```

When a file is provided without `--source-id`, its filename is used. Insertion rejects existing IDs; updates reject missing or unchanged sources. The script generates all embeddings before writing and activating the new version in one database transaction. A failure does not switch the active version; old versions remain in the database.

Set the models independently with `GEMINI_ROUTING_MODEL`, `GEMINI_ANSWER_MODEL`, and `GEMINI_EMBEDDING_MODEL`. Supported embedding models are `gemini-embedding-001` and `gemini-embedding-2`. `GEMINI_EMBEDDING_DIMENSION` defaults to 768. **The current Supabase tables and RPC functions require 768 dimensions.** Changing the environment variable alone does not migrate the schema: a different dimension requires a schema and RPC migration and new embeddings for every source. After changing the embedding model, run `update_source.py` for every existing source, even if its file has not changed. Retrieval only returns active versions using the configured model, so sources not yet updated are unavailable during migration. Do not mix vectors from different models. Embedding failures stop the update; free usage depends on Google's model and account limits. Validate retrieval quality with representative questions.

To add a separate knowledge table, replace `knowledge_projects` in this template and run it in the Supabase SQL Editor:

```sql
begin;
create table public.knowledge_projects (
  id bigint generated always as identity primary key,
  source_version_id bigint not null references public.source_versions(id),
  name text not null, section text not null, content text not null,
  embedding extensions.vector(768) not null,
  unique(source_version_id, section)
);
alter table public.knowledge_projects enable row level security;
revoke all on public.knowledge_projects from public, anon, authenticated;
grant select, insert, update on public.knowledge_projects to service_role;
grant usage, select on sequence public.knowledge_projects_id_seq to service_role;
insert into public.knowledge_tables(name) values ('knowledge_projects');
commit;
```

Set `TABLE_NAME` in the insertion script; use the same table and source ID for updates. All tables share the version tables, so source IDs must be globally unique. Existing sources cannot be moved to a different table by changing the variable. Configure retrieval tables in `.env`, for example `KNOWLEDGE_TABLES=knowledge_documents,knowledge_projects`; results are combined across tables. Configuration changes do not create tables or move data. After registering a new table, rerun `knowledge_sources/sql/add_hybrid_search.sql` to create its full-text index.

## Chat API

The assistant uses the knowledge base for personal questions and suggests email or the contact form when information is unavailable. Configure the public contact address with `CONTACT_EMAIL`. Gemini function calling selects from three read-only tools: knowledge search, contact options, and resume access. LangGraph executes the selected tools once each and generates one response; a request can select multiple tools. Greetings and unrelated conversation do not require a tool. This is a bounded, single-selection workflow, not an open-ended agent loop.

The non-streaming endpoint accepts client-provided history:

```bash
curl -X POST http://localhost:8000/api/chat \
  -H 'Content-Type: application/json' \
  -d '{"message":"What has Cynthia built?", "history":[]}'
```

It returns `answer`, `intent`, and `sources`; a response may also include `action`. If both contact and resume actions apply, `action` remains the contact action for compatibility and `actions` contains the complete list; clients should prefer `actions` when present. History accepts up to eight messages (four turns), each with `role`, `content`, and optional `sources` containing only `name` and `section`. Sources are retrieved candidates, not verified citations; do not send source text in history. API documentation is available at `/docs`. Render responses as text. `ALLOWED_ORIGINS` controls CORS but does not prevent direct API access.

## Streaming chat

The production endpoint is `POST https://api.yuezhang.site/api/chat/stream`. It accepts `{"message":"...", "session_id":null}`. The message is required and limited to 2,000 characters. The first request can omit `session_id` or set it to null; reuse the ID from the `session` event for subsequent requests. Reset the UI and omit the ID to start a new conversation.

The server keeps the last four completed `{query, answer, sources}` turns in memory; sources contain only name and section. Sessions expire after one hour of inactivity and are not shared across processes or instances. Restarts clear sessions. Treat the session ID as a bearer secret. Concurrent requests within one session return HTTP 409; an expired or unknown session returns HTTP 404.

The response uses server-sent events (SSE):

- `session`: `session_id` for subsequent turns.
- `status`: a `stage` of `routing`, `retrieving`, or `answering`.
- `answer`: a `text` delta; append these deltas to display the answer.
- `sources`: retrieved name/section candidates, not verified citations.
- `action`: zero or more events: `{"type":"open_contact_form"}` for contact requests and `{"type":"download_resume"}` for explicit requests to view or download Yue’s resume or CV. A single response can emit both; handle each event independently.
- `done`: `session_id` and `intent` when the turn completes.
- `error`: a `message` if the turn fails; partial answer text may already have been sent and the turn is not saved.

A disconnected client does not necessarily stop backend processing immediately. Use `fetch` with a `ReadableStream` for POST SSE: native `EventSource` only supports GET. Handle network chunks and split events on blank lines. Display only `answer.text` as the answer and handle session expiration by starting a new conversation.

```bash
curl -N -X POST http://127.0.0.1:8000/api/chat/stream \
  -H 'Content-Type: application/json' \
  -d '{"message":"What projects has Yue Zhang built?"}'
```

## Resume download action

When a visitor explicitly asks to view or download Yue's resume or CV, the model may select the resume tool, which returns a download action. A question asking only about her experience continues to use personal retrieval without a download action; a combined question can receive a grounded answer and a download action. Recent conversation history helps resolve clear follow-ups. Tool selection uses an LLM and is not guaranteed to be perfect. The public `intent` field remains for compatibility: personal takes precedence over contact, then general.

After the answer completes, the streaming endpoint emits `event: action` with `{"type":"download_resume"}` before `done`. It does not include a file URL, and no file is downloaded automatically. The frontend should render a link or button using a known, published resume PDF URL. Keep the publicly shared PDF separate from the private Markdown knowledge source; update each when appropriate. Ordinary contact actions remain unchanged and can appear in the same response.

## Contact messages

The `action` SSE event can offer the contact form, and the frontend may also open it from a button. Tell visitors: **Your name, optional contact information, and message are sent; your chat history is not included.**

On explicit submission, send `POST /api/contact` with `{"name":"...", "contact_info":"...", "message":"...", "website":""}`. `name` is required (maximum 100 characters); `contact_info` is optional free text (maximum 200 characters); both must be single-line. `message` is required and limited to 2,000 characters. `website` is an optional honeypot field; keep it empty for real visitors and hide it from sight and keyboard navigation. Do not send chat history or session IDs.

For a normal submission, HTTP 201 with `{"status":"received"}` means the message was saved, not that email delivery is guaranteed. Honeypot submissions receive the same response without being saved. HTTP 422 means invalid input, 429 means rate limited, and 503 means the message could not be saved. Prevent duplicate clicks; the endpoint does not currently provide idempotent retries.

Run `contact/sql/schema.sql` in the Supabase SQL Editor. Messages are private, separate from retrieval, and remain in Supabase until manually deleted. Email notification is attempted after a successful insert. `notification_status` is `pending`, `accepted` (Resend accepted the API request, not proof of delivery), `failed`, or `not_configured`. There is no automatic retry. If updating the status fails after sending, it may remain `pending`.

Set `RESEND_API_KEY`, `RESEND_FROM`, and optionally `CONTACT_NOTIFY_EMAIL` in `.env`; if the latter is empty, `CONTACT_EMAIL` is used. Verify the sender domain in Resend and use an address on that domain as `RESEND_FROM`. Without Resend configuration, messages are saved with `not_configured` and no email is sent. Keep the API key on the server.

## Rate limits

Both `/api/chat` and `/api/chat/stream` share the chat limit, checked before a model call. `/api/contact` is checked before saving or emailing. Defaults are configured in `.env`:

| Variable | Default | Meaning |
| --- | --- | --- |
| `CHAT_IP_PER_MINUTE` | `5` | Chat requests per IP in a rolling minute |
| `CHAT_IP_PER_DAY` | `50` | Chat requests per IP per calendar day |
| `CONTACT_IP_PER_10_MINUTES` | `5` | Contact attempts per IP in a rolling 10 minutes |
| `CONTACT_IP_PER_DAY` | `10` | Contact attempts per IP per calendar day |
| `CONTACT_GLOBAL_PER_DAY` | `100` | Total contact attempts per calendar day |
| `RATE_LIMIT_TIMEZONE` | `America/Toronto` | Timezone used for daily reset at local midnight |
| `RATE_LIMIT_DB_PATH` | `~/.local/share/personal-chatbot/rate_limits.sqlite3` | Persistent SQLite database path |

All limits must be positive integers. There is no application-wide daily chat cap. A valid attempt that passes the limiter is counted even if the model, database, or email operation subsequently fails; rejected attempts do not consume another quota. Honeypot submissions also count as contact attempts. IP addresses are stored as SHA-256 hashes for counting, not as plaintext. Limits persist across service restarts and releases on the same host. If the database is unavailable or a setting is invalid, affected endpoints return HTTP 503 rather than bypassing the limits.

On exceeding a limit, the API returns HTTP 429 with a JSON `detail` and `Retry-After` header (seconds). For the streaming endpoint this is an HTTP response before SSE begins, so the frontend must check `response.ok` before reading the stream. CORS exposes `Retry-After` to the browser. Chat and contact count separately. The limits apply by IP, so people behind the same network may share an allowance. The service trusts forwarded client IPs only from the local Caddy proxy; if the proxy or hosting topology changes, review trusted proxy settings before relying on IP limits. SQLite only coordinates processes using the same database file; independent EC2 instances need shared enforcement.

The form still uses a honeypot and input validation. No CAPTCHA is required. IP limits do not prevent distributed abuse, and a bad actor may exhaust the shared daily contact quota. Consider additional gateway protection if needed.

## Tests and graph

```bash
python -m unittest discover -s tests -v
python -m unittest discover -s knowledge_sources/tests -v
```

Tests mock external services. Verify real Google and Supabase connections and retrieval quality separately with configured credentials.

To generate a Markdown file containing a Mermaid graph without calling external services:

```bash
python -c 'from chat.chat_graph import build_graph; from chat.gemini import Gemini; print("```mermaid\n" + build_graph(Gemini()).get_graph().draw_mermaid() + "\n```")' > chat_flow.md
```

Open `chat_flow.md` in a Markdown preview that supports Mermaid.

## Deploy to Amazon EC2

For Amazon Linux 2023 deployment using GitHub Actions, OIDC, Systems Manager, and systemd, see [deploy/README.md](deploy/README.md).
