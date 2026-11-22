# Bazar.com

This is my solution for Lab 1 of the Distributed and Operating Systems course.
Bazar.com is a tiny online book store that sells exactly four books. It's split
into three small services that talk to each other over HTTP/REST:

- **frontend** (port 5000): the only part the client talks to. It takes
  search, info and purchase requests and passes them to the right backend.
- **catalog** (port 5001): keeps the books, their topic, stock and price in a
  CSV file.
- **order** (port 5002): handles purchases. It asks the catalog whether the
  book is in stock, tells it to reduce the stock by one, and saves the order
  in its own CSV file.

All three are written in Python with Flask, and each one runs in its own
Docker container.

The design document is in [docs/design.md](docs/design.md) and the output from
a full run is in [docs/output.txt](docs/output.txt).

## How to run it

You need Docker Desktop (make sure it's open and says "Engine running") and
Python on your machine for the client.

From the project folder:

```bash
docker compose up --build -d
```

The first time takes a minute because it builds the images. After that you can
check that the three containers are up with `docker compose ps`, or just look
at the Containers tab in Docker Desktop.

Then install the client's only dependency and try it out:

```bash
pip install -r client/requirements.txt
python client/client.py demo
```

`demo` goes through everything: searching, getting info, buying books, a book
running out of stock, restocking, changing a price, and a concurrency test
where 15 buyers try to buy 5 copies at the same time (only 5 should succeed).

If you want to see what each service is printing while you use it, open
another terminal and run:

```bash
docker compose logs -f
```

To stop everything:

```bash
docker compose down       # stops the containers, keeps the data
docker compose down -v    # stops them and resets the books and orders
```

## Using the client

```bash
python client/client.py search "distributed systems"
python client/client.py search "undergraduate school"
python client/client.py info 2
python client/client.py purchase 2
python client/client.py orders
```

There are also a few "admin" commands that go straight to the catalog's update
operation, which I used for testing:

```bash
python client/client.py restock 2 10     # add 10 copies of book 2
python client/client.py set-stock 2 0    # set the stock to an exact number
python client/client.py price 2 45       # change the price of book 2
python client/client.py stress 3 20      # 20 purchases of book 3 at once
```

You can also open the GET endpoints in a browser, for example
http://localhost:5000/search/distributed%20systems or
http://localhost:5000/info/2. Just going to `localhost:5000` gives "Not Found"
because there's no home page, only the endpoints. Purchase is a POST request,
so for that use the client (or `curl -X POST http://localhost:5000/purchase/2`).

## Running without Docker

If Docker isn't available, the services also run as normal Python programs.
Open three terminals and run one in each:

```bash
pip install -r order/requirements.txt
python catalog/app.py
python order/app.py
python frontend/app.py
```

The services find each other through the `CATALOG_URL` and `ORDER_URL`
environment variables. By default they look on the same machine, but you can
point them at other machines to run things in a really distributed way, e.g.
`CATALOG_URL=http://10.0.0.5:5001 python frontend/app.py`.

## The endpoints

Frontend:
- `GET /search/<topic>` returns the id and title of every book in that topic
- `GET /info/<id>` returns title, topic, quantity in stock and price
- `POST /purchase/<id>` buys one copy

Catalog:
- `GET /query/subject/<topic>` (same as `/search/<topic>`)
- `GET /query/item/<id>` (same as `/info/<id>`)
- `PUT /update/<id>` with a JSON body containing `price`, `quantity` or
  `quantity_delta`

Order:
- `POST /purchase/<id>`
- `GET /orders` lists all the orders so far

## The books

| ID | Title                                              | Topic                |
|----|----------------------------------------------------|----------------------|
| 1  | How to get a good grade in DOS in 40 minutes a day | distributed systems  |
| 2  | RPCs for Noobs                                     | distributed systems  |
| 3  | Xen and the Art of Surviving Undergraduate School  | undergraduate school |
| 4  | Cooking for the Impatient Undergrad                | undergraduate school |

Each book starts with 10 copies, and while it's running in Docker the catalog
adds 5 more copies of every book each minute to simulate new stock arriving.
