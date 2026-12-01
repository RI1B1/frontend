import unittest
from unittest.mock import MagicMock, patch

import httpx

from app.main import app
from app.services.location_api import LocationAPIError


def api_response(payload, status_code=200):
    return httpx.Response(
        status_code,
        json=payload,
        request=httpx.Request("GET", "https://backend.example.test"),
    )


def customer_order(status="OPEN"):
    return {
        "id": 101,
        "service_type": {"code": "ANTAR_JEMPUT", "name": "Antar Jemput"},
        "status": status,
        "customer": {"id": 1, "name": "Customer"},
        "driver": None,
        "pickup_location": {"id": 1, "name": "Fakultas Teknik"},
        "destination_location": {"id": 2, "name": "Perpustakaan"},
        "optional_cost_expectation": "10000",
        "description": "Perjalanan",
        "created_at": "2026-11-30T12:00:00",
    }


class CustomerOrderFlowTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.client = httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://testserver",
        )
        self.access_patcher = patch(
            "app.router.customer.cek_akses",
            return_value=({"name": "Customer", "role": "CUSTOMER"}, None),
        )
        self.token_patcher = patch(
            "app.router.customer._get_token", return_value="customer-token"
        )
        self.access_patcher.start()
        self.token_patcher.start()
        self.addCleanup(self.access_patcher.stop)
        self.addCleanup(self.token_patcher.stop)

    async def asyncTearDown(self):
        await self.client.aclose()

    async def test_history_renders_api_orders_and_detail_link(self):
        with patch(
            "app.router.customer.api_get_my_orders",
            return_value=api_response({"success": True, "data": [customer_order()]}),
        ):
            response = await self.client.get("/customer/orders")

        self.assertEqual(response.status_code, 200)
        self.assertIn("Riwayat Pesanan", response.text)
        self.assertIn("Menunggu Driver", response.text)
        self.assertIn("Fakultas Teknik", response.text)
        self.assertIn("/customer/orders/101", response.text)

    async def test_detail_renders_status_history_and_open_cancel_action(self):
        with (
            patch(
                "app.router.customer.api_get_order",
                return_value=api_response({"success": True, "data": customer_order()}),
            ),
            patch(
                "app.router.customer.api_get_order_status_history",
                return_value=api_response(
                    {"success": True, "data": [{"status": "OPEN"}]}
                ),
            ),
        ):
            response = await self.client.get("/customer/orders/101")

        self.assertEqual(response.status_code, 200)
        self.assertIn("Detail Pesanan #101", response.text)
        self.assertIn("Fakultas Teknik", response.text)
        self.assertIn("Batalkan Pesanan", response.text)

    async def test_cancel_is_sent_only_for_open_orders(self):
        with (
            patch(
                "app.router.customer.api_get_order",
                return_value=api_response({"data": customer_order()}),
            ),
            patch(
                "app.router.customer.api_cancel_order",
                return_value=api_response({"success": True}),
            ) as cancel,
        ):
            response = await self.client.post("/customer/orders/101/cancel")

        self.assertEqual(response.status_code, 303)
        self.assertEqual(
            response.headers["location"], "/customer/orders/101?cancelled=1"
        )
        cancel.assert_called_once_with("customer-token", 101)

        with (
            patch(
                "app.router.customer.api_get_order",
                return_value=api_response({"data": customer_order("ACCEPTED")}),
            ),
            patch("app.router.customer.api_cancel_order") as cancel,
        ):
            response = await self.client.post("/customer/orders/101/cancel")

        self.assertEqual(response.status_code, 303)
        self.assertEqual(
            response.headers["location"], "/customer/orders/101?cancel_error=1"
        )
        cancel.assert_not_called()

    async def test_successful_order_creation_opens_confirmation_page(self):
        backend_client = MagicMock()
        backend_client.__enter__.return_value = backend_client
        backend_client.post.return_value = api_response(
            {"success": True, "data": customer_order()}, status_code=201
        )
        with (
            patch(
                "app.router.customer._fetch_locations",
                return_value=[
                    {"id": 1, "name": "Fakultas Teknik"},
                    {"id": 2, "name": "Perpustakaan"},
                ],
            ),
            patch(
                "app.router.customer.create_api_client",
                return_value=backend_client,
            ),
        ):
            response = await self.client.post(
                "/customer/antar-jemput",
                data={"pickup_location_id": 1, "destination_location_id": 2},
            )

        self.assertEqual(response.status_code, 303)
        self.assertEqual(
            response.headers["location"], "/customer/orders/101/confirmation"
        )

        with patch(
            "app.router.customer.api_get_order",
            return_value=api_response({"success": True, "data": customer_order()}),
        ):
            confirmation = await self.client.get(response.headers["location"])

        self.assertEqual(confirmation.status_code, 200)
        self.assertIn("Pesanan Berhasil Dibuat", confirmation.text)
        self.assertIn('role="status"', confirmation.text)
        self.assertIn("Fakultas Teknik", confirmation.text)

    async def test_customer_order_forms_request_confirmation(self):
        locations = [
            {"id": 1, "name": "Fakultas Teknik"},
            {"id": 2, "name": "Perpustakaan"},
        ]
        with patch("app.router.customer._fetch_locations", return_value=locations):
            antar_jemput = await self.client.get("/customer/antar-jemput")
            jastip = await self.client.get("/customer/jastip/")

        self.assertEqual(antar_jemput.status_code, 200)
        self.assertIn(
            'window.confirm("Konfirmasi pesanan antar-jemput?")', antar_jemput.text
        )
        self.assertEqual(jastip.status_code, 200)
        self.assertIn(
            "window.confirm('Konfirmasi pesanan jasa titip?')", jastip.text
        )

    async def test_antar_jemput_shows_friendly_location_service_error(self):
        with patch(
            "app.router.customer.get_active_locations",
            side_effect=LocationAPIError("unavailable"),
        ):
            response = await self.client.get("/customer/antar-jemput")

        self.assertEqual(response.status_code, 503)
        self.assertIn("layanan sedang tidak dapat dihubungi", response.text)

    async def test_successful_jastip_creation_opens_confirmation_page(self):
        jastip_order = {
            **customer_order(),
            "service_type": {"code": "JASA_TITIP", "name": "Jasa Titip"},
        }
        backend_client = MagicMock()
        backend_client.__enter__.return_value = backend_client
        backend_client.post.return_value = api_response(
            {"success": True, "data": jastip_order}, status_code=201
        )
        with (
            patch(
                "app.router.customer._fetch_locations",
                return_value=[
                    {"id": 1, "name": "Fakultas Teknik"},
                    {"id": 2, "name": "Perpustakaan"},
                ],
            ),
            patch(
                "app.router.customer.create_api_client",
                return_value=backend_client,
            ),
        ):
            response = await self.client.post(
                "/customer/jastip/",
                data={
                    "pickup_location_id": 1,
                    "destination_location_id": 2,
                    "description": "Titip beli buku",
                },
            )

        self.assertEqual(response.status_code, 303)
        self.assertEqual(
            response.headers["location"], "/customer/orders/101/confirmation"
        )
        with patch(
            "app.router.customer.api_get_order",
            return_value=api_response({"success": True, "data": jastip_order}),
        ):
            confirmation = await self.client.get(response.headers["location"])

        self.assertEqual(confirmation.status_code, 200)
        self.assertIn(
            "Pesanan berhasil dikonfirmasi dan sudah tercatat.", confirmation.text
        )
        self.assertIn("Jasa Titip", confirmation.text)


if __name__ == "__main__":
    unittest.main()
