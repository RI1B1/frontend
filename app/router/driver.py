from typing import Any

import httpx
from fastapi import APIRouter, Request
from fastapi.responses import RedirectResponse

from app.config import get_settings
from app.router.auth import cek_akses
from app.services.api_client import (
    api_accept_order,
    api_get_available_orders,
    create_api_client,
)
from app.templating import templates

router = APIRouter(prefix="/driver", tags=["driver"])
COOKIE_NAME = "access_token"


def _read_response_data(response: httpx.Response, resource: str) -> Any:
    response.raise_for_status()
    payload = response.json()
    if not isinstance(payload, dict) or "data" not in payload:
        raise ValueError(f"Respons {resource} dari API tidak valid.")
    return payload["data"]


def _render_dashboard(
    request: Request,
    user: dict[str, Any],
    token: str,
    *,
    error_message: str | None = None,
    success_message: str | None = None,
    status_code: int = 200,
):
    orders: list[dict[str, Any]] = []
    orders_loaded = False
    try:
        orders_data = _read_response_data(
            api_get_available_orders(token),
            "daftar order tersedia",
        )
        if orders_data is not None and (
            not isinstance(orders_data, list)
            or not all(isinstance(order, dict) for order in orders_data)
        ):
            raise ValueError("Respons daftar order tersedia dari API tidak valid.")
        orders = orders_data or []
        orders_loaded = True
    except httpx.HTTPStatusError as exc:
        if exc.response.status_code == 401:
            return RedirectResponse(
                url=request.app.url_path_for("login_page"),
                status_code=303,
            )
        if exc.response.status_code == 403:
            error_message = (
                "Akun Driver belum disetujui atau belum memenuhi syarat untuk "
                "mengakses order."
            )
            status_code = 403
        else:
            error_message = (
                "Data dashboard gagal dimuat dari API "
                f"(HTTP {exc.response.status_code})."
            )
            status_code = 502
    except httpx.RequestError:
        error_message = "Server API tidak dapat dihubungi. Coba lagi sebentar lagi."
        status_code = 502
    except (RuntimeError, ValueError) as exc:
        error_message = str(exc)
        status_code = 503 if isinstance(exc, RuntimeError) else 502

    return templates.TemplateResponse(
        request=request,
        name="driver/dashboard.html",
        context={
            "app_name": get_settings().app_name,
            "user": user,
            "orders": orders,
            "orders_loaded": orders_loaded,
            "error_message": error_message,
            "success_message": success_message,
        },
        status_code=status_code,
    )


@router.get("/", name="driver_dashboard")
def dashboard_page(request: Request, accepted: int | None = None):
    user, tolak = cek_akses(request, "DRIVER")
    if tolak:
        return tolak
    token = request.cookies.get(COOKIE_NAME)
    if not token:
        return RedirectResponse(
            url=request.app.url_path_for("login_page"),
            status_code=303,
        )
    success_message = (
        f"Order #{accepted} berhasil diterima." if accepted is not None else None
    )
    return _render_dashboard(
        request,
        user,
        token,
        success_message=success_message,
    )


@router.post("/orders/{order_id}/accept", name="driver_accept_order")
def accept_order(request: Request, order_id: int):
    user, tolak = cek_akses(request, "DRIVER")
    if tolak:
        return tolak
    token = request.cookies.get(COOKIE_NAME)
    if not token:
        return RedirectResponse(
            url=request.app.url_path_for("login_page"),
            status_code=303,
        )

    try:
        response = api_accept_order(token, order_id)
        _read_response_data(response, "penerimaan order")
    except httpx.HTTPStatusError as exc:
        if exc.response.status_code == 401:
            return RedirectResponse(
                url=request.app.url_path_for("login_page"),
                status_code=303,
            )
        if exc.response.status_code == 409:
            message = "Order sudah diterima Driver lain atau tidak lagi tersedia."
            status_code = 409
        elif exc.response.status_code == 403:
            message = "Akun Driver belum disetujui atau belum berstatus aktif."
            status_code = 403
        else:
            message = f"Order gagal diterima (HTTP {exc.response.status_code})."
            status_code = 502
        return _render_dashboard(
            request,
            user,
            token,
            error_message=message,
            status_code=status_code,
        )
    except httpx.RequestError:
        return _render_dashboard(
            request,
            user,
            token,
            error_message="Server API tidak dapat dihubungi. Order belum dipastikan diterima.",
            status_code=502,
        )
    except (RuntimeError, ValueError) as exc:
        return _render_dashboard(
            request,
            user,
            token,
            error_message=str(exc),
            status_code=503 if isinstance(exc, RuntimeError) else 502,
        )

    return RedirectResponse(
        url=request.app.url_path_for("driver_dashboard") + f"?accepted={order_id}",
        status_code=303,
    )


@router.get("/history", name="driver_history")
async def history_page(request: Request):
    orders = [
        {"kode": "ORD-002", "tujuan": "Jl. Ir. Sutami No. 36", "status": "Selesai", "waktu": "27 Nov 2026, 14.20"},
        {"kode": "ORD-001", "tujuan": "Pasar Gede", "status": "Selesai", "waktu": "26 Nov 2026, 09.05"},
    ]
    return templates.TemplateResponse(
        request=request,
        name="driver/history.html",
        context={"app_name": get_settings().app_name, "orders": orders},
    )


STATUS_FLOW = [
    ("ditugaskan", "Ditugaskan"),
    ("menuju_penjemputan", "Menuju lokasi jemput"),
    ("barang_diambil", "Barang diambil"),
    ("dalam_pengantaran", "Dalam pengantaran"),
    ("selesai", "Selesai"),
]
KEYS = [key for key, _ in STATUS_FLOW]
active_order = {
    "id": 3,
    "kode": "ORD-003",
    "tujuan": "Jl. Slamet Riyadi No. 12",
    "status": "ditugaskan",
}


def render_status(request: Request, error: str | None = None):
    current = KEYS.index(active_order["status"])
    steps = []
    for i, (_, label) in enumerate(STATUS_FLOW):
        state = "done" if i < current else "active" if i == current else "todo"
        steps.append({"label": label, "state": state})
    has_next = current + 1 < len(KEYS)
    return templates.TemplateResponse(
        request=request,
        name="driver/status.html",
        context={
            "app_name": get_settings().app_name,
            "order": active_order,
            "current_label": STATUS_FLOW[current][1],
            "steps": steps,
            "next_key": KEYS[current + 1] if has_next else None,
            "next_label": STATUS_FLOW[current + 1][1] if has_next else None,
            "error": error,
        },
    )


@router.get("/status", name="driver_status")
async def status_page(request: Request):
    return render_status(request)


BACKEND_STATUS = {
    "dalam_pengantaran": "ON_THE_WAY",
    "selesai": "COMPLETED",
}


def error_message(exc: Exception) -> str:
    if isinstance(exc, RuntimeError):
        return "Alamat backend belum diatur. Hubungi admin."
    if isinstance(exc, httpx.TimeoutException):
        return "Server lama merespons. Coba lagi sebentar."
    if isinstance(exc, httpx.HTTPStatusError):
        code = exc.response.status_code
        try:
            detail = exc.response.json().get("detail")
        except ValueError:
            detail = None
        if code == 401:
            return "Sesi habis. Silakan login ulang."
        if code == 403:
            return "Kamu tidak punya izin mengubah status order ini."
        if code == 404:
            return "Order tidak ditemukan."
        if code in (400, 409):
            return detail if isinstance(detail, str) else "Status tidak bisa diubah saat ini."
        if code == 422:
            return "Data yang dikirim tidak valid."
        if code >= 500:
            return "Terjadi masalah di server. Coba lagi nanti."
        return "Gagal mengubah status. Coba lagi."
    return "Tidak ada koneksi internet atau server tidak bisa dijangkau."


@router.post("/status/{target}", name="driver_update_status")
async def update_status(request: Request, target: str):
    current = KEYS.index(active_order["status"])
    allowed = KEYS[current + 1] if current + 1 < len(KEYS) else None
    if target != allowed:
        return render_status(request, error="Status tidak boleh dilompati atau diulang.")

    backend_status = BACKEND_STATUS.get(target)
    if backend_status:
        token = getattr(get_settings(), "dev_driver_token", None)
        if not token:
            return render_status(request, error="Sesi habis. Silakan login ulang.")
        try:
            async with create_api_client() as client:
                response = await client.patch(
                    f"/api/v1/orders/{active_order['id']}/status",
                    json={"status": backend_status},
                    headers={"Authorization": f"******"},
                )
                response.raise_for_status()
        except (httpx.HTTPError, RuntimeError) as exc:
            return render_status(request, error=error_message(exc))

    active_order["status"] = target
    return RedirectResponse(url="/driver/status", status_code=303)