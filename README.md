# Personal chatbot API

独立的 FastAPI + LangGraph 后端，为 Yue Zhang (Cynthia) 的个人网站提供聊天和访客留言功能。`personal` 使用资料回答，`general` 处理普通对话，`contact` 提供联系邮箱和留言表单入口。暂不支持预约。个人资料可从本地读取，或通过 Supabase 和 Gemini embedding 检索。

## 项目结构

```text
chat/                      # 聊天 API、路由、检索上下文和模型调用
contact/                   # 留言接口、邮件通知和 SQL
knowledge_sources/
  data/                    # Markdown 资料
  scripts/                 # 资料新增和更新
  sql/                     # Supabase 数据结构
  embedding.py             # embedding 生成
  knowledge.py             # 查询入口，供聊天流程调用
  markdown.py, supabase.py # Markdown 解析和数据库访问
  tests/                   # 知识库测试
tests/                     # 聊天 API 测试
```

`knowledge_sources/data/` 包含个人资料，已加入 `.gitignore`，不会推送到 GitHub。新克隆项目后，使用本地资料前需手动创建该目录并添加 Markdown；使用 Supabase 时，可直接配置已有的资料库。

## 安装与配置

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env # 已有 .env 时不要覆盖
uvicorn chat.main:app --reload --port 8000
```

在 `.env` 设置 `GEMINI_API_KEY`（embedding 和聊天共用，也支持备用 Key）、`SUPABASE_URL`、`SUPABASE_SECRET_KEY` 和 `ALLOWED_ORIGINS`。兼容旧 `SUPABASE_SERVICE_ROLE_KEY`；两个都配置时优先使用新 secret key。请勿提交或分享 `.env`。聊天模型遇到 401、403 或 429 会尝试下一个 Key；429 的 Key 在该进程中对对应模型冷却 24 小时。配置 `KNOWLEDGE_BACKEND=local` 可读取本地所有 Markdown，无需数据库；设置 `supabase` 后使用向量检索。

## Supabase 表和迁移

在 Supabase SQL Editor 执行 `knowledge_sources/sql/schema.sql`。该脚本需要 pgvector，并创建以下表：

- `sources`：source ID 和当前版本号。
- `source_versions`：版本号、状态（`active` 或 `superseded`）、文件哈希与 embedding 模型信息。
- `knowledge_documents`：每个 `##` section 一行，包含 `name`、`section`、`content`、向量和版本关联。

如果原来已创建旧的整文件 `knowledge_documents` 表，脚本会将其重命名为 `knowledge_documents_legacy` 保留数据，创建新表；旧数据不会自动导入新表，需使用下面的脚本导入 Markdown。不要重复创建同名 legacy 表。数据库变更先在测试项目执行和检查。表启用 RLS，RPC 只允许后端 service role 调用。

## Markdown 格式

```markdown
# Profile

## Personal profile

### Name
Cynthia

### Skills
Python, JavaScript
```

一个文件一个 `#` 名称，每个 `##` 生成一条记录；每个 section 应包含至少一个 `###`。`content` 保存该 section 中的全部原文（包括三级标题）；同一文件的 section 不可重名。不要把私密资料放入问答资料库，资料会发送给 Gemini 并可能在网站上被回答。

## 新增及更新 source

先设置 `.env` 并执行上面的 SQL，新项目及已有项目都使用同一个脚本，保留现有数据。打开 `knowledge_sources/scripts/insert_source.py`，按要导入的资料修改顶部的三个变量（示例）：

```python
MARKDOWN_FILE = PROJECT_ROOT / 'knowledge_sources' / 'data' / 'profile.md'
TABLE_NAME = 'knowledge_documents'
SOURCE_ID = 'profile.md'
```

然后执行 `python knowledge_sources/scripts/insert_source.py`。要更新资料时，在 `knowledge_sources/scripts/update_source.py` 顶部设置同一个 `SOURCE_ID` 和对应的 `MARKDOWN_FILE`，运行 `python knowledge_sources/scripts/update_source.py`。换文件时修改对应脚本的变量；相对项目目录构造的路径不依赖当前终端目录。

仍可用命令行临时覆盖设置：

```bash
python knowledge_sources/scripts/insert_source.py knowledge_sources/data/about.md --source-id about.md
python knowledge_sources/scripts/update_source.py knowledge_sources/data/about.md --source-id about.md
```

传入文件但不传 `--source-id` 时使用该文件名作为 source ID。新增拒绝已有 ID；更新拒绝不存在或未变化的 source。脚本先完成全部 section 的 embedding，之后使用单次数据库事务写入并激活完整新版本。失败不会切换当前版本；旧版本保留在数据库。

模型分别由 `GEMINI_ROUTING_MODEL`、`GEMINI_ANSWER_MODEL` 和 `GEMINI_EMBEDDING_MODEL` 设置。Embedding 支持 `gemini-embedding-001` 和 `gemini-embedding-2`，向量维度通过 `GEMINI_EMBEDDING_DIMENSION` 配置，默认 768。**当前 Supabase 表与 RPC 固定为 768 维**；不要仅修改环境变量就直接使用其他维度，否则写入或检索会失败。迁移到其他维度前，需先设计并执行数据库结构和 RPC 迁移、保留旧数据，并重新生成全部资料向量。更换 embedding 模型后，依次对所有已有 source 运行 `update_source.py` 重新生成向量，即使文件内容未变也可以更新。检索仅返回与当前配置相同模型的活跃版本；迁移期间尚未更新的 source 不会被检索到。两种模型的向量不能混用。embedding 失败会中止，免费配额取决于 Google 的账户和模型限制。检索结果质量需要用真实问题验证。


新增独立资料表时，可在 Supabase SQL Editor 使用以下模板，把 `knowledge_projects` 替换为目标表名后运行：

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

然后在新增脚本顶部的 `TABLE_NAME` 指定表名；更新同一个 source 时使用相同的表名和 source ID。所有表共用版本表，source ID 必须全局唯一；已有 source 不支持直接切换目标表。查询表在 `.env` 中配置，例如 `KNOWLEDGE_TABLES=knowledge_documents,knowledge_projects`，检索会合并各表结果。只改变量不会自动建表或移动已有数据。

## API

聊天助手根据知识库回答有关 Yue Zhang (Cynthia) 的问题；资料不足时建议访客通过邮箱或留言表单联系。`CONTACT_EMAIL` 可在 `.env` 中修改，默认使用资料中的邮箱。普通对话由 general 路径处理，联系意图由 contact 路径处理。下方 JSON 接口由客户端传入历史；SSE 接口的历史记录由服务端在内存中维护。

```bash
curl -X POST http://localhost:8000/api/chat \
  -H 'Content-Type: application/json' \
  -d '{"message":"What has Cynthia built?", "history":[]}'
```

返回 `answer`、`intent` 和 `sources`（本次检索到的 name 和 section，不代表逐条引用）；history 接收最多 8 条消息（4 轮），每条为 `{ "role": "user" | "assistant", "content": "...", "sources": [{"name": "...", "section": "..."}] }`；sources 可省略，禁止传入原文。联系意图可能额外返回 `action`。接口文档见 `/docs`。网站前端应以文本渲染回答。CORS 通过 `ALLOWED_ORIGINS` 设置，但它不阻止直接调用；公开部署前应考虑限流和预算提示。

```bash
python -m unittest discover -s tests -v
python -m unittest discover -s knowledge_sources/tests -v
```

测试使用模拟服务；真实 Google、Supabase 的连接和检索效果需要配置凭据后单独验证。

## 查看聊天流程图

在项目根目录运行以下命令，生成带 Mermaid 流程图的 Markdown 文件（无需调用模型或连接数据库）：

```bash
python -c 'from chat.chat_graph import build_graph; from chat.gemini import Gemini; print("```mermaid\n" + build_graph(Gemini()).get_graph().draw_mermaid() + "\n```")' > chat_flow.md
```

在支持 Mermaid 的 Markdown 预览中打开 `chat_flow.md` 查看。

## 流式聊天 SSE

`POST /api/chat/stream` 接收 `{"message":"...", "session_id":null}`；后续请求携带第一次返回的 `session_id`。后端仅在当前进程内保留最近 4 个完成的 `{query, answer, sources}`，来源仅含 name 和 section；一小时无活动后过期，重启或多进程/多实例不会共享。session ID 相当于访问会话的凭证，应保护好；同一 session 并发请求返回 409，过期或未知 session 返回 404。旧 `/api/chat` 仍支持由客户端传 history 的 JSON 方式。

SSE 事件顺序：`session`（session_id）、`status`（stage 为 routing / retrieving / answering）、多个 `answer`（`text` 为纯回答增量）、`sources`（检索候选的 name 和 section，并非验证过的引用）、可选 `action`（联系意图返回 `{"type":"open_contact_form"}`）、`done`（session_id 和 intent）。如中途失败，返回 `error`，可能已有部分回答，且不会保存该轮。显示时只拼接 `answer.text`，不要把 source 混入回答。连接断开时后端当前可能继续处理至请求超时或完成。

终端测试：

```bash
curl -N -X POST http://127.0.0.1:8000/api/chat/stream \
  -H 'Content-Type: application/json' \
  -d '{"message":"What projects has Yue Zhang built?"}'
```

前端需用 `fetch` 的 `ReadableStream` 处理 POST SSE（原生 EventSource 只能 GET），并处理网络分片，按空行划分事件；拿到 session 事件后保存 session_id，用在下一轮。服务端断线、重启后不存在的 session 会返回 404，前端可提示用户重新开始。

## Contact messages

The contact route offers an `action` SSE event with `{"type":"open_contact_form"}` when a visitor wants to reach Yue Zhang. The frontend may also open the same form from its own button. The form should state: **Your name, optional contact information, and message are sent; your chat history is not included.**

After the visitor explicitly submits, send `POST /api/contact` with JSON `{"name":"...", "contact_info":"...", "message":"...", "website":""}`. `name` is required (maximum 100 characters); `contact_info` is optional free text (maximum 200 characters); both must be single-line. `message` is required and limited to 2,000 characters. `website` is an optional honeypot field; it must be empty for real visitors (hide it from sight and keyboard navigation). Do not send chat history or session IDs. `201 {"status":"received"}` for a normal form submission means the message was saved, not that email delivery is guaranteed; honeypot submissions receive the same response without being saved. A 422 means invalid input, 429 means rate limited, and 503 means the message could not be saved. Prevent duplicate clicks; this endpoint does not currently provide idempotent retries.

Run `contact/sql/schema.sql` in the Supabase SQL Editor. Messages are private and separate from retrieval. They remain in Supabase until manually deleted. An email notification is attempted only after the database insert succeeds. `notification_status` is `pending`, `accepted` (Resend accepted the API request, not proof of delivery), `failed`, or `not_configured`. There is no automatic retry; inspect the table to find unsent messages. If the status update fails after sending, it may remain `pending`.

Set `RESEND_API_KEY`, `RESEND_FROM`, and optionally `CONTACT_NOTIFY_EMAIL` in `.env`; if the latter is empty `CONTACT_EMAIL` is used. For production, verify your sender domain in Resend and use an address on that domain as `RESEND_FROM`. Without Resend configuration, messages are saved with `not_configured` and no email is sent. Keep the API key on the server. Do not automatically attach chat history.

Basic anti-spam includes server validation, a honeypot and a per-client limit of five attempts per ten minutes per process. The limit resets on restart, is not shared across workers, and uses the immediate client IP (behind a proxy this can be the proxy IP). Before public deployment use a trusted gateway rate limit and, if needed, server-verified Turnstile. CORS is not access control.

## Deploy to Amazon EC2

For Amazon Linux 2023, GitHub Actions and systemd deployment without Docker, see [deploy/README.md](deploy/README.md).
