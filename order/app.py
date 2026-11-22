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
from flask import Flask, jsonify
from werkzeug.exceptions import HTTPException

CATALOG_URL = os.environ.get("CATALOG_URL", "http://127.0.0.1:5001").rstrip("/")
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


@app.post("/purchase/<int:book_id>")
def purchase(book_id):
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
    log.info("bought book %s (order #%d)", book["title"], order["order_id"])
    return jsonify({"success": True, "message": f"bought book {book['title']}", "order": order})


@app.get("/orders")
def list_orders():
    with lock:
        orders = read_orders()
    return jsonify(orders)


init_storage()

if __name__ == "__main__":
    app.run(host="0.0.0.0", port=int(os.environ.get("PORT", "5002")), threaded=True)
