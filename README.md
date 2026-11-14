# Bazar.com

The world's smallest book store: a multi-tier online store made of three
Flask microservices (frontend, catalog, order) that talk over HTTP REST. Each
service runs in its own Docker container, managed with Docker Compose.

```
client ──▶ frontend :5000 ──▶ catalog :5001  (books, stock, prices — catalog.csv)
                     └──────▶ order   :5002  (purchases — orders.csv) ──▶ catalog
```

- Design document: [docs/design.md](docs/design.md)
- Sample output: [docs/output.txt](docs/output.txt)

## Running with Docker Compose

Requirements: Docker with the Compose plugin, and Python 3.8+ on the host for
the client.

```bash
docker compose up --build -d        # build and start the three containers
docker compose ps                   # all three should be "running"

pip install -r client/requirements.txt
python client/client.py demo        # scripted tour of every operation

docker compose logs -f              # watch each service's log messages
docker compose down                 # stop (data is kept in named volumes)
docker compose down -v              # stop and reset the catalog/order data
```

## Running without Docker

Run each service in its own terminal:

```bash
pip install -r order/requirements.txt          # flask + requests
python catalog/app.py                          # :5001
python order/app.py                            # :5002
python frontend/app.py                         # :5000
```

To put the services on different machines, set the backend addresses, e.g.
`CATALOG_URL=http://10.0.0.5:5001 ORDER_URL=http://10.0.0.6:5002 python frontend/app.py`.

## Client commands

```bash
python client/client.py search "distributed systems"   # books in a topic
python client/client.py info 2                         # details of book 2
python client/client.py purchase 2                     # buy one copy
python client/client.py restock 2 10                   # add 10 copies (catalog update)
python client/client.py set-stock 2 0                  # set exact stock
python client/client.py price 2 45                     # change price (catalog update)
python client/client.py orders                         # list the order log
python client/client.py stress 3 20                    # 20 concurrent purchases
python client/client.py demo                           # everything above
```

Use `--frontend`, `--catalog` and `--order` (or `FRONTEND_URL`, `CATALOG_URL`
and `ORDER_URL`) to point the client at other hosts. Any HTTP client works
too, for example `curl http://localhost:5000/info/2` or
`curl -X POST http://localhost:5000/purchase/2`.

## REST API

| Service  | Method | Endpoint                 | Purpose                                  |
|----------|--------|--------------------------|------------------------------------------|
| frontend | GET    | `/search/<topic>`        | books in a topic → `[{id, title}]`       |
| frontend | GET    | `/info/<id>`             | `{id, title, topic, quantity, price}`    |
| frontend | POST   | `/purchase/<id>`         | buy one copy                             |
| catalog  | GET    | `/query/subject/<topic>` | query-by-subject (alias `/search/...`)   |
| catalog  | GET    | `/query/item/<id>`       | query-by-item (alias `/info/...`)        |
| catalog  | PUT    | `/update/<id>`           | body: `price`, `quantity`, `quantity_delta` |
| order    | POST   | `/purchase/<id>`         | check stock, decrement, record order     |
| order    | GET    | `/orders`                | full order log                           |

Books: 1 *How to get a good grade in DOS in 40 minutes a day* and 2 *RPCs for
Noobs* (topic `distributed systems`); 3 *Xen and the Art of Surviving
Undergraduate School* and 4 *Cooking for the Impatient Undergrad* (topic
`undergraduate school`).
