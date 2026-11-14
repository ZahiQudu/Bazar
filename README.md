# Bazar.com – Distributed Online Bookstore

## Overview

**Bazar.com** is a small distributed online bookstore developed as the solution for **Lab 1 of the Distributed and Operating Systems course**.

The application sells exactly four books and is built using three independent services that communicate with each other through HTTP/REST APIs.

The system consists of the following services:

| Service | Port | Responsibility |
|---|---:|---|
| **Frontend** | 5000 | Handles client requests and forwards them to the appropriate backend service. |
| **Catalog** | 5001 | Manages book information, topics, prices, and stock quantities using a CSV file. |
| **Order** | 5002 | Processes purchases, communicates with the catalog, and stores completed orders in its own CSV file. |

All three services are developed using **Python and Flask**, with each service running in its own Docker container.

## Architecture

The application follows a simple distributed architecture:

- The client communicates only with the Frontend service.
- The Frontend communicates with the Catalog and Order services through HTTP/REST.
- The Order service checks book availability through the Catalog service before completing a purchase.
- Once a purchase is successful, the Catalog decreases the available stock by one, and the Order service records the transaction.

This separation allows each service to operate independently.

## Project Structure

The project is organized into three services:

- `frontend/` – Handles client requests.
- `catalog/` – Manages book information and inventory.
- `order/` – Handles purchases and order records.
- `client/` – Contains the Python client used to interact with the system.
- `docs/` – Contains the design document and execution output.

Additional documentation:
- `docs/design.md` – System design and architecture.
- `docs/output.txt` – Output from a complete application run.

## Requirements

Before running the application, make sure you have:

- Docker Desktop installed and running.
- Python installed on your machine.
- Git (optional, for cloning the repository).

## How to Run

### 1. Start the Services

Open a terminal in the project directory and execute:

```bash
docker compose up --build -d
```

This command builds the Docker images and starts all three services in the background.

### 2. Verify the Containers

Check that all services are running:

```bash
docker compose ps
```

You can also check their status through the Containers tab in Docker Desktop.

### 3. Install Client Dependencies

```bash
pip install -r client/requirements.txt
```

### 4. Run the Demo

```bash
python client/client.py demo
```

The demo demonstrates the main system functionalities:

- Searching for books by topic.
- Retrieving book information.
- Purchasing books.
- Handling out-of-stock situations.
- Restocking books.
- Updating book prices.
- Testing concurrent purchases with 15 buyers attempting to purchase 5 available copies simultaneously. Only 5 purchases should succeed.

### 5. View Service Logs

To monitor the output of all services:

```bash
docker compose logs -f
```

## Using the Client

The client provides several commands to interact with the bookstore.

### Customer Operations

**Search for books by topic:**

```bash
python client/client.py search "distributed systems"
python client/client.py search "undergraduate school"
```

**Get information about a book:**

```bash
python client/client.py info 2
```

**Purchase a book:**

```bash
python client/client.py purchase 2
```

**View all orders:**

```bash
python client/client.py orders
```

### Administrative Operations

The following commands are available for managing the catalog during testing.

**Restock a book by adding copies:**

```bash
python client/client.py restock 2 10
```

**Set the stock quantity to an exact value:**

```bash
python client/client.py set-stock 2 0
```

**Update a book's price:**

```bash
python client/client.py price 2 45
```

**Run a concurrent purchase test:**

```bash
python client/client.py stress 3 20
```

## API Endpoints

The system exposes the following REST endpoints:

### Frontend Service (Port 5000)

| Method | Endpoint | Description |
|---|---|---|
| GET | `/search/<topic>` | Searches for books by topic. |
| GET | `/info/<id>` | Retrieves information about a specific book. |
| POST | `/purchase/<id>` | Purchases one copy of a book. |

### Catalog Service (Port 5001)

| Method | Endpoint | Description |
|---|---|---|
| GET | `/query/subject/<topic>` | Retrieves books matching a topic. |
| GET | `/query/item/<id>` | Retrieves a specific book's information. |
| PUT | `/update/<id>` | Updates the book's price or stock quantity. |

The PUT endpoint accepts a JSON body containing one or more of the following fields:

- `price` – Updates the book's price.
- `quantity` – Sets the stock quantity to an exact value.
- `quantity_delta` – Increases or decreases the stock quantity.

### Order Service (Port 5002)

| Method | Endpoint | Description |
|---|---|---|
| POST | `/purchase/<id>` | Processes a purchase request. |
| GET | `/orders` | Returns all recorded orders. |

## Accessing the Application Through a Browser

You can directly access the GET endpoints using a browser:

**Search for books:**

http://localhost:5000/search/distributed%20systems

**Get book information:**

http://localhost:5000/info/2

The root URL (`http://localhost:5000/`) returns `Not Found` because the application does not implement a homepage; it exposes API endpoints only.

For purchases, use the Python client or send a POST request:

```bash
curl -X POST http://localhost:5000/purchase/2
```

## Running Without Docker

The services can also run as independent Python applications without Docker.

Open three separate terminals from the project directory.

**Terminal 1 – Catalog:**

```bash
pip install -r catalog/requirements.txt
python catalog/app.py
```

**Terminal 2 – Order:**

```bash
pip install -r order/requirements.txt
python order/app.py
```

**Terminal 3 – Frontend:**

```bash
pip install -r frontend/requirements.txt
python frontend/app.py
```

The services communicate using the `CATALOG_URL` and `ORDER_URL` environment variables.

By default, they connect to services running on the same machine. However, you can configure these variables to point to services running on different machines.

For example:

```bash
CATALOG_URL=http://10.0.0.5:5001 python frontend/app.py
```

This allows the services to run on separate machines while communicating over the network.

## Book Catalog

The bookstore contains exactly four books:

| ID | Title | Topic |
|---:|---|---|
| 1 | How to Get a Good Grade in DOS in 40 Minutes a Day | distributed systems |
| 2 | RPCs for Noobs | distributed systems |
| 3 | Xen and the Art of Surviving Undergraduate School | undergraduate school |
| 4 | Cooking for the Impatient Undergrad | undergraduate school |

Each book starts with **10 copies**.

While running through Docker, the Catalog service automatically adds **5 copies of every book each minute** to simulate incoming stock.

## Stopping the Application

To stop all running containers while preserving the stored data:

```bash
docker compose down
```

To stop the containers and remove the associated volumes, resetting the books and orders:

```bash
docker compose down -v
```

## Technologies Used

- **Python** – Main programming language.
- **Flask** – REST API development.
- **HTTP/REST** – Communication between distributed services.
- **Docker** – Containerization of each service.
- **Docker Compose** – Managing and running all containers.
- **CSV** – Persistent storage for books and orders.

## Course Project

**Course:** Distributed and Operating Systems  
**Lab:** Lab 1  
**Project:** Bazar.com – Distributed Online Bookstore