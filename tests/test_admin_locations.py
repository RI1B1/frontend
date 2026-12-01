import unittest
from unittest.mock import AsyncMock, patch

import httpx

from app.main import app


class AdminLocationCreateTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.client = httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://testserver",
        )

    async def asyncTearDown(self):
        await self.client.aclose()

    async def test_create_posts_location_to_admin_api(self):
        with patch(
            "app.router.admin._admin_api_request",
            new_callable=AsyncMock,
        ) as api_request:
            response = await self.client.post(
                "/admin/locations/create",
                data={"name": "Gedung Baru", "description": "Area kampus"},
                cookies={"access_token": "admin-token"},
            )

        self.assertEqual(response.status_code, 303)
        self.assertEqual(response.headers["location"], "/admin/locations")
        api_request.assert_awaited_once_with(
            "POST",
            "admin/locations",
            {"Authorization": "Bearer admin-token"},
            payload={"name": "Gedung Baru", "description": "Area kampus"},
        )


if __name__ == "__main__":
    unittest.main()
