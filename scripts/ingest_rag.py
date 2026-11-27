import asyncio

from app.core.config import settings
from app.core.logging import configure_logging, get_logger
from app.infra.database import AsyncSessionFactory, close_database
from app.modules.product.service import ProductService

logger = get_logger(__name__)


async def main() -> None:
    # 使用项目配置的日志级别记录批量入库进度。
    configure_logging(settings.logging.level)

    try:
        # 在脚本启动时初始化向量模型、Milvus 和 Pipeline，与检索共用向量配置。
        from app.rag import close_rag, rag_pipeline

        try:
            # 查询全部有效产品，离开这个代码块后关闭查询会话。
            async with AsyncSessionFactory() as session:
                products = await ProductService(session).list_products()

            if not products:
                logger.info("没有有效产品需要构建知识库")
                return

            # 逐个处理保险条款。Pipeline 将子块写入 Milvus，父块写入 PostgreSQL。
            total = len(products)
            for number, product in enumerate(products, start=1):
                logger.info(
                    "构建产品条款索引",
                    progress=f"{number}/{total}",
                    product_id=product.id,
                    clause_name=product.clause_name,
                )
                await rag_pipeline.ingest(product)
            logger.info("RAG 知识库构建完成", product_count=total)
        finally:
            # 查询或入库出错时，也要关闭 MinerU 和 Milvus 客户端。
            close_rag()
    finally:
        # RAG 初始化或清理出错时，仍然释放 PostgreSQL 连接池。
        await close_database()


if __name__ == "__main__":
    asyncio.run(main())
