# Bazar.com — Design Document

Lab 1, Distributed and Operating Systems, Fall 2026

## 1. Overview

Bazar.com is a four-book online store built as three small microservices that
talk to each other only through HTTP REST calls with JSON bodies:

| Service  | Port | Role                                                        | State on disk        |
|----------|------|-------------------------------------------------------------|----------------------|
| frontend | 5000 | Entry point for clients: `search`, `info`, `purchase`       | none (stateless)     |
| catalog  | 5001 | Owns books (title, topic, stock, price): `query`, `update`  | `data/catalog.csv`   |
| order    | 5002 | Processes purchases and keeps the order log                 | `data/orders.csv`    |

```
               search / info                  purchase
 client ───────────────────▶  frontend  ──────────────────┐
                                  │                        ▼
                                  │ query               order
                                  ▼                        │
                               catalog  ◀── query ─────────┤
                                        ◀── update ────────┘
```

Each service is a separate Python process built with **Flask**, a micro web
framework, and runs in its own Docker container managed by
`docker-compose.yml`. A command-line client (`client/client.py`) runs on the
host and uses only the frontend for user operations.

## 2. REST interface

**Frontend** (what clients call)

| Method | Path               | Forwards to                          |
|--------|--------------------|--------------------------------------|
| GET    | `/search/<topic>`  | catalog `GET /query/subject/<topic>` |
| GET    | `/info/<id>`       | catalog `GET /query/item/<id>`       |
| POST   | `/purchase/<id>`   | order `POST /purchase/<id>`          |

**Catalog**

| Method | Path                     | Description                                                                |
|--------|--------------------------|----------------------------------------------------------------------------|
| GET    | `/query/subject/<topic>` | Query-by-subject → `[{"id", "title"}, ...]` (alias `/search/<topic>`)      |
| GET    | `/query/item/<id>`       | Query-by-item → `{"id","title","topic","quantity","price"}` (alias `/info/<id>`) |
| PUT    | `/update/<id>`           | JSON body with any of `price`, `quantity` (absolute), `quantity_delta`     |

**Order**

| Method | Path             | Description                                |
|--------|------------------|--------------------------------------------|
| POST   | `/purchase/<id>` | Buy one copy; returns the created order    |
| GET    | `/orders`        | List every recorded order (for testing)    |

Arguments are passed in the URL, as the lab suggests (topics with spaces are
URL-encoded, e.g. `/search/distributed%20systems`). Every response is JSON.
Errors use HTTP status codes plus an `{"error": ...}` body: 404 means unknown
book, 409 means out of stock, 503 means a backend service is unreachable.

## 3. How it works

**Search / info.** The frontend logs the request and makes the matching
catalog query. It sends back the catalog's JSON and status code unchanged.
The catalog reads the CSV under a lock and filters by topic (case-insensitive)
or looks the book up by id.

**Purchase.** This follows the steps in the lab handout:

1. The frontend forwards `POST /purchase/<id>` to the order service.
2. The order service calls `GET /query/item/<id>` on the catalog. Unknown
   book → 404. Quantity 0 → 409 "out of stock".
3. The order service calls `PUT /update/<id>` with `{"quantity_delta": -1}`.
4. The catalog takes its lock, reloads the CSV, and checks again that the new
   stock would not be negative. It then writes the file and releases the
   lock. If another buyer took the last copy between steps 2 and 4, the
   catalog answers 409 and the order fails cleanly.
5. On success the order service appends a row to `orders.csv`, logs
   `bought book <title>`, and returns the order to the client.

**Restocking.** The `update` endpoint can raise stock or change the price at
any time (the client's `restock`, `set-stock` and `price` commands use it).
To simulate new stock arriving periodically, the catalog can also run a
background thread. Every `RESTOCK_INTERVAL` seconds it adds `RESTOCK_AMOUNT`
copies of every book. Docker Compose sets this to 5 copies every 60 s.

**Concurrency.** Flask runs with `threaded=True`, so each request gets its
own thread. Shared state is protected by one `threading.Lock` per service.
In the catalog, every read-modify-write of the CSV is one critical section,
which is what prevents overselling. The client's `stress` command tests this.
It sends N purchases at once and checks that the number of successful orders
equals the stock consumed. The sample run in `docs/output.txt` sends 15
buyers at 5 copies: exactly 5 succeed.

**Persistence.** Both backends store their data in CSV files, created with
seed data on first start. The catalog writes the new CSV to a temp file and
then calls `os.replace`, which is atomic. A crash mid-write therefore leaves
the old file intact. The order log is append-only. In Docker, the data
directories are named volumes, so they survive container restarts.

**Distribution.** No service hard-codes another's address. The frontend
reads `CATALOG_URL` and `ORDER_URL`, and the order service reads
`CATALOG_URL`. Compose sets these to the service names (`http://catalog:5001`).
To run the services on different machines, set the variables to those
machines' addresses.

## 4. Design trade-offs

- **Flask over a heavier framework.** Each service is one short file. The
  built-in threaded server gives concurrency without hand-written thread
  code. The cost is that Flask's development server is not a production
  server.
- **CSV over SQLite.** The data is four rows plus an append-only log. CSV is
  the simplest format the lab allows and is easy to inspect by hand. The cost
  is that the catalog rewrites the whole file on every update and gets its
  atomicity from a process-wide lock instead of database transactions. SQLite
  would scale better and provide transactions for free.
- **Stock check in two places.** The order service checks stock first, as the
  spec requires. The catalog checks again during the update, because that is
  the only place where check and decrement can happen atomically. The first
  check gives a quick, clear answer for the common case. The second check is
  what guarantees correctness.
- **Order service talks to the catalog directly.** This follows the diagram
  in the handout. The frontend never changes state itself; it only routes
  requests.
- **Pass-through error codes.** The frontend relays backend status codes
  instead of turning everything into 200 + message. Clients can then tell
  "not found", "sold out" and "service down" apart.
- **Admin operations bypass the frontend.** `update` is not a user operation
  in the spec, so the client calls the catalog directly for restocking and
  price changes. The frontend exposes only what end users should do.

## 5. Known limitations

- **A purchase is not a distributed transaction.** If the order service
  crashes after the catalog has decremented stock but before the order is
  written to `orders.csv`, one copy disappears with no order recorded. The
  same happens if the decrement succeeds but the response is lost in
  transit.
- **The catalog cannot be replicated as-is.** Consistency relies on an
  in-process lock. Two catalog processes sharing one CSV would oversell.
- **No authentication.** Anyone who can reach port 5001 can change prices or
  stock.
- **Order ids come from counting rows in the log.** This is O(n) per order
  and would break if the log were edited by hand.
- **Exact topic match.** `search` needs the full topic name ("distributed
  systems"); partial matches like "distributed" return nothing.
- **Unbounded restocking.** Periodic restocking has no upper limit, so stock
  keeps growing while the system runs.

## 6. Possible improvements

- **Move to SQLite.** Use `UPDATE books SET quantity = quantity - 1 WHERE
  id = ? AND quantity > 0` and check the affected row count. That replaces
  the lock with a database transaction and allows several worker processes.
- **Make purchases safe across failures.** Write a "pending" order before
  decrementing stock and mark it "done" afterwards. On startup, finish or
  undo any pending orders (a simple saga). Add an idempotency key so client
  retries cannot buy twice.
- **Caching.** The frontend could cache `search` and `info` results. The
  catalog would then send invalidations to the frontend whenever an item
  changes (a likely next lab).
- **Replication and load balancing.** Run several frontend and catalog
  replicas behind a load balancer. This needs the database change above plus
  a consistency protocol between catalog replicas.
- **Production server and security.** Serve each app with gunicorn, protect
  `/update` with an API token, and add health-check endpoints for Compose.

## 7. How to run

See `README.md` in the repository root for full instructions. In short:

```bash
docker compose up --build          # starts the three containers
pip install -r client/requirements.txt
python client/client.py demo        # scripted tour of every operation
python client/client.py search "distributed systems"
python client/client.py info 2
python client/client.py purchase 2
docker compose logs -f              # per-service log messages
```
