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

import requests
from flask import Flask, jsonify
from werkzeug.exceptions import HTTPException

CATALOG_URL = os.environ.get("CATALOG_URL", "http://127.0.0.1:5001").rstrip("/")
ORDER_URL = os.environ.get("ORDER_URL", "http://127.0.0.1:5002").rstrip("/")
TIMEOUT = 10  # seconds; a purchase makes two catalog calls behind the scenes

logging.basicConfig(level=logging.INFO, format="[frontend] %(asctime)s %(message)s")
log = logging.getLogger("frontend")

app = Flask(__name__)


@app.errorhandler(HTTPException)
def json_error(e):
    """Return Flask's built-in errors (bad URL, wrong method, ...) as JSON."""
    return jsonify({"error": e.description}), e.code


def forward(method, url, service):
    """Call a backend service and relay its JSON body and status code."""
    try:
        resp = requests.request(method, url, timeout=TIMEOUT)
        return jsonify(resp.json()), resp.status_code
    except requests.RequestException as e:
        log.error("%s service unreachable: %s", service, e)
        return jsonify({"error": f"{service} service unavailable"}), 503
    except ValueError:
        # Backend answered with something that is not JSON.
        return jsonify({"error": f"bad response from {service} service"}), 502


@app.get("/search/<path:topic>")
def search(topic):
    log.info("search(%r)", topic)
    return forward("GET", f"{CATALOG_URL}/query/subject/{topic}", "catalog")


@app.get("/info/<int:book_id>")
def info(book_id):
    log.info("info(%d)", book_id)
    return forward("GET", f"{CATALOG_URL}/query/item/{book_id}", "catalog")


@app.post("/purchase/<int:book_id>")
def purchase(book_id):
    log.info("purchase(%d)", book_id)
    return forward("POST", f"{ORDER_URL}/purchase/{book_id}", "order")


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=int(os.environ.get("PORT", "5000")), threaded=True)
