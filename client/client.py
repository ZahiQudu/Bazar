"""
Command-line client for Bazar.com. Runs on the host and talks to the
front-end service over HTTP.

Usage:
    python client.py search "distributed systems"
    python client.py info 2
    python client.py purchase 2
    python client.py restock 2 10          # admin: add stock via the catalog
    python client.py price 2 45            # admin: change price via the catalog
    python client.py orders                # admin: list the order log
    python client.py stress 3 20           # 20 concurrent purchases of book 3
    python client.py demo                  # run a scripted tour of everything

Service addresses default to localhost and can be overridden with
--frontend / --catalog / --order or the matching *_URL env vars.
"""

import argparse
import os
import sys
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime

import requests

TIMEOUT = 15


def log(msg):
    print(f"[client {datetime.now():%H:%M:%S}] {msg}")


def call(method, url, **kwargs):
    """Make a request and return (status, json). Exits on connection errors."""
    try:
        resp = requests.request(method, url, timeout=TIMEOUT, **kwargs)
    except requests.RequestException as e:
        log(f"ERROR: cannot reach {url}: {e}")
        sys.exit(1)
    try:
        return resp.status_code, resp.json()
    except ValueError:
        return resp.status_code, {"error": resp.text}


# -------------------------------------------------------------- printers ---

def print_search(topic, status, data):
    if status != 200:
        log(f"search failed ({status}): {data.get('error')}")
        return
    log(f"search('{topic}') -> {len(data)} book(s)")
    if not data:
        print("    (no books in this topic)")
        return
    print(f"    {'ID':<4} TITLE")
    print(f"    {'-' * 4} {'-' * 52}")
    for book in data:
        print(f"    {book['id']:<4} {book['title']}")


def print_info(book_id, status, data):
    if status != 200:
        log(f"info({book_id}) failed ({status}): {data.get('error')}")
        return
    log(f"info({book_id})")
    print(f"    Title    : {data['title']}")
    print(f"    Topic    : {data['topic']}")
    print(f"    In stock : {data['quantity']}")
    print(f"    Price    : ${data['price']:.2f}")


def print_purchase(book_id, status, data):
    if data.get("success"):
        log(f"{data['message']} (order #{data['order']['order_id']})")
    else:
        log(f"purchase({book_id}) failed ({status}): {data.get('error')}")


# -------------------------------------------------------------- commands ---

def cmd_search(args):
    status, data = call("GET", f"{args.frontend}/search/{args.topic}")
    print_search(args.topic, status, data)


def cmd_info(args):
    status, data = call("GET", f"{args.frontend}/info/{args.id}")
    print_info(args.id, status, data)


def cmd_purchase(args):
    status, data = call("POST", f"{args.frontend}/purchase/{args.id}")
    print_purchase(args.id, status, data)


def cmd_restock(args):
    status, data = call("PUT", f"{args.catalog}/update/{args.id}",
                        json={"quantity_delta": args.amount})
    if status == 200:
        log(f"restocked '{data['title']}' by {args.amount} -> {data['quantity']} in stock")
    else:
        log(f"restock failed ({status}): {data.get('error')}")


def cmd_price(args):
    status, data = call("PUT", f"{args.catalog}/update/{args.id}", json={"price": args.price})
    if status == 200:
        log(f"price of '{data['title']}' is now ${data['price']:.2f}")
    else:
        log(f"price update failed ({status}): {data.get('error')}")


def cmd_set_stock(args):
    status, data = call("PUT", f"{args.catalog}/update/{args.id}", json={"quantity": args.quantity})
    if status == 200:
        log(f"stock of '{data['title']}' set to {data['quantity']}")
    else:
        log(f"set-stock failed ({status}): {data.get('error')}")


def cmd_orders(args):
    status, data = call("GET", f"{args.order}/orders")
    log(f"{len(data)} order(s) recorded")
    for o in data:
        print(f"    #{o['order_id']:<4} book {o['book_id']}  ${float(o['price']):>6.2f}  "
              f"{o['timestamp']}  {o['title']}")


def cmd_stress(args):
    """Fire N purchases at once to show the catalog never oversells."""
    _, before = call("GET", f"{args.frontend}/info/{args.id}")
    log(f"stress: {args.count} concurrent purchases of '{before['title']}' "
        f"(stock before: {before['quantity']})")

    def buy(_):
        return call("POST", f"{args.frontend}/purchase/{args.id}")

    with ThreadPoolExecutor(max_workers=args.count) as pool:
        results = list(pool.map(buy, range(args.count)))

    ok = sum(1 for _, d in results if d.get("success"))
    _, after = call("GET", f"{args.frontend}/info/{args.id}")
    log(f"stress: {ok} succeeded, {args.count - ok} failed (out of stock); "
        f"stock after: {after['quantity']}")
    expected = max(before["quantity"] - args.count, 0)
    verdict = "OK" if after["quantity"] == expected and ok == before["quantity"] - after["quantity"] else "MISMATCH"
    log(f"stress: consistency check {verdict}")


def cmd_demo(args):
    """Scripted walk through every operation, used to produce docs/output.txt."""
    def section(title):
        print(f"\n=== {title} ===")

    section("Search by topic")
    for topic in ["distributed systems", "undergraduate school", "cooking"]:
        status, data = call("GET", f"{args.frontend}/search/{topic}")
        print_search(topic, status, data)

    section("Info for every book")
    for book_id in [1, 2, 3, 4, 99]:
        status, data = call("GET", f"{args.frontend}/info/{book_id}")
        print_info(book_id, status, data)

    section("Purchases")
    for book_id in [1, 2, 2, 99]:
        status, data = call("POST", f"{args.frontend}/purchase/{book_id}")
        print_purchase(book_id, status, data)

    section("Out of stock")
    cmd_set_stock(argparse.Namespace(catalog=args.catalog, id=4, quantity=1))
    for _ in range(2):
        status, data = call("POST", f"{args.frontend}/purchase/4")
        print_purchase(4, status, data)

    section("Restock and price update (catalog update operation)")
    cmd_restock(argparse.Namespace(catalog=args.catalog, id=4, amount=10))
    cmd_price(argparse.Namespace(catalog=args.catalog, id=2, price=45))
    status, data = call("GET", f"{args.frontend}/info/2")
    print_info(2, status, data)

    section("Concurrency: 15 simultaneous buyers, 5 copies")
    cmd_set_stock(argparse.Namespace(catalog=args.catalog, id=3, quantity=5))
    cmd_stress(argparse.Namespace(frontend=args.frontend, id=3, count=15))

    section("Order log")
    cmd_orders(args)


def main():
    p = argparse.ArgumentParser(description="Bazar.com command-line client")
    p.add_argument("--frontend", default=os.environ.get("FRONTEND_URL", "http://127.0.0.1:5000"))
    p.add_argument("--catalog", default=os.environ.get("CATALOG_URL", "http://127.0.0.1:5001"))
    p.add_argument("--order", default=os.environ.get("ORDER_URL", "http://127.0.0.1:5002"))
    sub = p.add_subparsers(dest="command", required=True)

    s = sub.add_parser("search", help="list books in a topic")
    s.add_argument("topic")
    s.set_defaults(func=cmd_search)

    s = sub.add_parser("info", help="show details of a book")
    s.add_argument("id", type=int)
    s.set_defaults(func=cmd_info)

    s = sub.add_parser("purchase", help="buy one copy of a book")
    s.add_argument("id", type=int)
    s.set_defaults(func=cmd_purchase)

    s = sub.add_parser("restock", help="add copies to a book's stock")
    s.add_argument("id", type=int)
    s.add_argument("amount", type=int)
    s.set_defaults(func=cmd_restock)

    s = sub.add_parser("set-stock", help="set a book's stock to an exact value")
    s.add_argument("id", type=int)
    s.add_argument("quantity", type=int)
    s.set_defaults(func=cmd_set_stock)

    s = sub.add_parser("price", help="change a book's price")
    s.add_argument("id", type=int)
    s.add_argument("price", type=float)
    s.set_defaults(func=cmd_price)

    s = sub.add_parser("orders", help="list all recorded orders")
    s.set_defaults(func=cmd_orders)

    s = sub.add_parser("stress", help="send many purchases concurrently")
    s.add_argument("id", type=int)
    s.add_argument("count", type=int)
    s.set_defaults(func=cmd_stress)

    s = sub.add_parser("demo", help="run a scripted tour of every operation")
    s.set_defaults(func=cmd_demo)

    args = p.parse_args()
    for attr in ("frontend", "catalog", "order"):
        setattr(args, attr, getattr(args, attr).rstrip("/"))
    args.func(args)


if __name__ == "__main__":
    main()
