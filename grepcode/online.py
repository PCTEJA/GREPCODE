"""Opt-in OpenRouter embeddings for a bounded shortlist, never a remote index."""

from http.client import HTTPException, HTTPSConnection
import json
from math import fsum, hypot, isfinite
from queue import Empty, Queue
import re
from threading import Thread
from time import perf_counter

from .search import SENSITIVE

HOST = "openrouter.ai"
MODEL = "openai/text-embedding-3-small"
DIMENSIONS = 256
CANDIDATES = 8
CANDIDATE_BYTES = 768
QUERY_BYTES = 1024
MAX_REQUEST = 8192
MAX_RESPONSE = 131072
# Defense in depth only; this is not a source classification or secret scanner.
CREDENTIAL = re.compile(
    r'(?i)(?:\b(?:api[_-]?key|secret|token|password)\s*[=:]\s*["\x27][^"\x27\r\n]{8}'
    r'|\bbearer\s+[a-z0-9._-]{12,}|[a-z][a-z0-9+.-]*://[^\s/@:]+:[^\s/@]+@)'
)


def request_vectors(body, key, timeout):
    with HTTPSConnection(HOST, timeout=timeout) as conn:
        conn.request("POST", "/api/v1/embeddings", body=body, headers={
            "Authorization": f"Bearer {key}", "Content-Type": "application/json",
            "Accept": "application/json",
        })
        response = conn.getresponse()
        if response.status != 200:
            # Reject redirects rather than forwarding credentials or source.
            raise ValueError("provider returned non-200")
        with response:
            contents = response.read(MAX_RESPONSE + 1)
    if len(contents) > MAX_RESPONSE:
        raise ValueError("oversize provider response")
    return json.loads(contents)


def unit_vectors(reply, count):
    data = reply.get("data") if isinstance(reply, dict) else None
    if not isinstance(data, list) or len(data) != count:
        raise ValueError("invalid embedding count")
    vectors = {}
    for item in data:
        if not isinstance(item, dict):
            raise ValueError("invalid embedding")
        index, vector = item.get("index"), item.get("embedding")
        if (type(index) is not int or not 0 <= index < count or index in vectors
                or not isinstance(vector, list) or len(vector) != DIMENSIONS
                or any(type(x) not in (int, float) or not -100 <= x <= 100 for x in vector)):
            raise ValueError("invalid embedding")
        length = hypot(*vector)
        if not isfinite(length) or length == 0:
            raise ValueError("invalid embedding norm")
        vectors[index] = [x / length for x in vector]
    return vectors


def rerank(query, candidates, *, key, timeout, budget):
    """Return ranked paths and content-free status; do not persist provider data."""
    status = dict(provider="openrouter", model=MODEL, status="insufficient_candidates",
                  candidates=0, request_bytes=0, wait_ms=0)
    if not key or not key.isascii() or not key.isprintable() or any(c.isspace() for c in key):
        status["status"] = "missing_key"
        return (), status
    if (len(query.encode()) > QUERY_BYTES or SENSITIVE.search(query) or CREDENTIAL.search(query)):
        status["status"] = "query_not_sent"
        return (), status
    inputs, paths = [query], []
    source_bytes = 0

    def encode(items):
        return json.dumps(dict(model=MODEL, input=items, dimensions=DIMENSIONS,
                               encoding_format="float"), ensure_ascii=False).encode()

    for hit in candidates():
        excerpt = hit["source"]
        if (not excerpt or SENSITIVE.search(excerpt) or CREDENTIAL.search(excerpt)):
            continue
        size = len(excerpt.encode())
        if len(paths) == CANDIDATES:
            break
        if size > CANDIDATE_BYTES or source_bytes + size > budget:
            continue
        if len(encode([*inputs, excerpt])) <= MAX_REQUEST:
            inputs.append(excerpt)
            paths.append(hit["path"])
            source_bytes += size
    if len(paths) < 2:
        return (), status
    body = encode(inputs)
    reply = Queue(maxsize=1)

    def fetch():
        try:
            vectors = unit_vectors(request_vectors(body, key, timeout), len(inputs))
        except (OSError, HTTPException, ValueError, RecursionError):
            reply.put(None)
        else:
            reply.put(vectors)

    started = perf_counter()
    status.update(candidates=len(paths), request_bytes=len(body))
    try:
        Thread(target=fetch, daemon=True).start()
        vectors = reply.get(timeout=max(0, timeout - (perf_counter() - started)))
    except Empty:
        status["status"] = "timeout"
        return (), status
    except RuntimeError:
        status["status"] = "provider_unavailable"
        return (), status
    finally:
        status["wait_ms"] = round((perf_counter() - started) * 1000, 2)
    if vectors is None:
        status["status"] = "provider_unavailable"
        return (), status
    scores = [fsum(x * y for x, y in zip(vectors[0], vectors[i]))
              for i in range(1, len(inputs))]
    status["status"] = "reranked"
    return [paths[i] for i in sorted(range(len(paths)), key=lambda i: -scores[i])], status
