import os

from dotenv import dotenv_values
from langchain_milvus import BM25BuiltInFunction, Milvus
from langchain_openai import OpenAIEmbeddings

from app.core.config import APP_ROOT, settings
from app.rag.pipeline import RAGPipeline
from app.rag.retriever import ParentChunkRetriever

# 1.初始化向量模型
dashscope_config = dotenv_values(APP_ROOT / ".env")
embeddings = OpenAIEmbeddings(
    model="qwen3.7-text-embedding-flash",  # 与 Notebook 使用同一个向量模型
    api_key=dashscope_config.get("DASHSCOPE_API_KEY") or os.environ["DASHSCOPE_API_KEY"],
    base_url=dashscope_config.get("DASHSCOPE_BASE_URL") or os.environ["DASHSCOPE_BASE_URL"],
    dimensions=1024,  # 与 Milvus 的 dense 字段维度一致
    chunk_size=20,
    check_embedding_ctx_length=False,
    model_kwargs={"encoding_format": "float"},
)

# 2、初始化 VectorStore，会自动创建Collection
vector_store = Milvus(
    embedding_function=embeddings,
    collection_name="insurance_collection",
    builtin_function=BM25BuiltInFunction(analyzer_params={"type": "chinese"}),
    vector_field=["dense", "sparse"],
    connection_args={"uri": settings.rag.milvus_url},
    auto_id=True,
)

# 3.创建Pipeline
try:
    rag_pipeline = RAGPipeline(vector_store)
except Exception:
    vector_store.client.close()
    raise

# 4.创建Retriever
retriever = ParentChunkRetriever(vector_store)


# 5.关闭资源
def close_rag() -> None:
    try:
        rag_pipeline.close()
    finally:
        vector_store.client.close()


__all__ = ["pipeline", "retriever", "close_rag"]
