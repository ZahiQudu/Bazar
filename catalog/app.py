"""
Catalog microservice for Bazar.com.

Keeps the book catalog (title, topic, stock quantity, price) in a CSV file on
disk and exposes it over a small REST API:

    GET  /query/subject/<topic>   query-by-subject  -> [{id, title}, ...]
    GET  /query/item/<id>         query-by-item     -> {id, title, topic, quantity, price}
    GET  /search/<topic>          alias of query-by-subject (matches the lab appendix)
    GET  /info/<id>               alias of query-by-item (matches the lab appendix)
    PUT  /update/<id>             change price and/or stock (JSON body, see update())

Every read-modify-write of the CSV happens under one lock, so concurrent
requests handled by Flask's worker threads can never oversell a book.
"""

import csv
import logging
import os
import threading
import time

import requests
from flask import Flask, jsonify, request
from werkzeug.exceptions import HTTPException

DATA_DIR = os.environ.get("DATA_DIR", os.path.join(os.path.dirname(__file__), "data"))
CATALOG_FILE = os.path.join(DATA_DIR, "catalog.csv")
FIELDS = ["id", "title", "topic", "quantity", "price"]

# Seed data written the first time the service starts with an empty data dir.
INITIAL_BOOKS = [
    [1, "How to get a good grade in DOS in 40 minutes a day", "distributed systems", 10, 50],
    [2, "RPCs for Noobs", "distributed systems", 10, 40],
    [3, "Xen and the Art of Surviving Undergraduate School", "undergraduate school", 10, 30],
    [4, "Cooking for the Impatient Undergrad", "undergraduate school", 10, 25],
    [5, "How to finish Project 3 on time", "project planning", 10, 35],
    [6, "Why theory classes are so hard", "computer science", 10, 30],
    [7, "Spring in the Pioneer Valley", "regional fiction", 10, 20],
]

# Optional periodic restock: every RESTOCK_INTERVAL seconds add RESTOCK_AMOUNT
# copies to each book. 0 disables it (stock can still be added via /update).
RESTOCK_INTERVAL = int(os.environ.get("RESTOCK_INTERVAL", "0"))
RESTOCK_AMOUNT = int(os.environ.get("RESTOCK_AMOUNT", "5"))
PEER_URL = os.environ.get("PEER_URL", "").rstrip("/")
WRITE_PRIMARY_URL = os.environ.get("WRITE_PRIMARY_URL", "").rstrip("/")
CACHE_INVALIDATE_URL = os.environ.get("CACHE_INVALIDATE_URL", "").rstrip("/")
TIMEOUT = 5

logging.basicConfig(level=logging.INFO, format="[catalog] %(asctime)s %(message)s")
log = logging.getLogger("catalog")

app = Flask(__name__)
lock = threading.Lock()


@app.errorhandler(HTTPException)
def json_error(e):
    """Return Flask's built-in errors (bad URL, wrong method, ...) as JSON."""
    return jsonify({"error": e.description}), e.code


# ---------------------------------------------------------------- storage ---

def init_storage():
    """Create the CSV with the four seed books if it does not exist yet."""
    os.makedirs(DATA_DIR, exist_ok=True)
    if not os.path.exists(CATALOG_FILE):
        with open(CATALOG_FILE, "w", newline="", encoding="utf-8") as f:
            writer = csv.writer(f)
            writer.writerow(FIELDS)
            writer.writerows(INITIAL_BOOKS)
        log.info("created %s with %d books", CATALOG_FILE, len(INITIAL_BOOKS))


def load_books():
    """Read the whole catalog into a dict keyed by book id. Caller holds the lock."""
    books = {}
    with open(CATALOG_FILE, newline="", encoding="utf-8") as f:
        for row in csv.DictReader(f):
            books[int(row["id"])] = {
                "id": int(row["id"]),
                "title": row["title"],
                "topic": row["topic"],
                "quantity": int(row["quantity"]),
                "price": float(row["price"]),
            }
    return books


def save_books(books):
    """Write the catalog to a temp file and atomically swap it in, so a crash
    mid-write never leaves a half-written CSV behind. Caller holds the lock."""
    tmp = CATALOG_FILE + ".tmp"
    with open(tmp, "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=FIELDS)
        writer.writeheader()
        for book_id in sorted(books):
            writer.writerow(books[book_id])
    os.replace(tmp, CATALOG_FILE)


def invalidate_cache(book_id):
    """Ask the frontend to remove a book before its catalog data changes."""
    if not CACHE_INVALIDATE_URL:
        return
    requests.post(
        f"{CACHE_INVALIDATE_URL}/internal/invalidate/{book_id}",
        timeout=TIMEOUT,
    ).raise_for_status()


def replicate_book(book):
    """Apply a primary's final book state on the peer replica."""
    if not PEER_URL:
        return
    requests.post(
        f"{PEER_URL}/internal/replicate/{book['id']}",
        json=book,
        timeout=TIMEOUT,
    ).raise_for_status()


def forward_write_to_primary(body):
    """Forward a write received by a replica to the designated primary."""
    try:
        response = requests.put(
            f"{WRITE_PRIMARY_URL}/update/{request.view_args['book_id']}",
            json=body,
            timeout=TIMEOUT,
        )
        return jsonify(response.json()), response.status_code
    except requests.RequestException as e:
        log.error("catalog primary unavailable: %s", e)
        return jsonify({"error": "catalog primary unavailable"}), 503
    except ValueError:
        return jsonify({"error": "bad response from catalog primary"}), 502


def restock_loop():
    """Background thread simulating periodic arrival of new stock."""
    while True:
        time.sleep(RESTOCK_INTERVAL)
        try:
            with lock:
                books = load_books()
                for book in books.values():
                    invalidate_cache(book["id"])
                    book["quantity"] += RESTOCK_AMOUNT
                save_books(books)
                for book in books.values():
                    replicate_book(book)
        except requests.RequestException as e:
            log.error("periodic restock failed: %s", e)
            continue
        log.info("periodic restock: +%d copies of every book", RESTOCK_AMOUNT)


# ------------------------------------------------------------------ query ---

@app.get("/query/subject/<path:topic>")
@app.get("/search/<path:topic>")
def query_by_subject(topic):
    """Return id and title of every book whose topic matches (case-insensitive)."""
    with lock:
        books = load_books()
    matches = [
        {"id": b["id"], "title": b["title"]}
        for b in books.values()
        if b["topic"].lower() == topic.strip().lower()
    ]
    log.info("query-by-subject %r -> %d match(es)", topic, len(matches))
    return jsonify(matches)


@app.get("/query/item/<int:book_id>")
@app.get("/info/<int:book_id>")
def query_by_item(book_id):
    """Return every stored detail of one book."""
    with lock:
        book = load_books().get(book_id)
    if book is None:
        log.info("query-by-item %d -> not found", book_id)
        return jsonify({"error": f"book {book_id} not found"}), 404
    log.info("query-by-item %d -> %s (qty=%d, price=%s)",
             book_id, book["title"], book["quantity"], book["price"])
    return jsonify(book)


# ----------------------------------------------------------------- update ---

@app.put("/update/<int:book_id>")
def update(book_id):
    """Update price and/or stock of a book.

    JSON body, every field optional:
        {"price": 42.5}            set a new price
        {"quantity_delta": -1}     add to / subtract from stock
        {"quantity": 20}           set stock to an absolute value

    A change that would make stock negative is rejected with 409, which is how
    the order service learns that a book sold out between its check and its
    decrement.
    """
    body = request.get_json(silent=True)
    if not isinstance(body, dict):
        return jsonify({"error": "expected a JSON object body"}), 400
    if WRITE_PRIMARY_URL:
        return forward_write_to_primary(body)

    try:
        new_price = float(body["price"]) if "price" in body else None
        abs_qty = int(body["quantity"]) if "quantity" in body else None
        delta = int(body.get("quantity_delta", 0))
    except (TypeError, ValueError):
        return jsonify({"error": "price, quantity and quantity_delta must be numbers"}), 400
    if new_price is not None and new_price < 0:
        return jsonify({"error": "price must be non-negative"}), 400

    with lock:
        books = load_books()
        book = books.get(book_id)
        if book is None:
            return jsonify({"error": f"book {book_id} not found"}), 404

        new_qty = (book["quantity"] if abs_qty is None else abs_qty) + delta
        if new_qty < 0:
            log.info("update %d rejected: stock would become %d", book_id, new_qty)
            return jsonify({"error": "out of stock", "quantity": book["quantity"]}), 409

        try:
            invalidate_cache(book_id)
        except requests.RequestException as e:
            log.error("update %d rejected: cache invalidation failed (%s)", book_id, e)
            return jsonify({"error": "cache service unavailable"}), 503

        if new_price is not None:
            book["price"] = new_price
        book["quantity"] = new_qty
        save_books(books)

    try:
        replicate_book(book)
    except requests.RequestException as e:
        log.error("update %d saved locally but peer replication failed (%s)", book_id, e)
        return jsonify({"error": "catalog replica unavailable"}), 503

    log.info("update %d -> qty=%d, price=%s", book_id, book["quantity"], book["price"])
    return jsonify(book)


@app.post("/internal/replicate/<int:book_id>")
def replicate(book_id):
    """Apply an exact, idempotent state received from the primary replica."""
    body = request.get_json(silent=True)
    if not isinstance(body, dict):
        return jsonify({"error": "expected a JSON object body"}), 400
    if body.get("id") != book_id:
        return jsonify({"error": "replicated book id does not match the URL"}), 400
    try:
        replicated = {
            "id": book_id,
            "title": str(body["title"]),
            "topic": str(body["topic"]),
            "quantity": int(body["quantity"]),
            "price": float(body["price"]),
        }
    except (KeyError, TypeError, ValueError):
        return jsonify({"error": "invalid replicated book"}), 400
    if replicated["quantity"] < 0 or replicated["price"] < 0:
        return jsonify({"error": "replicated quantity and price must be non-negative"}), 400

    with lock:
        books = load_books()
        if book_id not in books:
            return jsonify({"error": f"book {book_id} not found"}), 404
        books[book_id] = replicated
        save_books(books)
    log.info("replicated book %d -> qty=%d, price=%s",
             book_id, replicated["quantity"], replicated["price"])
    return jsonify(replicated)


init_storage()
if RESTOCK_INTERVAL > 0 and not WRITE_PRIMARY_URL:
    threading.Thread(target=restock_loop, daemon=True).start()

if __name__ == "__main__":
    # threaded=True: each request runs in its own thread, giving concurrency.
    app.run(host="0.0.0.0", port=int(os.environ.get("PORT", "5001")), threaded=True)
