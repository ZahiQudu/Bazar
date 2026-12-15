"""
Front-end microservice for Bazar.com.

The only service clients talk to. It accepts the three user operations and
forwards each to the right backend service:

    GET  /search/<topic>   -> catalog  GET /query/subject/<topic>
    GET  /info/<id>        -> catalog  GET /query/item/<id>
    POST /purchase/<id>    -> order    POST /purchase/<id>

Backend responses (including error status codes) are passed through as JSON.
"""

import logging
import os
import threading
import time
from collections import OrderedDict

import requests
from flask import Flask, jsonify
from werkzeug.exceptions import HTTPException

TIMEOUT = 10  # seconds; a purchase makes two catalog calls behind the scenes
CACHE_MAX_ITEMS = int(os.environ.get("CACHE_MAX_ITEMS", "128"))
CACHE_TTL_SECONDS = float(os.environ.get("CACHE_TTL_SECONDS", "30"))

logging.basicConfig(level=logging.INFO, format="[frontend] %(asctime)s %(message)s")
log = logging.getLogger("frontend")

app = Flask(__name__)


def replica_urls(variable, fallback):
    """Read a comma-separated replica list while keeping the old env names."""
    value = os.environ.get(variable) or fallback
    urls = [url.strip().rstrip("/") for url in value.split(",") if url.strip()]
    if not urls:
        raise ValueError(f"{variable} must contain at least one URL")
    return urls


class RoundRobin:
    """Choose replicas in a thread-safe, evenly distributed order."""

    def __init__(self, urls):
        self.urls = tuple(urls)
        self.index = 0
        self.lock = threading.Lock()

    def next_url(self):
        with self.lock:
            url = self.urls[self.index]
            self.index = (self.index + 1) % len(self.urls)
            return url


class LruCache:
    """A small thread-safe LRU cache with lazy TTL expiration."""

    def __init__(self, max_items, ttl_seconds):
        if max_items < 0:
            raise ValueError("CACHE_MAX_ITEMS must be non-negative")
        if ttl_seconds <= 0:
            raise ValueError("CACHE_TTL_SECONDS must be positive")
        self.max_items = max_items
        self.ttl_seconds = ttl_seconds
        self.entries = OrderedDict()
        self.lock = threading.Lock()
        self.hits = 0
        self.misses = 0
        self.evictions = 0
        self.invalidations = 0

    def get(self, key):
        with self.lock:
            entry = self.entries.get(key)
            if entry is None:
                self.misses += 1
                return None
            value, expires_at = entry
            if expires_at <= time.monotonic():
                del self.entries[key]
                self.misses += 1
                return None
            self.entries.move_to_end(key)
            self.hits += 1
            return value

    def put(self, key, value):
        if self.max_items == 0:
            return
        with self.lock:
            self.entries[key] = (value, time.monotonic() + self.ttl_seconds)
            self.entries.move_to_end(key)
            while len(self.entries) > self.max_items:
                self.entries.popitem(last=False)
                self.evictions += 1

    def invalidate(self, key):
        with self.lock:
            self.invalidations += 1
            return self.entries.pop(key, None) is not None

    def stats(self):
        with self.lock:
            return {
                "size": len(self.entries),
                "max_items": self.max_items,
                "ttl_seconds": self.ttl_seconds,
                "hits": self.hits,
                "misses": self.misses,
                "evictions": self.evictions,
                "invalidations": self.invalidations,
            }


catalog = RoundRobin(replica_urls(
    "CATALOG_URLS",
    os.environ.get("CATALOG_URL", "http://127.0.0.1:5001"),
))
order = RoundRobin(replica_urls(
    "ORDER_URLS",
    os.environ.get("ORDER_URL", "http://127.0.0.1:5002"),
))
cache = LruCache(CACHE_MAX_ITEMS, CACHE_TTL_SECONDS)


@app.errorhandler(HTTPException)
def json_error(e):
    """Return Flask's built-in errors (bad URL, wrong method, ...) as JSON."""
    return jsonify({"error": e.description}), e.code


def forward(method, url, service, cache_key=None):
    """Call a backend service and relay its JSON body and status code."""
    try:
        resp = requests.request(method, url, timeout=TIMEOUT)
        body = resp.json()
        if cache_key is not None and resp.status_code == 200:
            cache.put(cache_key, body)
        return jsonify(body), resp.status_code
    except requests.RequestException as e:
        log.error("%s service unreachable: %s", service, e)
        return jsonify({"error": f"{service} service unavailable"}), 503
    except ValueError:
        # Backend answered with something that is not JSON.
        return jsonify({"error": f"bad response from {service} service"}), 502


@app.get("/search/<path:topic>")
def search(topic):
    log.info("search(%r)", topic)
    cache_key = ("search", topic.lower())
    cached = cache.get(cache_key)
    if cached is not None:
        return jsonify(cached), 200
    return forward(
        "GET",
        f"{catalog.next_url()}/query/subject/{topic}",
        "catalog",
        cache_key,
    )


@app.get("/info/<int:book_id>")
def info(book_id):
    log.info("info(%d)", book_id)
    cache_key = ("item", book_id)
    cached = cache.get(cache_key)
    if cached is not None:
        return jsonify(cached), 200
    return forward(
        "GET",
        f"{catalog.next_url()}/query/item/{book_id}",
        "catalog",
        cache_key,
    )


@app.post("/purchase/<int:book_id>")
def purchase(book_id):
    log.info("purchase(%d)", book_id)
    return forward("POST", f"{order.next_url()}/purchase/{book_id}", "order")


@app.post("/internal/invalidate/<int:book_id>")
def invalidate(book_id):
    """Remove item lookup data before a catalog write changes it."""
    cache.invalidate(("item", book_id))
    return jsonify({"invalidated": True, "book_id": book_id})


@app.get("/internal/cache/stats")
def cache_stats():
    return jsonify(cache.stats())


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=int(os.environ.get("PORT", "5000")), threaded=True)
