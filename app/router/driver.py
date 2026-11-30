from typing import Any

import httpx
from fastapi import APIRouter, Form, Request
from fastapi.responses import RedirectResponse

from app.config import get_settings
from app.router.auth import cek_akses
from app.services.api_client import (
    api_accept_order,
    api_get_available_orders,
    api_get_driver_availability,
    api_update_driver_availability,
)
from app.templating import templates

router = APIRouter(prefix="/driver", tags=["driver"])
COOKIE_NAME = "access_token"
AVAILABILITY_STATUSES = {"ACTIVE", "INACTIVE"}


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
    availability_status = None
    orders: list[dict[str, Any]] = []
    orders_loaded = False
    try:
        availability_data = _read_response_data(
            api_get_driver_availability(token),
            "availability Driver",
        )
        if (
            not isinstance(availability_data, dict)
            or availability_data.get("availability_status") not in AVAILABILITY_STATUSES
        ):
            raise ValueError("Respons availability Driver dari API tidak valid.")

        availability_status = availability_data["availability_status"]
        if availability_status == "ACTIVE":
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
            "availability_status": availability_status,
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


@router.post("/availability", name="driver_availability_update")
def update_availability(
    request: Request,
    availability_status: str = Form(...),
):
    user, tolak = cek_akses(request, "DRIVER")
    if tolak:
        return tolak
    token = request.cookies.get(COOKIE_NAME)
    if not token:
        return RedirectResponse(
            url=request.app.url_path_for("login_page"),
            status_code=303,
        )
    if availability_status not in AVAILABILITY_STATUSES:
        return _render_dashboard(
            request,
            user,
            token,
            error_message="Pilih status availability yang valid.",
            status_code=400,
        )

    try:
        response = api_update_driver_availability(token, availability_status)
        _read_response_data(response, "pembaruan availability Driver")
    except httpx.HTTPStatusError as exc:
        if exc.response.status_code == 401:
            return RedirectResponse(
                url=request.app.url_path_for("login_page"),
                status_code=303,
            )
        message = (
            "Akun Driver belum disetujui atau belum memenuhi syarat."
            if exc.response.status_code == 403
            else f"Availability gagal diperbarui (HTTP {exc.response.status_code})."
        )
        return _render_dashboard(
            request,
            user,
            token,
            error_message=message,
            status_code=exc.response.status_code if exc.response.status_code == 403 else 502,
        )
    except httpx.RequestError:
        return _render_dashboard(
            request,
            user,
            token,
            error_message="Server API tidak dapat dihubungi. Availability belum berubah.",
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
        url=request.app.url_path_for("driver_dashboard"),
        status_code=303,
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