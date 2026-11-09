"""导入人工核对过的章节，按段落切块并建立本地 JSON 向量索引。"""

import hashlib
import json
from datetime import UTC, datetime
from pathlib import Path

from langchain_core.embeddings import Embeddings

from fridge_agents.analysis.rag.schemas import KnowledgeCorpus, TextChunk, VectorEntry, VectorIndex
from fridge_agents.config import Workspace


def load_corpus(workspace: Workspace, path: Path, *, allow_fixture: bool = False) -> KnowledgeCorpus:
    corpus = KnowledgeCorpus.model_validate_json(workspace.inside(path).read_text(encoding="utf-8-sig"))
    if corpus.mode == "fixture" and not allow_fixture:
        raise ValueError("测试文档必须显式允许 fixture")
    return corpus


def split_sections(corpus: KnowledgeCorpus, workspace: Workspace, max_chars: int = 800) -> list[TextChunk]:
    """字符上限是本模块策略，不冒充精确 Token 计数；条件和来源每块完整复制。"""
    if not 100 <= max_chars <= 1600:
        raise ValueError("分块字符上限须介于 100 和 1600")
    chunks = []
    for section in corpus.sections:
        text = section.text if section.text is not None else workspace.inside(section.text_path).read_text(encoding="utf-8-sig")
        paragraphs = [part.strip() for part in text.split("\n\n") if part.strip()]
        if not paragraphs:
            raise ValueError("章节没有正文")
        # 不截断过长段落/表格。应先人工拆为含完整表头与条件的独立章节。
        if any(len(p) > max_chars for p in paragraphs):
            raise ValueError("段落超过分块上限；请按完整条件整理章节，不能静默截断表格")
        blocks, current = [], ""
        for paragraph in paragraphs:
            combined = current + "\n\n" + paragraph if current else paragraph
            if len(combined) > max_chars:
                blocks.append(current)
                current = paragraph
            else:
                current = combined
        if current:
            blocks.append(current)
        for i, body in enumerate(blocks):
            chunks.append(TextChunk(chunk_id=f"{section.section_id}-{i+1}", title=section.title,
                                    text=body, conditions=section.conditions, source=section.source))
    return chunks


def embedding_text(chunk: TextChunk) -> str:
    metadata = json.dumps(chunk.conditions.model_dump(mode="json"), ensure_ascii=False, sort_keys=True)
    return f"{chunk.title}\n适用条件：{metadata}\n{chunk.text}"


def chunks_digest(chunks: list[TextChunk]) -> str:
    data = json.dumps([c.model_dump(mode="json") for c in chunks], ensure_ascii=False, sort_keys=True)
    return hashlib.sha256(data.encode("utf-8")).hexdigest()


def build_index(corpus: KnowledgeCorpus, workspace: Workspace, embeddings: Embeddings,
                output: Path, *, overwrite: bool = False) -> VectorIndex:
    target = workspace.inside(output)
    if target.suffix.lower() != ".json":
        raise ValueError("索引文件必须使用 .json 扩展名")
    if any(s.text_path is not None and workspace.inside(s.text_path) == target for s in corpus.sections):
        raise ValueError("索引不能覆盖原始文档")
    if target.exists() and not overwrite:
        raise ValueError("索引已存在；确认重建时显式指定 --overwrite")
    chunks = split_sections(corpus, workspace)
    digest = chunks_digest(chunks)
    # 先校验并确认输出路径，再调用收费接口；写入只在全部向量成功后进行。
    vectors = embeddings.embed_documents([embedding_text(chunk) for chunk in chunks])
    if len(vectors) != len(chunks):
        raise ValueError("建库返回的向量条数不匹配")
    index = VectorIndex(mode=corpus.mode, embedding=embeddings.spec, corpus_sha256=digest,
                        created_at=datetime.now(UTC), entries=[VectorEntry(chunk=c, vector=v)
                        for c, v in zip(chunks, vectors, strict=True)])
    target.parent.mkdir(parents=True, exist_ok=True)
    # 同目录临时文件，避免进程中断留下半个有效索引。
    import os
    import tempfile
    descriptor, name = tempfile.mkstemp(prefix=target.name + ".", suffix=".tmp", dir=target.parent)
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
            handle.write(index.model_dump_json(indent=2) + "\n")
        Path(name).replace(target)
    finally:
        Path(name).unlink(missing_ok=True)
    return index
