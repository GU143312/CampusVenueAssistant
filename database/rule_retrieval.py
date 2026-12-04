"""Offline extractive retrieval over the same versioned clauses used by both routes."""
from collections import Counter
from math import log, sqrt
import re

from campus_dataset import POLICY


def terms(text):
    # Han bigrams need no dictionary. Keep Latin words and numbers as whole tokens.
    counts = Counter()
    for token in re.findall(r"[\u3400-\u9fff]+|[a-z0-9]+", text.casefold()):
        if token[0].isascii() or len(token) == 1:
            counts[token] += 1
        else:
            counts.update(token[i:i + 2] for i in range(len(token) - 1))
    return counts


def tfidf_scores(query, clauses):
    documents = [terms(" ".join([c["title"], c["text"], *c["keywords"]])) for c in clauses]
    frequencies = Counter(term for doc in documents for term in doc)
    idf = {term: 1 + log((1 + len(documents)) / (1 + n)) for term, n in frequencies.items()}

    def normalized(counts):
        weights = {term: count * idf[term] for term, count in counts.items() if term in idf}
        norm = sqrt(sum(w * w for w in weights.values()))
        return {term: weight / norm for term, weight in weights.items()}

    query_vector = normalized(terms(query))
    return [sum(w * query_vector.get(term, 0) for term, w in normalized(doc).items())
            for doc in documents]


def retrieve(query, mode, limit=3):
    clauses = POLICY["clauses"]
    if mode == "keyword":
        query = query.casefold()
        scores = [sum(word.casefold() in query for word in c["keywords"]) for c in clauses]
    elif mode == "tfidf":
        scores = tfidf_scores(query, clauses)
    else:
        raise ValueError("Unsupported policy retrieval mode")
    hits = []
    for clause, score in zip(clauses, scores):
        if score > 0:
            hits.append({k: clause[k] for k in ("clause_id", "title", "text", "source")} |
                        {"version": POLICY["version"], "score": score})
    hits.sort(key=lambda hit: (-hit["score"], hit["clause_id"]))
    return hits[:limit]


def excerpts(hits):
    return "\n".join(f"{h['title']}：{h['text']} [{h['source']} · {h['version']}]" for h in hits)


def clarification_citations(questions, mode):
    if mode not in ("keyword", "tfidf"):
        return []
    # Add context only to time violations already identified by the deterministic validator.
    topics = {"date": "开放日期", "start": "15分钟递增", "end": "开放时间", "duration": "最短时长"}
    query = " ".join(topics[q["field"]] + " " + q["reason"] for q in questions
                     if q["field"] in topics and q.get("computed") and q["status"] == "不符合规则")
    return retrieve(query, mode, limit=1) if query else []
