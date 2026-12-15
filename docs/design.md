# Bazar.com - Lab 2 Design

## 1. Overview

Lab 2 turns the Lab 1 Bazar.com prototype into a replicated, cached service
topology. The public API remains simple, while the backend is split into two
catalog replicas and two order replicas. The frontend is the only externally
visible application node.

The main goals are to:

- distribute read requests between catalog replicas;
- distribute order requests between order replicas;
- keep replica databases synchronized;
- reduce repeated lookup latency with an in-process cache;
- invalidate cached data before a catalog write;
- preserve the existing Lab 1 client commands; and
- package the complete topology with Docker Compose.

The three new books from the handout are IDs 5, 6, and 7. Existing book IDs,
API paths, and CSV formats remain compatible with Lab 1.

## 2. Architecture

```text
                         +----------------------+
                         |       frontend       |
                         | round-robin routing  |
                         | LRU cache + TTL      |
                         +----------+-----------+
                                    |
                 +------------------+------------------+
                 |                                     |
        +--------v--------+                   +--------v--------+
        |   catalog-1    | <----writes----> |   catalog-2    |
        | primary writes |                   | replica writes |
        +-----------------+                   +-----------------+
                 ^                                     ^
                 |                                     |
        +--------+--------+                   +--------+--------+
        |    order-1     | <----orders----> |    order-2     |
        | primary writes |                   | replica writes |
        +-----------------+                   +-----------------+
```

The frontend uses comma-separated `CATALOG_URLS` and `ORDER_URLS` settings.
Its round-robin selector is protected by a lock, so concurrent requests still
receive a deterministic alternating sequence.

Catalog-1 is the catalog write primary. Catalog-2 forwards write requests to
catalog-1. Order-1 is the order write primary. Order-2 forwards purchases to
order-1. Reads remain distributed across both catalog replicas.

Each backend replica has an independent named Docker volume:

- `catalog-1-data`
- `catalog-2-data`
- `order-1-data`
- `order-2-data`

This keeps the replicas physically separate and makes synchronization visible
instead of relying on a shared database file.

## 3. Request flow

### Search and item lookup

1. The client calls the frontend.
2. The frontend checks the cache.
3. On a cache hit, it returns the saved JSON directly.
4. On a miss, it selects the next catalog replica with round-robin routing.
5. The catalog reads its CSV under its process-wide lock and returns the result.
6. The frontend stores successful lookup responses in the cache.

Search responses are cached by normalized topic. Item responses are cached by
book ID.

### Purchase

1. The frontend selects an order replica.
2. If the selected node is order-2, it forwards the request to order-1.
3. Order-1 asks the catalog for the book and checks stock.
4. Order-1 sends `quantity_delta: -1` to the catalog.
5. The catalog performs a second stock check while holding its lock, writes the
   new quantity, and replicates the final book state to catalog-2.
6. Order-1 appends an order with a sequential ID and replicates that exact order
   to order-2.
7. The client receives the created order.

The catalog's locked check-and-decrement is the critical section that prevents
overselling. The order primary keeps order IDs deterministic.

## 4. Cache design

The cache is integrated into the frontend process, as allowed by the handout.
It is a bounded LRU cache with a configurable TTL:

- `CACHE_MAX_ITEMS` controls capacity; the default is 128.
- `CACHE_TTL_SECONDS` controls expiry; the default is 30 seconds.
- Only successful catalog lookup responses are cached.
- Purchases and catalog updates bypass the cache.
- Cache access is protected by a lock.
- Expired entries are removed lazily during lookup.

The frontend exposes `GET /internal/cache/stats` with size, hits, misses,
evictions, invalidations, capacity, and TTL. This makes cache behavior easy to
verify and measure.

## 5. Consistency

Catalog writes use server-push invalidation:

1. The primary invalidates the item's frontend cache entry.
2. The primary updates its CSV under the lock.
3. The primary sends the final book state to the peer.
4. The peer applies the exact state through an idempotent internal endpoint.

The invalidation occurs before the database write, so a request that arrives
after invalidation cannot receive stale item data from the cache. A request
that already read the old value may finish before the write, which is normal
for an operation that began before invalidation.

Order replication uses an idempotent endpoint keyed by `order_id`. Repeating
the same order is harmless. A conflicting order with the same ID is rejected,
and an out-of-sequence order is rejected so the peer log cannot be silently
corrupted.

Synchronous replication is intentionally simple and visible. If a peer is
unavailable, the primary reports a 503 after its local write. This avoids
claiming that the system has a fully atomic distributed transaction, but it
also means a failed peer call needs repair or replay in a production system.

## 6. Docker topology

Docker Compose creates five application containers and four persistent
volumes. The host-facing ports are:

| Container | Host port | Internal port |
|-----------|-----------|---------------|
| frontend | 5000 | 5000 |
| catalog-1 | 5001 | 5001 |
| catalog-2 | 5011 | 5001 |
| order-1 | 5002 | 5002 |
| order-2 | 5012 | 5002 |

The containers communicate through service names on the Compose network.
The frontend routes reads to both catalog replicas and purchases to both order
replicas. The primary/peer URLs are explicit environment variables.

## 7. Experimental results

The benchmark ran 100 iterations against two live local frontend
configurations using the actual Flask applications and HTTP endpoints. The
cache-enabled frontend used the default LRU settings; the cache-disabled
frontend used `CACHE_MAX_ITEMS=0`. The raw values are in
`docs/performance.csv`.

| Scenario | Cache mode | Average (ms) | p50 (ms) | p95 (ms) |
|----------|------------|--------------|----------|----------|
| Query cold | enabled | 18.610 | 16.818 | 39.341 |
| Query warm | enabled | 9.022 | 5.335 | 27.211 |
| Cache invalidation | enabled | 10.189 | 4.869 | 26.337 |
| Purchase | enabled | 24.906 | 30.012 | 40.069 |
| Query uncached | disabled | 21.614 | 22.560 | 36.995 |
| Purchase | disabled | 17.620 | 11.160 | 36.926 |

In this run, a warm cached lookup was 51.5% faster than a cold lookup and
58.2% faster than the uncached query average. The invalidation call added
about 10.2 ms on average, which is the consistency cost paid by a write before
the subsequent cache miss. Purchase latency is not improved by the read cache:
the request must still update stock and replicate order state. The purchase
numbers differ between runs because of local scheduling noise, so they should
not be interpreted as a caching effect.

## 8. Trade-offs and limitations

- **Integrated cache:** it is easy to deploy and has no extra network hop, but
  it is lost whenever the frontend restarts and cannot be shared by multiple
  frontend instances.
- **Round-robin routing:** simple and fair, but it does not consider replica
  health or load.
- **Primary-owned writes:** they keep order IDs and write ordering simple, but
  the primary is a write bottleneck.
- **Synchronous replication:** it makes the success path easy to understand,
  but it is not a distributed transaction and cannot repair a failed peer
  automatically.
- **CSV persistence:** it is readable and appropriate for the small lab data,
  but a database would provide stronger transactional guarantees and better
  concurrency.
- **No authentication:** the internal endpoints are trusted because they are
  on the private Compose network.

## 9. Running and verifying

```bash
docker compose up --build -d
python -m unittest discover -s tests -p "test_*.py" -v
python client/client.py search "distributed systems"
python client/client.py info 2
python client/client.py purchase 2
curl http://localhost:5000/internal/cache/stats
```

To run the benchmark:

```bash
python client/benchmark.py --iterations 100 --cache-mode enabled
python client/benchmark.py --iterations 100 --cache-mode disabled
```

The disabled run requires a separate frontend process with
`CACHE_MAX_ITEMS=0`. The generated output is in `docs/lab2-output.txt`, and the
raw benchmark data is in `docs/performance.csv`.

## 10. Possible improvements

- Add health checks and retry a failed replica write from a durable queue.
- Use a database transaction and a replica consensus protocol.
- Add cache invalidation for search results if catalog entries can be added or
  removed dynamically.
- Replace round-robin routing with least-loaded routing and health-aware
  failover.
- Add authentication and authorization for internal endpoints.
- Use a production WSGI server and add request tracing and histograms.
