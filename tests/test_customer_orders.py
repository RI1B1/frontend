import unittest
from unittest.mock import patch

import httpx

from app.main import app


def api_response(payload=None, status_code=200):
    kwargs = {"json": payload} if payload is not None else {}
    return httpx.Response(
        status_code,
        request=httpx.Request("GET", "https://backend.example.test"),
        **kwargs,
    )


def order_data(order_id=101, status="OPEN", driver=None):
    return {
        "id": order_id,
        "service_type": {"code": "ANTAR_JEMPUT", "name": "Antar Jemput"},
        "status": status,
        "customer": {"id": 1, "name": "Customer"},
        "driver": driver,
        "pickup_location": {"id": 1, "name": "Fakultas Teknik"},
        "destination_location": {"id": 2, "name": "Perpustakaan"},
        "optional_cost_expectation": "10000",
        "description": "Perjalanan",
        "created_at": "2026-11-30T12:00:00",
    }


class CustomerOrderPageTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        access_patcher = patch(
            "app.router.customer.cek_akses",
            return_value=({"name": "Test Customer", "role": "CUSTOMER"}, None),
        )
        token_patcher = patch(
            "app.router.customer._get_token", return_value="test-token"
        )
        access_patcher.start()
        token_patcher.start()
        self.addCleanup(access_patcher.stop)
        self.addCleanup(token_patcher.stop)
        self.client = httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://testserver",
        )

    async def asyncTearDown(self):
        await self.client.aclose()

    async def test_history_lists_orders_with_status_and_locations(self):
        with patch(
            "app.router.customer.api_get_my_orders",
            return_value=api_response(
                {"success": True, "data": [order_data()]}
            ),
        ):
            response = await self.client.get("/customer/orders")

        self.assertEqual(response.status_code, 200)
        self.assertIn("Riwayat Pesanan", response.text)
        self.assertIn("Menunggu Driver", response.text)
        self.assertIn("Fakultas Teknik", response.text)
        self.assertIn("/customer/orders/101", response.text)

    async def test_history_resolves_location_ids_and_reuses_location_lookups(self):
        orders = [
            {
                "id": 9,
                "customer_id": 4,
                "driver_id": None,
                "service_type": "ANTAR_JEMPUT",
                "pickup_location_id": 5,
                "destination_location_id": 7,
                "description": "Antar-jemput 1 penumpang.",
                "expected_cost": None,
                "status": "OPEN",
            },
            {
                "id": 8,
                "customer_id": 4,
                "driver_id": 3,
                "service_type": "JASA_TITIP",
                "pickup_location_id": 1,
                "destination_location_id": 2,
                "description": "Titip barang",
                "expected_cost": 9000,
                "status": "ACCEPTED",
            },
            {
                "id": 7,
                "customer_id": 4,
                "driver_id": 3,
                "service_type": "JASA_TITIP",
                "pickup_location_id": 1,
                "destination_location_id": 3,
                "description": "Titip barang lain",
                "expected_cost": 344,
                "status": "ACCEPTED",
            },
        ]
        locations = {
            1: "Fakultas Teknik",
            2: "Perpustakaan",
            3: "Kantin",
            5: "Gerbang Utama",
            7: "Graha Sabha",
        }

        with (
            patch(
                "app.router.customer.api_get_my_orders",
                return_value=api_response({"orders": orders}),
            ),
            patch(
                "app.router.customer.api_get_location",
                side_effect=lambda _token, location_id: api_response(
                    {"data": {"id": location_id, "name": locations[location_id]}}
                ),
            ) as get_location,
        ):
            response = await self.client.get("/customer/orders")

        self.assertEqual(response.status_code, 200)
        for expected_name in locations.values():
            with self.subTest(expected_name=expected_name):
                self.assertIn(expected_name, response.text)
        self.assertEqual(get_location.call_count, len(locations))

    async def test_detail_without_driver(self):
        with (
            patch(
                "app.router.customer.api_get_order",
                return_value=api_response({"success": True, "data": order_data()}),
            ),
            patch(
                "app.router.customer.api_get_order_status_history",
                return_value=api_response({"success": True, "data": []}),
            ),
        ):
            response = await self.client.get("/customer/orders/101")

        self.assertEqual(response.status_code, 200)
        self.assertIn("Detail Pesanan #101", response.text)
        self.assertIn("Belum ada Driver", response.text)
        self.assertIn("Rp 10.000", response.text)

    async def test_detail_with_driver_and_status_history(self):
        with (
            patch(
                "app.router.customer.api_get_order",
                return_value=api_response(
                    {
                        "success": True,
                        "data": order_data(
                            103,
                            "ON_THE_WAY",
                            {"id": 5, "name": "Driver Contoh"},
                        ),
                    }
                ),
            ),
            patch(
                "app.router.customer.api_get_order_status_history",
                return_value=api_response(
                    {"success": True, "data": [{"status": "ACCEPTED"}]}
                ),
            ),
        ):
            response = await self.client.get("/customer/orders/103")

        self.assertEqual(response.status_code, 200)
        self.assertIn("Dalam perjalanan", response.text)
        self.assertIn("ID Driver: 5", response.text)
        self.assertIn("Diterima Driver", response.text)  # dari riwayat status

    async def test_detail_renders_compact_jastip_order_response(self):
        order = {
            "id": 8,
            "service_type": "JASA_TITIP",
            "status": "ACCEPTED",
            "driver_id": 5,
            "pickup_location_id": 1,
            "destination_location_id": 2,
            "description": "guwe`",
            "expected_cost": "25000",
        }
        with (
            patch(
                "app.router.customer.api_get_order",
                return_value=api_response(order),
            ),
            patch(
                "app.router.customer.api_get_location",
                side_effect=lambda _token, location_id: api_response(
                    {
                        "id": location_id,
                        "name": (
                            "Fakultas Teknik"
                            if location_id == 1
                            else "Perpustakaan"
                        ),
                        "category": "Kampus",
                    }
                ),
            ),
            patch(
                "app.router.customer.api_get_order_status_history",
                return_value=api_response(
                    {
                        "status_history": [
                            {
                                "status": "OPEN",
                                "created_at": "2026-11-30T12:00:00",
                            },
                            {
                                "status": "ACCEPTED",
                                "created_at": "2026-11-30T12:05:00",
                            },
                        ]
                    }
                ),
            ),
        ):
            response = await self.client.get("/customer/orders/8")

        self.assertEqual(response.status_code, 200)
        for expected_text in (
            "Jasa Titip",
            "Diterima Driver",
            "Fakultas Teknik",
            "Perpustakaan",
            "ID Driver: 5",
            "Rp 25.000",
            "guwe`",
            "2026-11-30T12:00:00",
            "2026-11-30T12:05:00",
        ):
            with self.subTest(expected_text=expected_text):
                self.assertIn(expected_text, response.text)

    async def test_unknown_order_returns_404(self):
        with patch(
            "app.router.customer.api_get_order",
            return_value=api_response(status_code=404),
        ):
            response = await self.client.get("/customer/orders/999")

        self.assertEqual(response.status_code, 404)


if __name__ == "__main__":
    unittest.main()