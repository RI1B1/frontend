"""Akses data order untuk halaman Customer (riwayat dan detail pesanan).

Mengikuti Master API Reference v1.3 (bagian 5, 6, 7).

Mode dummy: jika APP_BACKEND_API_BASE_URL belum diisi di .env, fungsi di sini
mengembalikan data dummy yang bentuknya sama dengan response API Contract,
sehingga halaman bisa dikerjakan sebelum Backend siap. Setelah URL Backend
diisi, fungsi yang sama otomatis memanggil API sungguhan.
"""
from __future__ import annotations

from datetime import datetime
from typing import Any

import httpx

from app.config import get_settings
from app.services.api_client import create_api_client

# Asumsi: APP_BACKEND_API_BASE_URL berisi host saja (tanpa /api/v1).
# Jika ternyata sudah memuat /api/v1, ubah menjadi "".
API_PREFIX = "/api/v1"

SERVICE_LABEL = {"ANTAR_JEMPUT": "Antar-Jemput", "JASA_TITIP": "Jasa Titip"}

STATUS_LABEL = {
    "OPEN": "Menunggu Driver",
    "ACCEPTED": "Diterima Driver",
    "ON_THE_WAY": "Dalam perjalanan",
    "COMPLETED": "Selesai",
    "CANCELLED": "Dibatalkan",
}


class OrderServiceError(Exception):
    def __init__(self, status_code: int, message: str):
        super().__init__(message)
        self.status_code = status_code
        self.message = message


# --- Data dummy (bentuk mengikuti API Contract v1.3) -------------------------

DUMMY_LOCATIONS = [
    {"id": 1, "name": "Fakultas Teknik", "description": "", "is_active": True},
    {"id": 2, "name": "Perpustakaan Pusat", "description": "", "is_active": True},
    {"id": 3, "name": "Gelanggang Mahasiswa", "description": "", "is_active": True},
]

DUMMY_ORDERS = [
    {"id": 101, "customer_id": 1, "driver_id": None, "service_type": "ANTAR_JEMPUT",
     "pickup_location_id": 1, "destination_location_id": 2,
     "description": "Antar ke tujuan", "expected_cost": 10000, "status": "OPEN"},
    {"id": 102, "customer_id": 1, "driver_id": 5, "service_type": "JASA_TITIP",
     "pickup_location_id": 2, "destination_location_id": 3,
     "description": "Titip beli makanan", "expected_cost": 15000, "status": "COMPLETED"},
    {"id": 103, "customer_id": 1, "driver_id": 5, "service_type": "ANTAR_JEMPUT",
     "pickup_location_id": 3, "destination_location_id": 1,
     "description": "Jemput di depan gerbang", "expected_cost": None, "status": "ON_THE_WAY"},
    {"id": 104, "customer_id": 1, "driver_id": None, "service_type": "JASA_TITIP",
     "pickup_location_id": 1, "destination_location_id": 2,
     "description": "Titip fotokopi", "expected_cost": 5000, "status": "CANCELLED"},
]

DUMMY_HISTORY = {
    101: [("OPEN", 1, "2026-11-25T20:00:00")],
    102: [("OPEN", 1, "2026-11-24T09:00:00"), ("ACCEPTED", 5, "2026-11-24T09:05:00"),
          ("ON_THE_WAY", 5, "2026-11-24T09:10:00"), ("COMPLETED", 5, "2026-11-24T09:40:00")],
    103: [("OPEN", 1, "2026-11-25T18:00:00"), ("ACCEPTED", 5, "2026-11-25T18:03:00"),
          ("ON_THE_WAY", 5, "2026-11-25T18:10:00")],
    104: [("OPEN", 1, "2026-11-23T14:00:00"), ("CANCELLED", 1, "2026-11-23T14:02:00")],
}


# --- Pemanggilan API ---------------------------------------------------------

def _use_dummy() -> bool:
    return get_settings().backend_api_base_url is None


def _error_message(response: httpx.Response) -> str:
    try:
        detail = response.json().get("detail")
    except ValueError:
        detail = None
    if isinstance(detail, dict):  # format {"code": ..., "message": ...}
        detail = detail.get("message")
    return detail if isinstance(detail, str) else "Terjadi kesalahan pada Backend."


async def _get(path: str, token: str | None) -> Any:
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    try:
        async with create_api_client() as client:
            response = await client.get(f"{API_PREFIX}{path}", headers=headers)
    except httpx.HTTPError as exc:
        raise OrderServiceError(502, "Backend tidak dapat dihubungi.") from exc
    if response.status_code >= 400:
        raise OrderServiceError(response.status_code, _error_message(response))
    return response.json()


async def get_my_orders(token: str | None = None) -> list[dict]:
    """GET /orders/my"""
    if _use_dummy():
        return [dict(order) for order in DUMMY_ORDERS]
    return (await _get("/orders/my", token))["orders"]


async def get_order(order_id: int, token: str | None = None) -> dict:
    """GET /orders/{order_id}. Backend yang memvalidasi kepemilikan (403/404)."""
    if _use_dummy():
        for order in DUMMY_ORDERS:
            if order["id"] == order_id:
                return dict(order)
        raise OrderServiceError(404, "Order tidak ditemukan.")
    return await _get(f"/orders/{order_id}", token)


async def get_status_history(order_id: int, token: str | None = None) -> list[dict]:
    """GET /orders/{order_id}/status-history

    Catatan: heading 7.8 di API Reference menulis "statushistory" sedangkan
    tabel ringkasan 12.4 menulis "status-history". Konfirmasi ke Backend.
    """
    if _use_dummy():
        return [
            {"id": index, "order_id": order_id, "status": status,
             "changed_by": changed_by, "created_at": created_at}
            for index, (status, changed_by, created_at)
            in enumerate(DUMMY_HISTORY.get(order_id, []), start=1)
        ]
    return (await _get(f"/orders/{order_id}/status-history", token))["status_history"]


async def get_location_names(token: str | None = None) -> dict[int, str]:
    """GET /locations -> {id: nama}. Gagal = kosong, tampilan memakai 'Lokasi #id'."""
    try:
        if _use_dummy():
            locations = DUMMY_LOCATIONS
        else:
            locations = (await _get("/locations", token))["locations"]
    except OrderServiceError:
        return {}
    return {location["id"]: location["name"] for location in locations}


# --- Pengolahan data untuk tampilan -----------------------------------------

def format_cost(value: float | int | None) -> str:
    if value is None:
        return "Belum diisi"
    return "Rp " + f"{value:,.0f}".replace(",", ".")


def format_timestamp(value: str | None) -> str:
    if not value:
        return "-"
    try:
        return datetime.fromisoformat(value).strftime("%d-%m-%Y %H:%M")
    except ValueError:
        return value


def _location_label(location_id: int | None, names: dict[int, str]) -> str:
    if location_id is None:
        return "-"
    # Lokasi nonaktif tidak ada di GET /locations, tapi order lama tetap
    # menyimpan referensinya.
    return names.get(location_id, f"Lokasi #{location_id}")


def build_order_view(order: dict, location_names: dict[int, str]) -> dict:
    status = order.get("status") or ""
    service = order.get("service_type") or ""
    return {
        "id": order.get("id"),
        "service_label": SERVICE_LABEL.get(service, service or "-"),
        "pickup_name": _location_label(order.get("pickup_location_id"), location_names),
        "destination_name": _location_label(order.get("destination_location_id"), location_names),
        "description": order.get("description") or "-",
        "cost_text": format_cost(order.get("expected_cost")),
        "status_key": status.lower().replace("_", "-"),
        "status_label": STATUS_LABEL.get(status, status or "-"),
        "has_driver": order.get("driver_id") is not None,
        "driver_id": order.get("driver_id"),
    }


def build_history_view(items: list[dict]) -> list[dict]:
    return [
        {
            "status_label": STATUS_LABEL.get(item.get("status"), item.get("status") or "-"),
            "time_text": format_timestamp(item.get("created_at")),
        }
        for item in items
    ]