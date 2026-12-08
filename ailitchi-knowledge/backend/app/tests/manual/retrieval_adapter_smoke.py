"""
模块名称：OGX Retrieval Adapter 人工联调脚本

职责：在部署服务器上人工验证 RetrievalAdapter 是否能调用真实 OGX VectorStore Search。

主要能力：
- 从命令行读取 VectorStore ID 和 query。
- 可选读取 OGX filters JSON object。
- 使用项目 settings 和 OGXClient 创建 RetrievalAdapter。
- 输出标准化检索结果 JSON。

依赖：app.core.config.settings、OGXClient、RetrievalAdapter。

不负责内容：
- 不作为 pytest 自动测试执行。
- 不创建或修改 Ailitchi Knowledge 业务数据。
- 不实现 ACL、Retrieval API、RAG Chat、LLM、前端或 OGX Core。
"""

from __future__ import annotations

import argparse
import asyncio
import json
from dataclasses import asdict
from typing import Any

from app.core.config import settings
from app.modules.ogx_adapter.client import OGXClient
from app.modules.ogx_adapter.exceptions import OGXAdapterError
from app.modules.ogx_adapter.retrieval_adapter import RetrievalAdapter
from app.modules.ogx_adapter.types import RetrievalSearchResult


def parse_args() -> argparse.Namespace:
    """解析人工 smoke 脚本参数。"""

    parser = argparse.ArgumentParser(description="Smoke test OGX VectorStore Search adapter.")
    parser.add_argument(
        "--vector-store-id",
        required=True,
        help="OGX VectorStore ID returned by the server.",
    )
    parser.add_argument(
        "--query",
        required=True,
        help="Search query text sent to OGX VectorStore Search.",
    )
    parser.add_argument(
        "--max-num-results",
        type=int,
        default=10,
        help="Maximum number of OGX search results, from 1 to 50.",
    )
    parser.add_argument(
        "--filters-json",
        default=None,
        help="Optional OGX VectorStore Search filters JSON object.",
    )
    return parser.parse_args()


def parse_filters_json(filters_json: str | None) -> dict[str, Any] | None:
    """解析可选 OGX filters JSON object。"""

    if filters_json is None:
        return None
    try:
        filters = json.loads(filters_json)
    except json.JSONDecodeError as exc:
        raise ValueError("--filters-json must be valid JSON.") from exc
    if not isinstance(filters, dict):
        raise ValueError("--filters-json must be a JSON object.")
    return filters


async def run_smoke(args: argparse.Namespace) -> list[RetrievalSearchResult]:
    """执行 RetrievalAdapter 人工联调。"""

    # filters 来源于人工 smoke 参数，只用于服务器验证 OGX filter pushdown。
    filters = parse_filters_json(args.filters_json)
    client = OGXClient(
        base_url=settings.ogx_base_url,
        api_key=settings.ogx_api_key,
        timeout_seconds=30.0,
    )
    adapter = RetrievalAdapter(client)
    return await adapter.search(
        vector_store_id=args.vector_store_id,
        query=args.query,
        filters=filters,
        max_num_results=args.max_num_results,
    )


def serialize_results(results: list[RetrievalSearchResult]) -> list[dict[str, Any]]:
    """将标准化检索结果转换为 JSON 可打印结构。"""

    payload: list[dict[str, Any]] = []
    for result in results:
        result_payload = asdict(result)
        # text 是人工 smoke 的重点字段，额外平铺一份便于服务器排查。
        result_payload["text"] = "\n".join(content.text for content in result.content)
        payload.append(result_payload)
    return payload


def main() -> None:
    """入口函数：执行 smoke 并输出 JSON。"""

    args = parse_args()
    try:
        results = asyncio.run(run_smoke(args))
    except ValueError as exc:
        print(json.dumps({"error": str(exc)}, ensure_ascii=False, indent=2))
        raise SystemExit(2) from exc
    except OGXAdapterError as exc:
        print(json.dumps({"error": str(exc)}, ensure_ascii=False, indent=2))
        raise SystemExit(1) from exc

    print(json.dumps(serialize_results(results), ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
