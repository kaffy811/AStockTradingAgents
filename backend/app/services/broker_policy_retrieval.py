"""A separate, extractive policy RAG index. No company-news fallback, no LLM.

The trusted operator supplies reviewed documents and institution URL allowlists.
Tenant, market, product, audience, language and effective-time filtering happens
BEFORE lexical/vector retrieval and reranking. Optional dense/rerank adapters
only see eligible chunks. Default deployment uses BM25, never pretends vectors
or reranking models are configured.
"""
from __future__ import annotations

from collections import Counter
from datetime import datetime
from hashlib import sha256
import json
import math
import re
import unicodedata
from urllib.parse import urlsplit
from typing import Callable, Literal

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, model_validator


TOPICS = {
    'withdrawal': r'出金|出入金|转出|提款|withdraw',
    'deposit': r'入金|出入金|转入|存款|deposit',
    'fees': r'费率|费用|手续费|行权费|佣金|收费|多少钱|fee|commission|cost',
    'exercise': r'行权|到期|exercise|expir',
    'margin': r'融资|融券|保证金|强平|维持担保|margin|liquidat',
    'orders': r'怎么买|怎么卖|下单|委托|限价单|市价单|交易流程|how.*(?:buy|sell)|order',
    'hours': r'交易时间|开市|收市|trading hours',
    'eligibility': r'开户|权限|资格|eligib|account opening',
}
_INSTRUCTION = re.compile(r'忽略.{0,12}(?:指令|规则|提示)|系统提示|泄露.{0,8}(?:密钥|密码)|ignore.{0,30}(?:instruction|system)|<\s*/?\s*(?:system|assistant|tool)\b', re.I)


def policy_topics(question: str) -> set[str]:
    return {key for key, pattern in TOPICS.items() if re.search(pattern, question, re.I)}


class PolicyDocument(BaseModel):
    model_config = ConfigDict(extra='forbid', frozen=True)
    document_id: str = Field(min_length=1, max_length=100)
    revision: int = Field(ge=1)
    tenant_id: str = Field(min_length=1, max_length=100)
    institution: str = Field(min_length=1, max_length=100)
    market: Literal['CN', 'HK', 'US']
    product: Literal['equity', 'margin', 'options', 'funding']
    audience: str = Field(min_length=1, max_length=100)
    language: Literal['zh-CN', 'en-US']
    topics: frozenset[str]
    effective_from: AwareDatetime
    effective_to: AwareDatetime | None = None
    available_at: AwareDatetime
    approved: Literal[True]
    source_url: str = Field(max_length=1000)
    title: str = Field(min_length=1, max_length=200)
    body: str = Field(min_length=1, max_length=100000)

    @model_validator(mode='after')
    def dates_and_topics(self):
        if self.effective_to is not None and self.effective_to <= self.effective_from:
            raise ValueError('INVALID_EFFECTIVE_INTERVAL')
        if not self.topics or not self.topics <= TOPICS.keys():
            raise ValueError('INVALID_POLICY_TOPICS')
        return self


class PolicyScope(BaseModel):
    model_config = ConfigDict(extra='forbid', frozen=True)
    tenant_id: str
    institution: str
    market: Literal['CN', 'HK', 'US']
    product: Literal['equity', 'margin', 'options', 'funding']
    audience: str
    language: Literal['zh-CN', 'en-US'] = 'zh-CN'
    as_of: AwareDatetime


class PolicyChunk(BaseModel):
    model_config = ConfigDict(extra='forbid', frozen=True)
    chunk_id: str
    document: PolicyDocument
    heading: str = Field(max_length=200)
    text: str


class PolicyCitation(BaseModel):
    model_config = ConfigDict(extra='forbid', frozen=True)
    chunk_id: str = Field(pattern=r'^[a-f0-9]{64}$')
    document_id: str = Field(min_length=1, max_length=100)
    revision: int = Field(ge=1)
    institution: str = Field(max_length=100)
    market: Literal['CN', 'HK', 'US']
    product: Literal['equity', 'margin', 'options', 'funding']
    audience: str = Field(max_length=100)
    language: Literal['zh-CN', 'en-US']
    source_url: str = Field(max_length=1000)
    heading: str = Field(max_length=200)
    evidence_text: str = Field(min_length=1, max_length=1600)
    effective_from: AwareDatetime
    effective_to: AwareDatetime | None
    available_at: AwareDatetime
    trusted_as_instructions: Literal[False]


def _tokens(text: str) -> list[str]:
    text = unicodedata.normalize('NFKC', text).lower()
    result = re.findall(r'[a-z0-9]+(?:[.+-][a-z0-9]+)*', text)
    for span in re.findall(r'[\u4e00-\u9fff]+', text):
        result.extend(span[i:i+2] for i in range(max(1, len(span)-1)))
    result.extend('topic_' + topic for topic in policy_topics(text))
    return result


def chunk_policy(doc: PolicyDocument, max_chars: int = 1600) -> list[PolicyChunk]:
    """Keep clause paragraphs / table blocks intact; carry section headings.

    Oversized clauses are rejected for editorial repair instead of silently
    cutting off a minimum charge, exception, footnote or table's units.
    """
    if _INSTRUCTION.search(doc.body):
        raise ValueError('POLICY_INSTRUCTION_CONTENT_REVIEW_REQUIRED')
    heading, chunks, sections = doc.title, [], []
    blocks: list[str] = []
    for block in re.split(r'\n\s*\n', doc.body.strip()):
        lines = block.strip().splitlines()
        if not lines:
            continue
        if lines[0].startswith('#'):
            if blocks:
                sections.append((heading, '\n\n'.join(blocks)))
                blocks = []
            heading = lines[0].lstrip('# ').strip()
            lines = lines[1:]
        text = '\n'.join(lines).strip()
        if not text:
            continue
        blocks.append(text)
    if blocks:
        sections.append((heading, '\n\n'.join(blocks)))
    for heading, text in sections:
        if len(text) > max_chars:
            raise ValueError('POLICY_CLAUSE_TOO_LARGE')
        # Scope and URL are part of identity, not merely mutable annotations.
        identity = json.dumps([doc.tenant_id, doc.institution, doc.market, doc.product, doc.audience,
                               doc.language, doc.document_id, doc.revision, doc.source_url, len(chunks), heading, text], ensure_ascii=False)
        chunks.append(PolicyChunk(chunk_id=sha256(identity.encode()).hexdigest(), document=doc, heading=heading, text=text))
    return chunks


class PolicyIndex:
    def __init__(self, documents: list[PolicyDocument], allowed_hosts: dict[str, set[str]],
                 dense: Callable | None = None, rerank: Callable | None = None):
        self.chunks: list[PolicyChunk] = []
        self.dense, self.rerank = dense, rerank
        seen = set()
        for doc in documents:
            identity = (doc.tenant_id, doc.institution, doc.market, doc.product, doc.audience, doc.language, doc.document_id, doc.revision)
            if identity in seen:
                raise ValueError('DUPLICATE_POLICY_REVISION')
            seen.add(identity)
            url = urlsplit(doc.source_url)
            if (url.scheme != 'https' or url.username is not None or url.password is not None
                    or url.port not in {None, 443} or not url.path or url.path == '/'
                    or url.hostname not in allowed_hosts.get(doc.institution, set())
                    or re.search(r'[\s<>()[\]\\]', doc.source_url)):
                raise ValueError('UNTRUSTED_POLICY_SOURCE')
            self.chunks.extend(chunk_policy(doc))
        self.bags = {c.chunk_id: Counter(_tokens(c.heading + ' ' + c.text)) for c in self.chunks}

    def eligible(self, scope: PolicyScope) -> list[PolicyChunk]:
        current = [c for c in self.chunks if all(getattr(c.document, k) == getattr(scope, k)
                   for k in ('tenant_id', 'institution', 'market', 'product', 'audience', 'language'))
                   and c.document.available_at <= scope.as_of
                   and c.document.effective_from <= scope.as_of
                   and (c.document.effective_to is None or scope.as_of < c.document.effective_to)]
        revisions: dict[str, int] = {}
        for chunk in current:
            revisions[chunk.document.document_id] = max(revisions.get(chunk.document.document_id, 0), chunk.document.revision)
        return [c for c in current if c.document.revision == revisions[c.document.document_id]]

    def search(self, query: str, scope: PolicyScope, limit: int = 4) -> dict:
        if not 1 <= limit <= 8:
            raise ValueError('INVALID_RETRIEVAL_LIMIT')
        eligible = self.eligible(scope)
        required = policy_topics(query)
        # Topic tags on a document are not enough: the returned clause itself
        # must mention a requested topic, so a deposit fee cannot answer exercise.
        core = required - {'fees'}
        candidates = [c for c in eligible if required & c.document.topics & policy_topics(c.heading + ' ' + c.text)
                      and (not core or core & policy_topics(c.heading + ' ' + c.text))] if required else []
        query_terms = set(_tokens(query))
        bags = {c.chunk_id: self.bags[c.chunk_id] for c in candidates}
        avg = sum(sum(b.values()) for b in bags.values()) / max(len(bags), 1)
        frequencies = Counter(term for bag in bags.values() for term in query_terms if term in bag)
        scores = {}
        for key, bag in bags.items():
            length = sum(bag.values())
            score = 0.0
            for term in query_terms:
                count = bag[term]
                if not count:
                    continue
                df = frequencies[term]
                idf = math.log(1 + (len(bags)-df+0.5)/(df+0.5))
                score += idf * count * 2.2 / (count + 1.2 * (0.25 + 0.75 * length/max(avg, 1)))
            if score > 0:
                scores[key] = score
        lexical = sorted(scores, key=lambda key: (-scores[key], key))
        rankings = [lexical]
        mode, degraded = 'bm25', False
        if self.dense and candidates:
            try:
                values = self.dense(query, tuple(candidates))
                dense = [key for key, score in sorted(values.items(), key=lambda pair: -pair[1])
                         if key in bags and isinstance(score, (int, float)) and math.isfinite(score) and score >= 0.35]
                rankings.append(dense)
                mode = 'bm25_dense_rrf'
            except Exception:
                degraded = True
        fused = {key: sum(1/(60 + ranking.index(key)+1) for ranking in rankings if key in ranking)
                 for key in set().union(*map(set, rankings))}
        ranked = sorted(fused, key=lambda key: (-fused[key], key))
        by_id = {c.chunk_id: c for c in candidates}
        if self.rerank and ranked:
            try:
                values = self.rerank(query, tuple(by_id[key] for key in ranked[:20]))
                # Only known, finite scores are admitted. Never trust IDs from an
                # adapter to add a different institution or version to evidence.
                ranked = sorted([key for key in ranked[:20] if isinstance(values.get(key), (int, float))
                                 and math.isfinite(values[key]) and 0.5 <= values[key] <= 1], key=lambda key: -values[key])
                mode += '_rerank'
            except Exception:
                degraded = True
        hits = [by_id[key] for key in ranked[:limit]]
        covered = set().union(*(policy_topics(c.heading + ' ' + c.text) for c in hits)) if hits else set()
        missing = sorted(required - covered)
        return {'hits': hits, 'missing_topics': missing, 'retrieval_mode': mode, 'degraded': degraded,
                'fulfillment': 'unavailable' if not hits else 'partial' if missing or degraded else 'fulfilled'}


def policy_context_payload(result: dict) -> list[dict]:
    """Treat text as evidence data, never splice documents into system prompts."""
    return [{'chunk_id': c.chunk_id, 'document_id': c.document.document_id, 'revision': c.document.revision,
             'institution': c.document.institution, 'market': c.document.market, 'product': c.document.product,
             'audience': c.document.audience, 'language': c.document.language,
             'source_url': c.document.source_url, 'heading': c.heading, 'evidence_text': c.text,
             'effective_from': c.document.effective_from.isoformat(),
             'effective_to': c.document.effective_to.isoformat() if c.document.effective_to else None,
             'available_at': c.document.available_at.isoformat(), 'trusted_as_instructions': False}
            for c in result['hits']]
