from datetime import datetime, timedelta, timezone
from typing import Any

import httpx
from fastapi import APIRouter, Form, Request
from fastapi.responses import RedirectResponse

from app.config import get_settings
from app.services.api_client import create_api_client
from app.templating import templates

router = APIRouter(prefix="/driver", tags=["driver"])

ORDER_STATUS_LABELS = {
    "OPEN": "Menunggu driver",
    "ACCEPTED": "Pesanan diterima",
    "ON_THE_WAY": "Dalam perjalanan",
    "COMPLETED": "Selesai",
    "CANCELLED": "Dibatalkan",
}
ORDER_STATUS_FLOW = [
    ("ACCEPTED", ORDER_STATUS_LABELS["ACCEPTED"]),
    ("ON_THE_WAY", ORDER_STATUS_LABELS["ON_THE_WAY"]),
    ("COMPLETED", ORDER_STATUS_LABELS["COMPLETED"]),
]
ACTIVE_ORDER_STATUSES = {"ACCEPTED", "ON_THE_WAY"}
NEXT_ORDER_STATUS = {
    "ACCEPTED": "ON_THE_WAY",
    "ON_THE_WAY": "COMPLETED",
}
AVAILABILITY_STATUSES = {"ACTIVE", "INACTIVE"}


def _get_token(request: Request) -> str | None:
    if "session" in request.scope:
        token = request.session.get("access_token")
        if token:
            return token
    return request.cookies.get("access_token")


def _error_message(exc: Exception) -> str:
    if isinstance(exc, RuntimeError):
        return "URL backend belum dikonfigurasi. Periksa APP_BACKEND_API_BASE_URL."
    if isinstance(exc, httpx.TimeoutException):
        return "Server terlalu lama merespons. Coba lagi sebentar."
    if isinstance(exc, httpx.HTTPStatusError):
        code = exc.response.status_code
        try:
            detail = exc.response.json().get("detail")
        except (ValueError, AttributeError):
            detail = None
        if code == 401:
            return "Sesi login tidak valid atau sudah berakhir. Silakan login kembali."
        if code == 403:
            return "Kamu tidak memiliki izin untuk mengakses data Driver ini."
        if code == 404:
            return "Data order atau status Driver tidak ditemukan."
        if code in (400, 409):
            return detail if isinstance(detail, str) else "Perubahan status ditolak oleh server."
        if code == 422:
            return "Data perubahan status tidak sesuai dengan kontrak API."
        if code >= 500:
            return "Terjadi masalah pada server. Coba lagi nanti."
        return "Permintaan ke server gagal."
    if isinstance(exc, httpx.RequestError):
        return "Tidak dapat terhubung ke server API. Periksa koneksi lalu coba lagi."
    if isinstance(exc, ValueError):
        return str(exc) or "Format respons API tidak sesuai dengan yang diharapkan."
    return "Terjadi kesalahan saat memproses data Driver."


def _raise_for_api_error(response: httpx.Response) -> None:
    response.raise_for_status()
    if response.status_code == 204 or not response.content:
        return
    try:
        payload = response.json()
    except ValueError as exc:
        raise ValueError("Respons API bukan JSON yang valid.") from exc
    if isinstance(payload, dict) and payload.get("success") is False:
        detail = payload.get("detail") or payload.get("message")
        raise ValueError(
            detail if isinstance(detail, str) else "Backend menolak permintaan."
        )


def _availability_from_response(payload: Any) -> str:
    if not isinstance(payload, dict):
        raise ValueError("Respons ketersediaan bukan objek.")
    data = payload.get("data", payload)
    if not isinstance(data, dict):
        raise ValueError("Data ketersediaan tidak ditemukan.")
    status = data.get("availability_status")
    if status not in AVAILABILITY_STATUSES:
        raise ValueError("Status ketersediaan tidak dikenal.")
    return status


def _orders_from_response(payload: Any) -> list[dict[str, Any]]:
    if isinstance(payload, list):
        orders = payload
    elif isinstance(payload, dict):
        data = payload.get("data")
        if isinstance(data, list):
            orders = data
        elif isinstance(data, dict) and isinstance(data.get("orders"), list):
            orders = data["orders"]
        elif isinstance(payload.get("orders"), list):
            orders = payload["orders"]
        elif data is None and payload.get("success") is True:
            orders = []
        else:
            raise ValueError("Daftar order tidak ditemukan.")
    else:
        raise ValueError("Respons daftar order bukan objek atau daftar.")

    if not all(isinstance(order, dict) for order in orders):
        raise ValueError("Daftar order berisi data yang tidak valid.")
    if any(not isinstance(order.get("id"), int) for order in orders):
        raise ValueError("ID order tidak valid.")
    if any(not isinstance(order.get("status"), str) for order in orders):
        raise ValueError("Status order tidak valid.")
    return orders


def _history_page_from_response(payload: Any) -> tuple[list[dict[str, Any]], int]:
    if not isinstance(payload, dict):
        raise ValueError("Respons riwayat bukan objek.")
    data = payload.get("data")
    if data is None:
        orders: list[dict[str, Any]] = []
    elif isinstance(data, list):
        orders = data
    else:
        raise ValueError("Data riwayat bukan daftar.")
    meta = payload.get("meta")
    total = meta.get("total") if isinstance(meta, dict) else None
    if not isinstance(total, int) or total < 0:
        raise ValueError("Jumlah riwayat dari API tidak valid.")
    if not all(isinstance(order, dict) for order in orders):
        raise ValueError("Daftar riwayat berisi data yang tidak valid.")
    return orders, total


def _format_created_at(value: Any) -> str:
    if not isinstance(value, str):
        return "Waktu tidak tersedia"
    try:
        created_at = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return value
    if created_at.tzinfo is None:
        created_at = created_at.replace(tzinfo=timezone.utc)
    jakarta_timezone = timezone(timedelta(hours=7), name="WIB")
    return created_at.astimezone(jakarta_timezone).strftime(
        "%d-%m-%Y, %H.%M WIB"
    )


def _order_view(order: dict[str, Any], include_steps: bool = False) -> dict[str, Any]:
    order_id = order.get("id")
    status = order.get("status")
    if not isinstance(order_id, int) or not isinstance(status, str):
        raise ValueError("ID atau status order tidak valid.")

    destination = order.get("destination_location")
    destination_name = (
        destination.get("name")
        if isinstance(destination, dict) and isinstance(destination.get("name"), str)
        else "Lokasi tujuan belum tersedia"
    )
    view = {
        "id": order_id,
        "kode": f"ORD-{order_id:03d}",
        "tujuan": destination_name,
        "status_key": status,
        "status": ORDER_STATUS_LABELS.get(status, status.replace("_", " ").title()),
        "waktu": _format_created_at(order.get("updated_at") or order.get("created_at")),
        "steps": [],
        "next_status": NEXT_ORDER_STATUS.get(status),
    }

    if include_steps:
        if status not in ACTIVE_ORDER_STATUSES:
            raise ValueError("Status order tidak termasuk status aktif.")
        current = next(
            index
            for index, (status_key, _) in enumerate(ORDER_STATUS_FLOW)
            if status_key == status
        )
        view["steps"] = [
            {
                "label": label,
                "state": (
                    "done"
                    if index < current
                    else "active" if index == current else "todo"
                ),
            }
            for index, (_, label) in enumerate(ORDER_STATUS_FLOW)
        ]
    return view


async def _fetch_driver_orders(token: str) -> list[dict[str, Any]]:
    async with create_api_client() as client:
        response = await client.get(
            "/api/v1/orders/my",
            headers={"Authorization": f"Bearer {token}"},
        )
        _raise_for_api_error(response)
        return _orders_from_response(response.json())


def _dashboard_response(
    request: Request,
    availability_status: str | None = None,
    error_message: str | None = None,
    success_message: str | None = None,
):
    return templates.TemplateResponse(
        request=request,
        name="driver/dashboard.html",
        context={
            "app_name": get_settings().app_name,
            "availability_status": availability_status,
            "availability_label": {
                "ACTIVE": "Aktif",
                "INACTIVE": "Nonaktif",
            }.get(availability_status),
            "error_message": error_message,
            "success_message": success_message,
        },
    )


def _status_response(
    request: Request,
    orders: list[dict[str, Any]] | None = None,
    error_message: str | None = None,
):
    try:
        active_orders = [
            _order_view(order, include_steps=True)
            for order in (orders or [])
            if order.get("status") in ACTIVE_ORDER_STATUSES
        ]
    except ValueError as exc:
        active_orders = []
        error_message = _error_message(exc)

    return templates.TemplateResponse(
        request=request,
        name="driver/status.html",
        context={
            "app_name": get_settings().app_name,
            "orders": active_orders,
            "error_message": error_message,
        },
    )


@router.get("/", name="driver_dashboard")
async def dashboard_page(request: Request):
    token = _get_token(request)
    if not token:
        return _dashboard_response(
            request,
            error_message="Sesi login tidak ditemukan. Silakan login kembali.",
        )

    try:
        async with create_api_client() as client:
            response = await client.get(
                "/api/v1/driver/availability",
                headers={"Authorization": f"Bearer {token}"},
            )
            _raise_for_api_error(response)
            availability_status = _availability_from_response(response.json())
    except (httpx.HTTPError, RuntimeError, ValueError) as exc:
        return _dashboard_response(request, error_message=_error_message(exc))

    return _dashboard_response(request, availability_status=availability_status)


@router.post("/availability", name="driver_update_availability")
async def update_availability(
    request: Request,
    availability_status: str = Form(...),
):
    if availability_status not in AVAILABILITY_STATUSES:
        return _dashboard_response(
            request,
            error_message="Status ketersediaan yang diminta tidak valid.",
        )

    token = _get_token(request)
    if not token:
        return _dashboard_response(
            request,
            error_message="Sesi login tidak ditemukan. Silakan login kembali.",
        )

    try:
        async with create_api_client() as client:
            response = await client.patch(
                "/api/v1/driver/availability",
                json={"availability_status": availability_status},
                headers={"Authorization": f"Bearer {token}"},
            )
            _raise_for_api_error(response)
            updated_status = _availability_from_response(response.json())
    except (httpx.HTTPError, RuntimeError, ValueError) as exc:
        return _dashboard_response(request, error_message=_error_message(exc))

    return _dashboard_response(
        request,
        availability_status=updated_status,
        success_message="Status ketersediaan berhasil diperbarui.",
    )


@router.get("/status", name="driver_status")
async def status_page(request: Request):
    token = _get_token(request)
    if not token:
        return _status_response(
            request,
            error_message="Sesi login tidak ditemukan. Silakan login kembali.",
        )

    orders: list[dict[str, Any]] = []
    try:
        orders = await _fetch_driver_orders(token)
    except (httpx.HTTPError, RuntimeError, ValueError) as exc:
        return _status_response(request, error_message=_error_message(exc))

    return _status_response(request, orders=orders)


@router.post("/status/{order_id}", name="driver_update_order_status")
async def update_order_status(
    request: Request,
    order_id: int,
    target_status: str = Form(...),
):
    if target_status not in {"ON_THE_WAY", "COMPLETED"}:
        return _status_response(
            request,
            error_message="Status order yang diminta tidak valid.",
        )

    token = _get_token(request)
    if not token:
        return _status_response(
            request,
            error_message="Sesi login tidak ditemukan. Silakan login kembali.",
        )

    try:
        orders = await _fetch_driver_orders(token)
        order = next((item for item in orders if item.get("id") == order_id), None)
        if order is None or order.get("status") not in ACTIVE_ORDER_STATUSES:
            return _status_response(
                request,
                orders=orders,
                error_message="Order aktif tidak ditemukan.",
            )
        if NEXT_ORDER_STATUS.get(order["status"]) != target_status:
            return _status_response(
                request,
                orders=orders,
                error_message="Perubahan status order tidak sesuai urutan.",
            )

        async with create_api_client() as client:
            response = await client.patch(
                f"/api/v1/orders/{order_id}/status",
                json={"status": target_status},
                headers={"Authorization": f"Bearer {token}"},
            )
            _raise_for_api_error(response)
    except (httpx.HTTPError, RuntimeError, ValueError) as exc:
        return _status_response(
            request,
            orders=orders,
            error_message=_error_message(exc),
        )

    return RedirectResponse(url="/driver/status", status_code=303)


@router.get("/history", name="driver_history")
async def history_page(request: Request):
    token = _get_token(request)
    if not token:
        return templates.TemplateResponse(
            request=request,
            name="driver/history.html",
            context={
                "app_name": get_settings().app_name,
                "orders": [],
                "error_message": "Sesi login tidak ditemukan. Silakan login kembali.",
            },
        )

    try:
        async with create_api_client() as client:
            headers = {"Authorization": f"Bearer {token}"}
            response = await client.get(
                "/api/v1/driver/orders/history",
                params={"page": 1, "limit": 100},
                headers=headers,
            )
            _raise_for_api_error(response)
            orders, total = _history_page_from_response(response.json())
            total_pages = (total + 99) // 100
            for page_number in range(2, total_pages + 1):
                response = await client.get(
                    "/api/v1/driver/orders/history",
                    params={"page": page_number, "limit": 100},
                    headers=headers,
                )
                _raise_for_api_error(response)
                page_orders, page_total = _history_page_from_response(response.json())
                if page_total != total:
                    raise ValueError("Jumlah riwayat berubah saat data dimuat.")
                orders.extend(page_orders)
            if len(orders) != total:
                raise ValueError("Data riwayat dari API belum lengkap.")
            order_views = [_order_view(order) for order in orders]
    except (httpx.HTTPError, RuntimeError, ValueError) as exc:
        return templates.TemplateResponse(
            request=request,
            name="driver/history.html",
            context={
                "app_name": get_settings().app_name,
                "orders": [],
                "error_message": _error_message(exc),
            },
        )

    return templates.TemplateResponse(
        request=request,
        name="driver/history.html",
        context={
            "app_name": get_settings().app_name,
            "orders": order_views,
            "error_message": None,
        },
    )
