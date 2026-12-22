"""author:AI_orion Document Preprocess：调用 deepdoc 解析原文，并按自然段切块。"""
from pucaibot.services.rag.document_preprocess.chunker import split
from pucaibot.services.rag.document_preprocess.parse import DOC_EXTS, ext_of, parse_bytes

__all__ = ["DOC_EXTS", "ext_of", "parse_bytes", "split"]
