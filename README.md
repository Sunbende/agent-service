# agent-service

`agent-service` 是安心保保险商城的后端，提供产品查询、客服会话、保险条款问答和推荐方案保存。FastAPI 通过 SSE 返回 LangGraph 对话、条款引用和方案确认请求。PostgreSQL 保存业务数据与对话检查点，Milvus 用于条款检索。

## 本地启动

需要 uv、Python 3.14 或更高版本，以及 Docker Compose。以下命令使用 PowerShell，从 `hm-insurance` 项目根目录开始执行。

1. 启动 PostgreSQL 和 Milvus。Compose 会一并启动 Milvus 所需的 etcd 和 MinIO。

   ```powershell
   docker compose -f deploy/docker-compose.yml up -d --wait postgres milvus
   ```

   PostgreSQL 首次初始化空数据目录时会执行 [`deploy/postgres/init`](../deploy/postgres/init) 中的 SQL，创建业务表和 Agent 数据表，并导入演示产品。使用已有数据目录时，确认目标库已经应用这两份 SQL。LangGraph 的检查点表由服务启动时初始化。

2. 进入 `agent-service`，安装锁定的依赖。

   ```powershell
   cd agent-service
   uv sync --locked
   ```

3. 在 `agent-service` 根目录创建或更新 `.env`。以下配置对应 Compose 默认端口和本地演示数据库。把外部服务的占位值换成自己的配置。

   ```dotenv
   APP_NAME=agent-service
   APP_HOST=127.0.0.1
   APP_PORT=8001
   APP_DEBUG=false
   LOGGING_LEVEL=INFO

   DB_HOST=localhost
   DB_PORT=5432
   DB_NAME=insurance
   DB_USER=insurance
   DB_PASSWORD=insurance123

   DEEPSEEK_API_KEY=<DeepSeek API Key>
   CHAT_MODEL=deepseek-v4-flash
   DASHSCOPE_API_KEY=<向量模型 API Key>
   DASHSCOPE_BASE_URL=<向量服务的 OpenAI 兼容 API 基础地址>
   MINERU_TOKEN=<MinerU Token>

   MILVUS_HOST=localhost
   MILVUS_PORT=19530
   ```

   应用初始化时会读取模型凭据并连接 Milvus，因此启动前需要准备好这些配置和依赖服务。`.env` 已加入 Git 忽略规则。

4. 启动服务。模块入口会读取 `APP_HOST` 和 `APP_PORT`，并在 Windows 上为 psycopg 连接池选用 Selector 事件循环。

   ```powershell
   uv run --locked python -m app.main
   ```

   启动完成后，访问默认地址 [Swagger UI](http://127.0.0.1:8001/docs)，或在另一个终端检查健康接口。

   ```powershell
   Invoke-RestMethod http://127.0.0.1:8001/health
   ```

   健康接口返回 `{"status":"ok"}`。前端本地开发时默认将 `/api` 请求代理到 `http://127.0.0.1:8001`，配置见 [frontend README](../frontend/README.md)。

## API

会话和对话接口需要整数请求头 `x-user-id`，服务按该值校验会话归属。目前这个请求头用于演示用户身份。产品查询接口可以直接调用。

| 方法 | 路径 | 用途 |
| --- | --- | --- |
| GET | `/health` | 检查 HTTP 服务是否响应 |
| GET | `/api/v1/products` | 查询有效产品，可用 `category` 筛选 |
| GET | `/api/v1/products/candidates` | 按险种和最低保费上限查询候选产品 |
| POST | `/api/v1/chat-threads` | 创建会话，请求体可用 `{}`，默认标题为 `新会话` |
| GET | `/api/v1/chat-threads` | 列出当前用户的会话 |
| PATCH | `/api/v1/chat-threads/{thread_id}` | 通过请求体中的 `title` 重命名会话 |
| DELETE | `/api/v1/chat-threads/{thread_id}` | 删除会话及对应的检查点，成功时返回 `204` |
| GET | `/api/v1/chat-threads/{thread_id}/messages` | 查询历史消息、条款引用和待确认方案 |
| POST | `/api/v1/chat` | 发送消息或提交方案确认，响应为 SSE |

候选产品接口的 `categories` 是可重复的查询参数，例如 `?categories=medical&categories=accident`。可用 `premium_min` 筛选最低保费严格小于指定金额的产品，`limit_per_category` 控制每类返回数量，取值为 1–10，默认 5。

### 发起一轮对话

先创建会话，再把响应中的 `id` 作为 `thread_id` 发送。两次请求使用同一个用户 ID。

```powershell
$base = 'http://127.0.0.1:8001'
$headers = @{ 'x-user-id' = '1' }
$thread = Invoke-RestMethod -Method Post -Uri "$base/api/v1/chat-threads" `
    -Headers $headers -ContentType 'application/json' -Body '{}'

$body = @{ thread_id = $thread.id; message = 'hello' } | ConvertTo-Json -Compress
$body | curl.exe --no-buffer --json '@-' --header 'x-user-id: 1' `
    --header 'Accept: text/event-stream' "$base/api/v1/chat"
```

SSE 的 `data` 字段使用 JSON 编码。

| 事件 | `data` 解码后 |
| --- | --- |
| `message` | 回复文本片段 |
| `additional_info` | 以引用 ID 为键的条款来源对象。同一条款在多次检索中使用同一个 ID |
| `interrupt` | 待确认方案，含 `plan`、`confirm_info`、`action` 和 `interrupt_id` |
| `done` | 结束标识 `[DONE]`。有待确认方案时，该次响应也会以此事件结束 |

### 确认或拒绝方案

收到 `interrupt` 后，使用同一个会话 ID 发送确认请求。`decision.action` 接受 `approve` 或 `reject`，拒绝时可传入 `reject_reason`。每次请求提供 `message` 或 `decision` 中的一项。

```json
{
  "thread_id": "会话 ID",
  "decision": {
    "action": "approve",
    "interrupt_id": "interrupt 事件返回的 ID"
  }
}
```

刷新页面时，可以从历史接口的 `interrupt` 字段恢复待确认方案。历史消息通过 `additional_info` 返回条款引用。已有待确认方案时发送新消息，或提交已处理的确认请求，接口会返回 `409`。

## 构建保险条款知识库

1. 在 `agent-service/data/raw/kb/` 放入有效产品对应的 PDF，文件名须与 `products.clause_name` 一致。`data/` 是本地资料目录，已加入 Git 忽略规则。
2. 确认 PostgreSQL、Milvus 和 `.env` 中的外部服务配置可用。条款检索还依赖 Milvus 服务端的 DashScope 重排配置，Compose 将 [`deploy/milvus/user.yaml`](../deploy/milvus/user.yaml) 挂载到 Milvus 容器。
3. 在 `agent-service` 下运行入库脚本。

   ```powershell
   uv run --locked python -m scripts.ingest_rag
   ```

脚本逐个处理数据库中的有效产品。MinerU 解析 PDF，DeepSeek 整理 Markdown，随后将父块写入 PostgreSQL 的 `parent_chunks` 表，将子块写入 Milvus 的 `insurance_collection`。重复执行时，脚本按产品替换旧索引。

## 目录结构

| 路径 | 职责 |
| --- | --- |
| [`app/main.py`](app/main.py) | FastAPI 入口、路由注册和应用生命周期 |
| [`app/core/`](app/core) | 环境变量、日志和业务异常 |
| [`app/agents/`](app/agents) | 意图路由、对话工作流和工具 |
| [`app/modules/`](app/modules) | 产品、会话、对话及保险方案模块 |
| [`app/infra/`](app/infra) | PostgreSQL 连接与 LangGraph 检查点 |
| [`app/rag/`](app/rag) | 条款文档解析、分块、入库和检索 |
| [`scripts/ingest_rag.py`](scripts/ingest_rag.py) | 批量构建条款索引 |

## 联调中的已知问题

- **自定义数据库名。** 当前后定义的 `DatabaseSettings.url` 会覆盖前一个定义，SQLAlchemy 的连接地址因此缺少 `DB_NAME`。Compose 默认将数据库名和用户名都设为 `insurance`。自定义库名时需检查 SQLAlchemy 与检查点是否连接到同一个库。[数据库配置](app/core/config.py)
- **工作流范围。** 理赔和转人工目前返回占位回复。[工作流定义](app/agents/orchestrator.py)
