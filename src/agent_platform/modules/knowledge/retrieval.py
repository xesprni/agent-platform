"""客服 FAQ 的确定性检索与来源投影。"""

from unicodedata import normalize

from agent_platform.modules.knowledge.schemas import KnowledgeSnapshot
from agent_platform.modules.policies.schemas import JsonObject


def question_key(value: str) -> str:
    """统一全半角、大小写、空白及句尾标点，保留数字、否定词等语义。"""
    return " ".join(normalize("NFKC", value).casefold().split()).rstrip("?!。. ").strip()


def retrieve(
    snapshot: KnowledgeSnapshot,
    *,
    base_id: str,
    revision: int,
    query: str,
    active_articles: set[str],
) -> JsonObject:
    """仅唯一命中已登记问法时给出原文；歧义或缺口由 Workflow 转人工。"""
    key = question_key(query)
    matches = [
        item
        for item in snapshot.articles
        if key
        and item.enabled
        and item.id in active_articles
        and any(question_key(phrase) == key for phrase in (item.question, *item.aliases))
    ]
    if len(matches) != 1:
        return {
            "matched": False,
            "answer": None,
            "citations": [],
            "reason": "AMBIGUOUS" if matches else "NO_MATCH",
        }
    hit = matches[0]
    return {
        "matched": True,
        "answer": hit.answer,
        "reason": "MATCH",
        "citations": [
            {
                "knowledge_base_id": base_id,
                "knowledge_base_name": snapshot.name,
                "knowledge_base_revision": revision,
                "article_id": hit.id,
                "article_revision": hit.revision,
                "question": hit.question,
                "source": hit.source,
            }
        ],
    }
