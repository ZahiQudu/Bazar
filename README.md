# Bazar.com - Lab 2

Bazar.com is a small distributed book store built for the Distributed and
Operating Systems course. Lab 2 adds replication, caching, load balancing,
and cache consistency to the three-service Lab 1 design.

## Architecture

The system has one public frontend and two replicas of each backend:

```text
client -> frontend -> catalog-1 / catalog-2
                  -> order-1 / order-2
                         |
                         -> catalog-1 / catalog-2
```

- **frontend**: public entry point, round-robin load balancing, in-process
  LRU cache, and cache invalidation endpoint.
- **catalog-1 / catalog-2**: independent book data, primary-owned writes,
  peer replication, and atomic CSV updates.
- **order-1 / order-2**: independent order logs, primary-owned purchases,
  and idempotent peer replication.

The frontend cache stores successful `search` and `info` responses only.
Purchases and catalog updates always go to the backend. Catalog writes
invalidate the affected item before changing data.

## Run it

Start Docker Desktop, then run:

```bash
docker compose up --build -d
docker compose ps
```

The public ports are:

| Service | Host port |
|---------|-----------|
| frontend | 5000 |
| catalog-1 | 5001 |
| catalog-2 | 5011 |
| order-1 | 5002 |
| order-2 | 5012 |

The client still uses only the frontend for normal operations:

```bash
pip install -r client/requirements.txt
python client/client.py search "distributed systems"
python client/client.py info 2
python client/client.py purchase 2
python client/client.py orders
```

The catalog update commands remain useful for testing:

```bash
python client/client.py restock 2 10
python client/client.py set-stock 2 0
python client/client.py price 2 45
```

To stop the stack:

```bash
docker compose down
docker compose down -v  # also deletes all persisted catalog and order data
```

## Lab 2 catalog

The catalog now contains seven books:

| ID | Title |
|----|-------|
| 1 | How to get a good grade in DOS in 40 minutes a day |
| 2 | RPCs for Noobs |
| 3 | Xen and the Art of Surviving Undergraduate School |
| 4 | Cooking for the Impatient Undergrad |
| 5 | How to finish Project 3 on time |
| 6 | Why theory classes are so hard |
| 7 | Spring in the Pioneer Valley |

## Cache and replica checks

View cache hit/miss/eviction counters:

```bash
curl http://localhost:5000/internal/cache/stats
```

Run the automated Lab 2 tests:

```bash
python -m unittest discover -s tests -p "test_*.py" -v
```

Run the benchmark against a deployed frontend:

```bash
python client/benchmark.py \
  --frontend http://127.0.0.1:5000 \
  --catalog http://127.0.0.1:5001 \
  --iterations 100 \
  --cache-mode enabled \
  --output docs/performance.csv
```

Run the same command with `--cache-mode disabled` against a frontend started
with `CACHE_MAX_ITEMS=0` to compare uncached query latency.

## Documentation

- [Lab 2 design](docs/design.md)
- [Lab 2 run output](docs/lab2-output.txt)
- [Performance results](docs/performance.csv)
- [Original Lab 1 output](docs/output.txt)
