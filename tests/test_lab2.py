import importlib.util
import os
import tempfile
import threading
import time
import unittest
from pathlib import Path

from flask import Flask, jsonify, request
from werkzeug.serving import make_server


ROOT = Path(__file__).resolve().parents[1]


class TestServer:
    def __init__(self, app):
        self.server = make_server("127.0.0.1", 0, app)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    @property
    def url(self):
        return f"http://127.0.0.1:{self.server.server_port}"

    def close(self):
        self.server.shutdown()
        self.thread.join(timeout=5)


def load_module(name, path, environment):
    original = {key: os.environ.get(key) for key in environment}
    try:
        os.environ.update(environment)
        spec = importlib.util.spec_from_file_location(name, path)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        return module
    finally:
        for key, value in original.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value


class CatalogReplicationTests(unittest.TestCase):
    def test_primary_write_reaches_peer_and_secondary_forwards(self):
        with tempfile.TemporaryDirectory() as peer_dir, tempfile.TemporaryDirectory() as primary_dir, tempfile.TemporaryDirectory() as secondary_dir:
            peer = load_module(
                "catalog_peer_test",
                ROOT / "catalog" / "app.py",
                {
                    "DATA_DIR": peer_dir,
                    "PEER_URL": "",
                    "WRITE_PRIMARY_URL": "",
                    "CACHE_INVALIDATE_URL": "",
                },
            )
            peer_server = TestServer(peer.app)
            primary = load_module(
                "catalog_primary_test",
                ROOT / "catalog" / "app.py",
                {
                    "DATA_DIR": primary_dir,
                    "PEER_URL": peer_server.url,
                    "WRITE_PRIMARY_URL": "",
                    "CACHE_INVALIDATE_URL": "",
                },
            )
            primary_server = TestServer(primary.app)
            secondary = load_module(
                "catalog_secondary_test",
                ROOT / "catalog" / "app.py",
                {
                    "DATA_DIR": secondary_dir,
                    "PEER_URL": "",
                    "WRITE_PRIMARY_URL": primary_server.url,
                    "CACHE_INVALIDATE_URL": "",
                },
            )
            try:
                response = secondary.app.test_client().put(
                    "/update/2",
                    json={"quantity_delta": -1},
                )
                self.assertEqual(response.status_code, 200)
                self.assertEqual(response.get_json()["quantity"], 9)
                peer_book = peer.app.test_client().get("/query/item/2").get_json()
                self.assertEqual(peer_book["quantity"], 9)
                self.assertEqual(len(primary.load_books()), 7)
            finally:
                primary_server.close()
                peer_server.close()


class OrderReplicationTests(unittest.TestCase):
    def test_purchase_reaches_peer_and_duplicate_replication_is_safe(self):
        catalog = Flask("catalog_for_order_test")
        book = {
            "id": 2,
            "title": "RPCs for Noobs",
            "topic": "distributed systems",
            "quantity": 10,
            "price": 40.0,
        }

        @catalog.get("/query/item/<int:book_id>")
        def query_item(book_id):
            return jsonify(book)

        @catalog.put("/update/<int:book_id>")
        def update_item(book_id):
            book["quantity"] -= 1
            return jsonify(book)

        catalog_server = TestServer(catalog)
        with tempfile.TemporaryDirectory() as peer_dir, tempfile.TemporaryDirectory() as primary_dir, tempfile.TemporaryDirectory() as secondary_dir:
            peer = load_module(
                "order_peer_test",
                ROOT / "order" / "app.py",
                {
                    "DATA_DIR": peer_dir,
                    "CATALOG_URL": catalog_server.url,
                    "PEER_URL": "",
                    "WRITE_PRIMARY_URL": "",
                },
            )
            peer_server = TestServer(peer.app)
            primary = load_module(
                "order_primary_test",
                ROOT / "order" / "app.py",
                {
                    "DATA_DIR": primary_dir,
                    "CATALOG_URL": catalog_server.url,
                    "PEER_URL": peer_server.url,
                    "WRITE_PRIMARY_URL": "",
                },
            )
            primary_server = TestServer(primary.app)
            secondary = load_module(
                "order_secondary_test",
                ROOT / "order" / "app.py",
                {
                    "DATA_DIR": secondary_dir,
                    "CATALOG_URL": catalog_server.url,
                    "PEER_URL": "",
                    "WRITE_PRIMARY_URL": primary_server.url,
                },
            )
            try:
                response = secondary.app.test_client().post("/purchase/2")
                self.assertEqual(response.status_code, 200)
                order = response.get_json()["order"]
                self.assertEqual(order["order_id"], 1)
                self.assertEqual(peer.app.test_client().get("/orders").get_json(), [order])

                repeat = peer.app.test_client().post("/internal/replicate", json=order)
                self.assertEqual(repeat.status_code, 200)
                self.assertEqual(peer.app.test_client().get("/orders").get_json(), [order])
            finally:
                primary_server.close()
                peer_server.close()
                catalog_server.close()


class FrontendRoutingTests(unittest.TestCase):
    def test_catalog_and_order_requests_rotate_replicas(self):
        def make_replica(name, replica_id):
            app = Flask(name)

            @app.get("/query/subject/<path:topic>")
            def search(topic):
                return jsonify({"replica": replica_id})

            @app.post("/purchase/<int:book_id>")
            def purchase(book_id):
                return jsonify({"success": True, "replica": replica_id})

            return app

        catalog_servers = [
            TestServer(make_replica("catalog_one", 1)),
            TestServer(make_replica("catalog_two", 2)),
        ]
        order_servers = [
            TestServer(make_replica("order_one", 1)),
            TestServer(make_replica("order_two", 2)),
        ]
        try:
            frontend = load_module(
                "frontend_routing_test",
                ROOT / "frontend" / "app.py",
                {
                    "CATALOG_URLS": ",".join(server.url for server in catalog_servers),
                    "ORDER_URLS": ",".join(server.url for server in order_servers),
                    "CACHE_MAX_ITEMS": "0",
                    "CACHE_TTL_SECONDS": "30",
                },
            )
            client = frontend.app.test_client()
            catalog_sequence = [
                client.get("/search/distributed").get_json()["replica"]
                for _ in range(4)
            ]
            order_sequence = [
                client.post("/purchase/2").get_json()["replica"]
                for _ in range(4)
            ]
            self.assertEqual(catalog_sequence, [1, 2, 1, 2])
            self.assertEqual(order_sequence, [1, 2, 1, 2])
        finally:
            for server in catalog_servers + order_servers:
                server.close()


class FrontendCacheTests(unittest.TestCase):
    def test_cache_hit_invalidation_lru_and_ttl(self):
        catalog = Flask("catalog_for_cache_test")
        calls = {"info": 0, "search": 0}

        @catalog.get("/query/item/<int:book_id>")
        def info(book_id):
            calls["info"] += 1
            return jsonify({"id": book_id, "quantity": calls["info"]})

        @catalog.get("/query/subject/<path:topic>")
        def search(topic):
            calls["search"] += 1
            return jsonify([{"id": calls["search"], "title": topic}])

        catalog_server = TestServer(catalog)
        try:
            frontend = load_module(
                "frontend_cache_test",
                ROOT / "frontend" / "app.py",
                {
                    "CATALOG_URLS": catalog_server.url,
                    "ORDER_URLS": catalog_server.url,
                    "CACHE_MAX_ITEMS": "2",
                    "CACHE_TTL_SECONDS": "60",
                },
            )
            client = frontend.app.test_client()
            self.assertEqual(client.get("/info/2").get_json()["quantity"], 1)
            self.assertEqual(client.get("/info/2").get_json()["quantity"], 1)
            self.assertEqual(calls["info"], 1)

            self.assertEqual(client.post("/internal/invalidate/2").status_code, 200)
            self.assertEqual(client.get("/info/2").get_json()["quantity"], 2)
            self.assertEqual(calls["info"], 2)

            client.get("/search/distributed")
            client.get("/search/DISTRIBUTED")
            self.assertEqual(calls["search"], 1)
            stats = client.get("/internal/cache/stats").get_json()
            self.assertEqual(stats["hits"], 2)
            self.assertEqual(stats["misses"], 3)
            self.assertEqual(stats["invalidations"], 1)

            lru = frontend.LruCache(2, 1)
            lru.put(("item", 1), 1)
            lru.put(("item", 2), 2)
            self.assertEqual(lru.get(("item", 1)), 1)
            lru.put(("item", 3), 3)
            self.assertIsNone(lru.get(("item", 2)))
            self.assertEqual(lru.stats()["evictions"], 1)

            ttl = frontend.LruCache(2, 0.01)
            ttl.put(("item", 1), 1)
            time.sleep(0.02)
            self.assertIsNone(ttl.get(("item", 1)))
        finally:
            catalog_server.close()


if __name__ == "__main__":
    unittest.main()
