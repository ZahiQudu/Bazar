"""
Order microservice for Bazar.com.

Exposes a single operation over REST:

    POST /purchase/<id>   buy one copy of a book
    GET  /orders          list every order recorded so far (handy for testing)

A purchase first queries the catalog service to verify the book is in stock,
then asks the catalog to decrement the stock by one. Successful orders are
appended to a CSV order log on disk.
"""

import csv
import logging
import os
import threading
from datetime import datetime, timezone

import requests
from flask import Flask, jsonify, request
from werkzeug.exceptions import HTTPException

CATALOG_URL = os.environ.get("CATALOG_URL", "http://127.0.0.1:5001").rstrip("/")
PEER_URL = os.environ.get("PEER_URL", "").rstrip("/")
WRITE_PRIMARY_URL = os.environ.get("WRITE_PRIMARY_URL", "").rstrip("/")
DATA_DIR = os.environ.get("DATA_DIR", os.path.join(os.path.dirname(__file__), "data"))
ORDERS_FILE = os.path.join(DATA_DIR, "orders.csv")
FIELDS = ["order_id", "book_id", "title", "price", "timestamp"]
TIMEOUT = 5  # seconds to wait for the catalog before giving up

logging.basicConfig(level=logging.INFO, format="[order] %(asctime)s %(message)s")
log = logging.getLogger("order")

app = Flask(__name__)
lock = threading.Lock()  # guards the order log and the order-id counter


@app.errorhandler(HTTPException)
def json_error(e):
    """Return Flask's built-in errors (bad URL, wrong method, ...) as JSON."""
    return jsonify({"error": e.description}), e.code


def init_storage():
    """Create an empty order log with a header row if none exists."""
    os.makedirs(DATA_DIR, exist_ok=True)
    if not os.path.exists(ORDERS_FILE):
        with open(ORDERS_FILE, "w", newline="", encoding="utf-8") as f:
            csv.writer(f).writerow(FIELDS)


def read_orders():
    """Load the order log, converting the numeric CSV columns back to numbers."""
    with open(ORDERS_FILE, newline="", encoding="utf-8") as f:
        orders = list(csv.DictReader(f))
    for o in orders:
        o["order_id"] = int(o["order_id"])
        o["book_id"] = int(o["book_id"])
        o["price"] = float(o["price"])
    return orders


def record_order(book):
    """Append one order to the log and return it. Order ids are sequential."""
    with lock:
        order_id = len(read_orders()) + 1
        order = {
            "order_id": order_id,
            "book_id": book["id"],
            "title": book["title"],
            "price": book["price"],
            "timestamp": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        }
        with open(ORDERS_FILE, "a", newline="", encoding="utf-8") as f:
            csv.DictWriter(f, fieldnames=FIELDS).writerow(order)
    return order


def replicate_order(order):
    """Apply a primary's committed order on the peer replica."""
    if not PEER_URL:
        return
    requests.post(
        f"{PEER_URL}/internal/replicate",
        json=order,
        timeout=TIMEOUT,
    ).raise_for_status()


def forward_purchase_to_primary(book_id):
    """Forward a purchase received by a replica to the designated primary."""
    try:
        response = requests.post(
            f"{WRITE_PRIMARY_URL}/purchase/{book_id}",
            timeout=TIMEOUT,
        )
        return jsonify(response.json()), response.status_code
    except requests.RequestException as e:
        log.error("order primary unavailable: %s", e)
        return jsonify({"error": "order primary unavailable"}), 503
    except ValueError:
        return jsonify({"error": "bad response from order primary"}), 502


@app.post("/purchase/<int:book_id>")
def purchase(book_id):
    if WRITE_PRIMARY_URL:
        return forward_purchase_to_primary(book_id)

    try:
        # Step 1: verify the item exists and is in stock.
        info = requests.get(f"{CATALOG_URL}/query/item/{book_id}", timeout=TIMEOUT)
        if info.status_code == 404:
            log.info("purchase %d failed: no such book", book_id)
            return jsonify({"success": False, "error": f"book {book_id} not found"}), 404
        info.raise_for_status()
        book = info.json()
        if book["quantity"] <= 0:
            log.info("purchase %d failed: %s is out of stock", book_id, book["title"])
            return jsonify({"success": False, "error": "out of stock", "title": book["title"]}), 409

        # Step 2: decrement stock. The catalog checks again under its own
        # lock, so if another client grabbed the last copy in between, we
        # get 409 here instead of overselling.
        upd = requests.put(f"{CATALOG_URL}/update/{book_id}",
                           json={"quantity_delta": -1}, timeout=TIMEOUT)
        if upd.status_code == 409:
            log.info("purchase %d failed: %s sold out concurrently", book_id, book["title"])
            return jsonify({"success": False, "error": "out of stock", "title": book["title"]}), 409
        upd.raise_for_status()
    except requests.RequestException as e:
        log.error("purchase %d failed: catalog unreachable (%s)", book_id, e)
        return jsonify({"success": False, "error": "catalog service unavailable"}), 503

    order = record_order(book)
    try:
        replicate_order(order)
    except requests.RequestException as e:
        log.error("purchase %d recorded locally but peer replication failed (%s)", book_id, e)
        return jsonify({"error": "order replica unavailable"}), 503

    log.info("bought book %s (order #%d)", book["title"], order["order_id"])
    return jsonify({"success": True, "message": f"bought book {book['title']}", "order": order})


@app.get("/orders")
def list_orders():
    with lock:
        orders = read_orders()
    return jsonify(orders)


@app.post("/internal/replicate")
def replicate():
    """Apply an exact, idempotent order received from the primary replica."""
    body = request.get_json(silent=True)
    if not isinstance(body, dict):
        return jsonify({"error": "expected a JSON object body"}), 400
    try:
        order = {
            "order_id": int(body["order_id"]),
            "book_id": int(body["book_id"]),
            "title": str(body["title"]),
            "price": float(body["price"]),
            "timestamp": str(body["timestamp"]),
        }
    except (KeyError, TypeError, ValueError):
        return jsonify({"error": "invalid replicated order"}), 400
    if order["order_id"] < 1 or order["book_id"] < 1 or order["price"] < 0:
        return jsonify({"error": "replicated order values must be valid"}), 400

    with lock:
        orders = read_orders()
        existing = next((item for item in orders if item["order_id"] == order["order_id"]), None)
        if existing is not None:
            if existing != order:
                return jsonify({"error": "order id conflicts with an existing order"}), 409
            return jsonify(existing)
        if order["order_id"] != len(orders) + 1:
            return jsonify({"error": "replicated order id is out of sequence"}), 409
        with open(ORDERS_FILE, "a", newline="", encoding="utf-8") as f:
            csv.DictWriter(f, fieldnames=FIELDS).writerow(order)
    log.info("replicated order #%d for book %d", order["order_id"], order["book_id"])
    return jsonify(order)


init_storage()

if __name__ == "__main__":
    app.run(host="0.0.0.0", port=int(os.environ.get("PORT", "5002")), threaded=True)
