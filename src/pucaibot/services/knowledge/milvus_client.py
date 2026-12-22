"""author:AI_orion 知识库向量查询和 pucaibot 专用集合写入。"""
from __future__ import annotations
from contextlib import contextmanager
from urllib.parse import urlsplit
_TIMEOUT = 8
_FIELDS = ['doc_id','filename','ordinal','section','text','image_path']
OWNED_COLLECTION = "pucaibot_chunks"
_OWNED_FIELDS = ["doc_id", "ordinal", "text_digest"]

class MilvusReadError(ValueError):
    """Sanitized public errors; never expose SDK messages or credentials."""

def _client_factory(**kwargs):
    from pymilvus import MilvusClient
    return MilvusClient(**kwargs)

def _safe_error(exc):
    name=type(exc).__name__
    if isinstance(exc,ImportError):
        return MilvusReadError('Milvus SDK 未安装，请更新服务镜像')
    if name in {'TimeoutError','FutureTimeoutError','MilvusUnavailableException'}:
        return MilvusReadError('Milvus 连接或读取超时，请检查地址和网络')
    return MilvusReadError(f'Milvus 连接或读取失败（{name}），请检查地址、Token、数据库及集合权限')

@contextmanager
def _connection(settings):
    client=None
    # Never hand a file path to MilvusClient: that can create a Milvus Lite DB.
    uri=str(settings.get('uri') or '').strip()
    parsed=urlsplit(uri)
    if parsed.scheme not in {'http','https','tcp','grpc','grpcs'} or not parsed.hostname or parsed.username or parsed.password:
        raise MilvusReadError('Milvus 必须使用网络服务地址，不支持本地文件或 URL 内嵌凭据')
    try:
        client=_client_factory(uri=str(settings.get('uri') or '').strip(),token=str(settings.get('token') or '').strip() or None,db_name=str(settings.get('database') or 'default').strip() or 'default',timeout=_TIMEOUT)
        yield client
    except MilvusReadError:
        raise
    except Exception as exc:
        raise _safe_error(exc) from None
    finally:
        if client is not None:
            try:client.close()
            except Exception:pass

def describe(settings):
    with _connection(settings) as client:
        result=client.describe_collection(collection_name=settings['collection'],timeout=_TIMEOUT)
        if not isinstance(result,dict) or not isinstance(result.get('fields'),list):
            raise MilvusReadError('Milvus 未返回有效集合结构，请检查数据库、集合名及读取权限')
        return result

def search(settings,vector,limit):
    if not vector:return []
    with _connection(settings) as client:
        result=client.search(collection_name=settings['collection'],data=[[float(value) for value in vector]],anns_field='embedding',limit=max(1,min(int(limit),100)),output_fields=_FIELDS,timeout=_TIMEOUT)
        if not isinstance(result,list):raise MilvusReadError('Milvus 未返回有效检索结果')
        return result


def search_owned(settings: dict, vector: list[float], limit: int) -> list:
    with _connection(settings) as client:
        if not client.has_collection(OWNED_COLLECTION, timeout=_TIMEOUT):
            return []
        return client.search(
            collection_name=OWNED_COLLECTION, data=[vector], anns_field="embedding",
            limit=limit, output_fields=_OWNED_FIELDS, timeout=_TIMEOUT,
        )


def replace_owned(settings: dict, doc_id: str, rows: list[dict]) -> int:
    import json

    from pymilvus import DataType

    with _connection(settings) as client:
        if not client.has_collection(OWNED_COLLECTION, timeout=_TIMEOUT):
            if not rows:
                return 0
            schema = client.create_schema(auto_id=False, enable_dynamic_field=False)
            schema.add_field("id", DataType.VARCHAR, is_primary=True, max_length=160)
            schema.add_field("doc_id", DataType.VARCHAR, max_length=64)
            schema.add_field("ordinal", DataType.INT64)
            schema.add_field("text_digest", DataType.VARCHAR, max_length=64)
            schema.add_field("embedding", DataType.FLOAT_VECTOR, dim=settings["dim"])
            indexes = client.prepare_index_params()
            indexes.add_index(field_name="embedding", index_type="AUTOINDEX", metric_type="COSINE")
            try:
                client.create_collection(
                    OWNED_COLLECTION, schema=schema, index_params=indexes,
                    consistency_level="Strong", timeout=_TIMEOUT,
                )
            except Exception:
                if not client.has_collection(OWNED_COLLECTION, timeout=_TIMEOUT):
                    raise
        filter_doc = "doc_id == " + json.dumps(doc_id)
        if not rows:
            client.delete(collection_name=OWNED_COLLECTION, filter=filter_doc, timeout=_TIMEOUT)
            return 0
        count = 0
        for start in range(0, len(rows), 64):
            batch = rows[start:start + 64]
            result = client.upsert(collection_name=OWNED_COLLECTION, data=batch, timeout=_TIMEOUT)
            count += int(result.get("upsert_count", 0))
        if count != len(rows):
            raise MilvusReadError("向量条数不一致")
        client.delete(
            collection_name=OWNED_COLLECTION,
            filter=f"{filter_doc} and ordinal > {max(row['ordinal'] for row in rows)}",
            timeout=_TIMEOUT,
        )
        return count
