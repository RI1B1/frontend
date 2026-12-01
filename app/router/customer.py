from collections.abc import Callable
from typing import Any, TypeGuard, cast

import httpx
from fastapi import APIRouter, Form, HTTPException, Query, Request
from fastapi.responses import HTMLResponse, RedirectResponse

from app.config import get_settings
from app.router.auth import cek_akses
from app.services.api_client import (
    api_get_active_driver_count,
    api_get_location,
    api_get_my_orders,
    api_get_order,
    api_get_order_status_history,
    api_cancel_order,
    create_api_client,
)
from app.templating import templates

router = APIRouter(prefix="/customer", tags=["customer"])

SERVICE_TYPE_LABELS = {
    "ANTAR_JEMPUT": "Antar-Jemput",
    "JASA_TITIP": "Jasa Titip",
}

ORDER_STATUS_LABELS = {
    "OPEN": "Menunggu Driver",
    "ACCEPTED": "Diterima Driver",
    "ON_THE_WAY": "Dalam perjalanan",
    "COMPLETED": "Selesai",
    "CANCELLED": "Dibatalkan",
}

SAMPLE_PREVIEW_DATA: dict[str, Any] = {
    "customer_name": "Abdul (Contoh)",
    "active_driver_count": 4,
    "orders": [
        {"id": 101, "service_type": "ANTAR_JEMPUT", "status": "OPEN"},
        {"id": 102, "service_type": "JASA_TITIP", "status": "ON_THE_WAY"},
    ],
}


def _is_order_list(value: Any) -> TypeGuard[list[dict[str, Any]]]:
    if not isinstance(value, list):
        return False
    raw_orders = cast(list[Any], value)
    for order in raw_orders:
        if not isinstance(order, dict):
            return False
        order_data = cast(dict[Any, Any], order)
        if not all(isinstance(key, str) for key in order_data):
            return False
        order_data = cast(dict[str, Any], order)
        if (
            type(order_data.get("id")) is not int
            or not (
                isinstance(order_data.get("service_type"), str)
                or isinstance(order_data.get("service_type"), dict)
            )
            or not isinstance(order_data.get("status"), str)
        ):
            return False
    return True


def format_orders_for_dashboard(raw_orders: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Memformat daftar order agar sesuai dengan tampilan Dashboard Customer."""
    return [
        {
            "id": order.get("id"),
            "service_type": _service_type_label(order),
            "status": order.get("status", ""),
        }
        for order in raw_orders
    ]


def _service_type_label(order: dict[str, Any]) -> str:
    service_type = order.get("service_type", "")
    if isinstance(service_type, dict):
        service_type = service_type.get("code") or service_type.get("name", "")
    return SERVICE_TYPE_LABELS.get(str(service_type), str(service_type))


def _status_label(status: Any) -> str:
    return ORDER_STATUS_LABELS.get(str(status), str(status))


def _extract_orders(payload: dict[str, Any]) -> list[dict[str, Any]] | None:
    data = payload.get("data", payload)
    if isinstance(data, dict):
        data = data.get("orders")
    if _is_order_list(data):
        return data
    return None


def _extract_order(payload: dict[str, Any]) -> dict[str, Any] | None:
    data = payload.get("data", payload)
    if isinstance(data, dict) and isinstance(data.get("order"), dict):
        data = data["order"]
    return data if isinstance(data, dict) else None


def _load_order_locations(
    request: Request,
    token: str,
    order: dict[str, Any],
    location_cache: dict[int, dict[str, Any]] | None = None,
) -> RedirectResponse | None:
    for field in ("pickup_location", "destination_location"):
        location = order.get(field)
        if isinstance(location, dict) and location.get("name"):
            continue

        location_id = order.get(f"{field}_id")
        if type(location_id) is not int or location_id <= 0:
            continue
        if location_cache is not None and location_id in location_cache:
            order[field] = location_cache[location_id]
            continue

        payload, redirect = _fetch_api_payload(
            request,
            lambda location_id=location_id: api_get_location(token, location_id),
            "Lokasi pesanan tidak ditemukan.",
        )
        if redirect:
            return redirect
        location = (payload or {}).get("data", payload or {})
        if isinstance(location, dict) and isinstance(location.get("location"), dict):
            location = location["location"]
        if not isinstance(location, dict) or not location.get("name"):
            raise HTTPException(
                status_code=502,
                detail="Format detail lokasi dari Backend API tidak sesuai.",
            )
        order[field] = location
        if location_cache is not None:
            location_cache[location_id] = location
    return None


def _extract_status_history(payload: dict[str, Any]) -> list[dict[str, Any]] | None:
    data = payload.get("data", payload)
    if isinstance(data, dict):
        data = data.get("history", data.get("status_history"))
    if not isinstance(data, list) or not all(isinstance(item, dict) for item in data):
        return None
    return data


def _fetch_api_payload(
    request: Request,
    fetch: Callable[[], httpx.Response],
    not_found_message: str,
) -> tuple[dict[str, Any] | None, RedirectResponse | None]:
    try:
        response = fetch()
    except httpx.RequestError as exc:
        raise HTTPException(
            status_code=503,
            detail="Tidak dapat terhubung ke server API. Coba beberapa saat lagi.",
        ) from exc
    except RuntimeError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc

    if response.status_code == 401:
        return None, RedirectResponse(
            url=request.app.url_path_for("login_page"),
            status_code=303,
        )
    if response.status_code == 404:
        raise HTTPException(status_code=404, detail=not_found_message)
    try:
        response.raise_for_status()
    except httpx.HTTPStatusError as exc:
        raise HTTPException(
            status_code=502,
            detail=f"Gagal memuat data dari API (HTTP {exc.response.status_code}).",
        ) from exc

    try:
        payload = response.json()
    except ValueError as exc:
        raise HTTPException(
            status_code=502,
            detail="Format respons dari Backend API tidak sesuai.",
        ) from exc
    if not isinstance(payload, dict):
        raise HTTPException(
            status_code=502,
            detail="Format respons dari Backend API tidak sesuai.",
        )
    if payload.get("success") is False:
        raise HTTPException(status_code=502, detail="Backend menyatakan permintaan gagal.")
    return payload, None


def _fetch_dashboard_payload(
    fetch: Callable[[str], httpx.Response],
    token: str,
) -> tuple[dict[str, Any] | None, str | None, bool]:
    try:
        response = fetch(token)
        response.raise_for_status()
        payload = response.json()
        if not isinstance(payload, dict):
            raise ValueError("Format respons API tidak sesuai.")
        if "success" in payload and payload["success"] is not True:
            raise ValueError("Backend menyatakan permintaan gagal.")
        return cast(dict[str, Any], payload), None, False
    except httpx.RequestError:
        return None, "Tidak dapat terhubung ke server API. Coba beberapa saat lagi.", False
    except httpx.HTTPStatusError as exc:
        if exc.response.status_code == 401:
            return None, None, True
        return (
            None,
            f"Gagal memuat data dari API (HTTP {exc.response.status_code}).",
            False,
        )
    except RuntimeError as exc:
        if "APP_BACKEND_API_BASE_URL" not in str(exc):
            raise
        return None, "Konfigurasi Backend API belum tersedia.", False
    except ValueError:
        return None, "Format respons dari Backend API tidak sesuai.", False


def build_customer_dashboard_context(
    preview: str | None = None,
) -> dict[str, Any]:
    """Menyiapkan context tampilan Dashboard Customer."""
    is_sample_preview = preview == "contoh"

    if is_sample_preview:
        customer_name = SAMPLE_PREVIEW_DATA["customer_name"]
        active_drivers_count = SAMPLE_PREVIEW_DATA["active_driver_count"]
        orders = format_orders_for_dashboard(SAMPLE_PREVIEW_DATA["orders"])
    else:
        customer_name = None
        active_drivers_count = None
        orders = []

    return {
        "app_name": get_settings().app_name,
        "is_sample_preview": is_sample_preview,
        "customer_name": customer_name,
        "active_drivers_count": active_drivers_count,
        "orders": orders,
        "driver_count_error": None,
        "orders_error": None,
        "services": [
            {
                "name": "Antar-Jemput",
                "description": "Pesan perjalanan antar atau jemput di sekitar area UGM.",
                "url": "/customer/antar-jemput",
            },
            {
                "name": "Jasa Titip",
                "description": "Titip ambil atau beli barang di sekitar kampus UGM.",
                "url": "/customer/jastip/",
            },
        ],
        "history_url": "/customer/orders",
    }


@router.get("/", name="customer_dashboard")
def dashboard_page(request: Request, preview: str | None = Query(default=None)):
    user, tolak = cek_akses(request, "CUSTOMER")
    if tolak:
        return tolak
    if user is None:
        return RedirectResponse(
            url=request.app.url_path_for("login_page"),
            status_code=303,
        )

    context = build_customer_dashboard_context(preview=preview)
    context["user"] = user
    if not context["is_sample_preview"]:
        context["customer_name"] = user.get("name")
        token = _get_token(request)
        if not token:
            return RedirectResponse(
                url=request.app.url_path_for("login_page"),
                status_code=303,
            )

        count_payload, count_error, unauthorized = _fetch_dashboard_payload(
            api_get_active_driver_count, token
        )
        if unauthorized:
            return RedirectResponse(
                url=request.app.url_path_for("login_page"),
                status_code=303,
            )
        context["driver_count_error"] = count_error
        if count_payload is not None:
            count_data = count_payload.get("data", count_payload)
            count = (
                count_data.get("active_driver_count")
                if isinstance(count_data, dict)
                else None
            )
            if isinstance(count, int) and not isinstance(count, bool) and count >= 0:
                context["active_drivers_count"] = count
            else:
                context["driver_count_error"] = (
                    "Format jumlah Driver aktif dari Backend API tidak sesuai."
                )

        orders_payload, orders_error, unauthorized = _fetch_dashboard_payload(
            api_get_my_orders, token
        )
        if unauthorized:
            return RedirectResponse(
                url=request.app.url_path_for("login_page"),
                status_code=303,
            )
        context["orders_error"] = orders_error
        if orders_payload is not None:
            raw_orders = _extract_orders(orders_payload)
            if _is_order_list(raw_orders):
                context["orders"] = format_orders_for_dashboard(raw_orders)
            else:
                context["orders_error"] = (
                    "Format daftar pesanan dari Backend API tidak sesuai."
                )

    return templates.TemplateResponse(
        request=request,
        name="customer/dashboard.html",
        context=context,
    )


@router.get("/orders", response_class=HTMLResponse, name="customer_order_history")
def customer_order_history(
    request: Request,
    created: str | None = Query(default=None),
):
    user, tolak = cek_akses(request, "CUSTOMER")
    if tolak:
        return tolak
    token = _get_token(request)
    if not token:
        return RedirectResponse(
            url=request.app.url_path_for("login_page"),
            status_code=303,
        )

    payload, redirect = _fetch_api_payload(
        request,
        lambda: api_get_my_orders(token),
        "Riwayat pesanan tidak ditemukan.",
    )
    if redirect:
        return redirect
    orders = _extract_orders(payload or {})
    if orders is None:
        raise HTTPException(
            status_code=502,
            detail="Format daftar pesanan dari Backend API tidak sesuai.",
        )

    location_cache: dict[int, dict[str, Any]] = {}
    for order in orders:
        redirect = _load_order_locations(
            request,
            token,
            order,
            location_cache=location_cache,
        )
        if redirect:
            return redirect

    return templates.TemplateResponse(
        request=request,
        name="customer/orders.html",
        context={
            "app_name": get_settings().app_name,
            "user": user,
            "created": created == "1",
            "orders": [
                {
                    **order,
                    "service_type_label": _service_type_label(order),
                    "status_label": _status_label(order.get("status", "")),
                    "pickup_name": _location_name(order.get("pickup_location")),
                    "destination_name": _location_name(
                        order.get("destination_location")
                    ),
                }
                for order in orders
            ],
        },
    )


@router.get(
    "/orders/{order_id}",
    response_class=HTMLResponse,
    name="customer_order_detail",
)
def customer_order_detail(
    request: Request,
    order_id: int,
    cancelled: str | None = Query(default=None),
    cancel_error: str | None = Query(default=None),
):
    user, tolak = cek_akses(request, "CUSTOMER")
    if tolak:
        return tolak
    token = _get_token(request)
    if not token:
        return RedirectResponse(
            url=request.app.url_path_for("login_page"),
            status_code=303,
        )

    payload, redirect = _fetch_api_payload(
        request,
        lambda: api_get_order(token, order_id),
        "Pesanan tidak ditemukan.",
    )
    if redirect:
        return redirect
    order = _extract_order(payload or {})
    if order is None or order.get("id") != order_id:
        raise HTTPException(status_code=502, detail="Format detail pesanan tidak sesuai.")
    redirect = _load_order_locations(request, token, order)
    if redirect:
        return redirect

    history_payload, redirect = _fetch_api_payload(
        request,
        lambda: api_get_order_status_history(token, order_id),
        "Riwayat status pesanan tidak ditemukan.",
    )
    if redirect:
        return redirect
    status_history = _extract_status_history(history_payload or {})
    if status_history is None:
        raise HTTPException(
            status_code=502,
            detail="Format riwayat status dari Backend API tidak sesuai.",
        )
    history_timestamps = [
        item.get("created_at") or item.get("changed_at") or item.get("updated_at")
        for item in status_history
    ]
    history_timestamps = [timestamp for timestamp in history_timestamps if timestamp]
    if not order.get("created_at") and history_timestamps:
        order["created_at"] = history_timestamps[0]
    if not order.get("updated_at") and history_timestamps:
        order["updated_at"] = history_timestamps[-1]
    driver = order.get("driver")
    driver_id = order.get("driver_id")
    driver_name = _user_name(driver)
    if not driver and type(driver_id) is int:
        driver_name = _user_name({"id": driver_id})
    expected_cost = order.get("optional_cost_expectation")
    if expected_cost in (None, ""):
        expected_cost = order.get("expected_cost")

    return templates.TemplateResponse(
        request=request,
        name="customer/order_detail.html",
        context={
            "app_name": get_settings().app_name,
            "user": user,
            "order": {
                **order,
                "service_type_label": _service_type_label(order),
                "status_label": _status_label(order.get("status", "")),
                "pickup_name": _location_name(order.get("pickup_location")),
                "destination_name": _location_name(
                    order.get("destination_location")
                ),
                "driver_name": driver_name,
                "cost_label": _format_currency(expected_cost),
            },
            "status_history": [
                {
                    **item,
                    "status_label": _status_label(
                        item.get("status")
                        or item.get("to_status")
                        or item.get("new_status", "")
                    ),
                }
                for item in status_history
            ],
            "cancelled": cancelled == "1",
            "cancel_error": cancel_error == "1",
        },
    )


@router.post(
    "/orders/{order_id}/cancel",
    name="customer_cancel_order",
)
def customer_cancel_order(request: Request, order_id: int):
    _, tolak = cek_akses(request, "CUSTOMER")
    if tolak:
        return tolak
    token = _get_token(request)
    if not token:
        return RedirectResponse(
            url=request.app.url_path_for("login_page"),
            status_code=303,
        )

    payload, redirect = _fetch_api_payload(
        request,
        lambda: api_get_order(token, order_id),
        "Pesanan tidak ditemukan.",
    )
    if redirect:
        return redirect
    order = _extract_order(payload or {})
    if order is None or order.get("id") != order_id:
        raise HTTPException(status_code=502, detail="Format detail pesanan tidak sesuai.")
    if order.get("status") != "OPEN":
        return RedirectResponse(
            url=request.app.url_path_for(
                "customer_order_detail", order_id=order_id
            )
            + "?cancel_error=1",
            status_code=303,
        )

    try:
        response = api_cancel_order(token, order_id)
    except httpx.RequestError as exc:
        raise HTTPException(
            status_code=503,
            detail="Tidak dapat terhubung ke server API. Coba beberapa saat lagi.",
        ) from exc
    except RuntimeError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    if response.status_code == 401:
        return RedirectResponse(
            url=request.app.url_path_for("login_page"),
            status_code=303,
        )
    if response.status_code == 404:
        raise HTTPException(status_code=404, detail="Pesanan tidak ditemukan.")
    try:
        response.raise_for_status()
    except httpx.HTTPStatusError as exc:
        raise HTTPException(
            status_code=502,
            detail=f"Pesanan gagal dibatalkan (HTTP {exc.response.status_code}).",
        ) from exc
    return RedirectResponse(
        url=request.app.url_path_for("customer_order_detail", order_id=order_id)
        + "?cancelled=1",
        status_code=303,
    )


@router.get(
    "/orders/{order_id}/confirmation",
    response_class=HTMLResponse,
    name="order_confirmation",
)
def order_confirmation(request: Request, order_id: int):
    user, tolak = cek_akses(request, "CUSTOMER")
    if tolak:
        return tolak
    token = _get_token(request)
    if not token:
        return RedirectResponse(
            url=request.app.url_path_for("login_page"),
            status_code=303,
        )
    payload, redirect = _fetch_api_payload(
        request,
        lambda: api_get_order(token, order_id),
        "Pesanan tidak ditemukan.",
    )
    if redirect:
        return redirect
    order = _extract_order(payload or {})
    if order is None or order.get("id") != order_id:
        raise HTTPException(status_code=502, detail="Format detail pesanan tidak sesuai.")
    redirect = _load_order_locations(request, token, order)
    if redirect:
        return redirect
    expected_cost = order.get("optional_cost_expectation")
    if expected_cost in (None, ""):
        expected_cost = order.get("expected_cost")

    return templates.TemplateResponse(
        request=request,
        name="customer/order_confirmation.html",
        context={
            "app_name": get_settings().app_name,
            "user": user,
            "order": {
                **order,
                "service_type_label": _service_type_label(order),
                "status_label": _status_label(order.get("status", "")),
                "pickup_name": _location_name(order.get("pickup_location")),
                "destination_name": _location_name(
                    order.get("destination_location")
                ),
                "cost_label": _format_currency(expected_cost),
            },
        },
    )


def _location_name(location: Any) -> str:
    if isinstance(location, dict):
        return str(location.get("name") or "Belum tersedia")
    return "Belum tersedia"


def _user_name(user: Any) -> str:
    if isinstance(user, dict):
        return str(user.get("name") or f"ID Driver: {user.get('id')}")
    return "Belum ada Driver"


def _format_currency(value: Any) -> str:
    if value in (None, ""):
        return "Belum ditentukan"
    try:
        amount = float(value)
    except (TypeError, ValueError):
        return str(value)
    return f"Rp {amount:,.0f}".replace(",", ".")


def _get_token(request: Request) -> str | None:
    return request.cookies.get("access_token")


def _fetch_locations(token: str) -> list[dict[str, Any]]:
    with create_api_client() as client:
        response = client.get(
            "locations",
            headers={"Authorization": f"Bearer {token}"},
        )
    response.raise_for_status()
    payload = response.json()
    if not isinstance(payload, dict) or not isinstance(payload.get("locations"), list):
        raise ValueError("Respons daftar lokasi dari API tidak valid.")
    return payload["locations"]


def _build_description(passenger_count: int, notes: str | None) -> str:
    base = f"Antar-jemput {passenger_count} penumpang."
    if notes and notes.strip():
        return f"{base} Catatan: {notes.strip()}"
    return base


def _render_antar_jemput_form(
    request: Request,
    user: dict[str, Any],
    locations: list[dict[str, Any]],
    error_message: str | None = None,
    form_data: dict[str, Any] | None = None,
    status_code: int = 200,
):
    return templates.TemplateResponse(
        request=request,
        name="customer/form_antar_jemput.html",
        context={
            "app_name": get_settings().app_name,
            "user": user,
            "locations": locations,
            "error_message": error_message,
            "form_data": form_data or {},
        },
        status_code=status_code,
    )


def _load_locations_or_respond(
    request: Request,
    user: dict[str, Any],
    token: str,
    form_data: dict[str, Any] | None = None,
):
    try:
        return _fetch_locations(token), None
    except httpx.RequestError:
        return [], _render_antar_jemput_form(
            request,
            user,
            [],
            "Tidak dapat terhubung ke server API. Coba beberapa saat lagi.",
            form_data,
            status_code=502,
        )
    except httpx.HTTPStatusError as exc:
        if exc.response.status_code == 401:
            return [], RedirectResponse(
                url=request.app.url_path_for("login_page"),
                status_code=303,
            )
        return [], _render_antar_jemput_form(
            request,
            user,
            [],
            f"Gagal memuat lokasi dari API (HTTP {exc.response.status_code}).",
            form_data,
            status_code=502,
        )
    except RuntimeError as exc:
        return [], _render_antar_jemput_form(
            request,
            user,
            [],
            str(exc),
            form_data,
            status_code=500,
        )


@router.get("/antar-jemput", response_class=HTMLResponse, name="antar_jemput_page")
def form_antar_jemput_page(request: Request):
    user, tolak = cek_akses(request, "CUSTOMER")
    if tolak:
        return tolak
    token = _get_token(request)
    if not token:
        return RedirectResponse(
            url=request.app.url_path_for("auth_login"),
            status_code=303,
        )
    locations, error_response = _load_locations_or_respond(request, user, token)
    if error_response:
        return error_response
    return _render_antar_jemput_form(request, user, locations)


@router.post(
    "/antar-jemput",
    response_class=HTMLResponse,
    name="antar_jemput_submit",
)
def submit_antar_jemput(
    request: Request,
    pickup_location_id: int = Form(...),
    destination_location_id: int = Form(...),
    passenger_count: int = Form(1),
    expected_cost: str = Form(""),
    notes: str = Form(""),
):
    user, tolak = cek_akses(request, "CUSTOMER")
    if tolak:
        return tolak
    token = _get_token(request)
    if not token:
        return RedirectResponse(
            url=request.app.url_path_for("login_page"),
            status_code=303,
        )

    form_snapshot = {
        "pickup_location_id": str(pickup_location_id),
        "destination_location_id": str(destination_location_id),
        "passenger_count": passenger_count,
        "expected_cost": expected_cost,
        "notes": notes,
    }
    locations, error_response = _load_locations_or_respond(
        request, user, token, form_snapshot
    )
    if error_response:
        return error_response

    error_message: str | None = None
    parsed_cost: float | None = None
    if pickup_location_id <= 0 or destination_location_id <= 0:
        error_message = "Pilih lokasi jemput dan lokasi tujuan yang valid."
    elif pickup_location_id == destination_location_id:
        error_message = "Lokasi jemput dan lokasi tujuan tidak boleh sama."
    elif passenger_count < 1:
        error_message = "Jumlah penumpang minimal 1 orang."
    elif expected_cost.strip():
        try:
            parsed_cost = float(expected_cost)
            if parsed_cost < 0:
                error_message = "Perkiraan biaya tidak boleh negatif."
        except ValueError:
            error_message = "Format perkiraan biaya tidak valid."

    if error_message:
        return _render_antar_jemput_form(
            request,
            user,
            locations,
            error_message,
            form_snapshot,
            status_code=400,
        )

    payload: dict[str, Any] = {
        "service_type": "ANTAR_JEMPUT",
        "pickup_location_id": pickup_location_id,
        "destination_location_id": destination_location_id,
        "description": _build_description(passenger_count, notes),
    }
    if parsed_cost is not None:
        payload["expected_cost"] = parsed_cost

    try:
        with create_api_client() as client:
            response = client.post(
                "orders",
                json=payload,
                headers={"Authorization": f"Bearer {token}"},
            )
    except httpx.RequestError:
        return _render_antar_jemput_form(
            request,
            user,
            locations,
            "Tidak dapat terhubung ke server API. Coba beberapa saat lagi.",
            form_snapshot,
            status_code=502,
        )
    except RuntimeError as exc:
        return _render_antar_jemput_form(
            request,
            user,
            locations,
            str(exc),
            form_snapshot,
            status_code=500,
        )

    if response.status_code == 401:
        return RedirectResponse(
            url=request.app.url_path_for("login_page"),
            status_code=303,
        )
    if response.status_code == 201:
        try:
            response_payload = response.json()
        except ValueError:
            response_payload = {}
        order = (
            _extract_order(response_payload)
            if isinstance(response_payload, dict)
            else None
        )
        order_id = order.get("id") if order else None
        if type(order_id) is int and order_id > 0:
            return RedirectResponse(
                url=request.app.url_path_for(
                    "order_confirmation", order_id=order_id
                ),
                status_code=303,
            )
        return RedirectResponse(
            url=request.app.url_path_for("customer_order_history") + "?created=1",
            status_code=303,
        )

    detail = "Gagal membuat pesanan antar-jemput."
    try:
        error_payload = response.json()
    except ValueError:
        error_payload = None
    if isinstance(error_payload, dict) and error_payload.get("detail"):
        detail = str(error_payload["detail"])

    return _render_antar_jemput_form(
        request,
        user,
        locations,
        detail,
        form_snapshot,
        status_code=response.status_code if response.status_code >= 400 else 400,
)

@router.get(
    "/jastip/",
    response_class=HTMLResponse,
    name="customer_jastip_form",
)
def jastip_form_page(request: Request):
    user, tolak = cek_akses(request, "CUSTOMER")
    if tolak:
        return tolak

    token = _get_token(request)
    if not token:
        return RedirectResponse(
            url=request.app.url_path_for("login_page"),
            status_code=303,
        )

    try:
        locations = _fetch_locations(token)
    except httpx.RequestError:
        return templates.TemplateResponse(
            request=request,
            name="customer/jastip_form.html",
            context={
                "app_name": get_settings().app_name,
                "user": user,
                "locations": [],
                "error_message": "Tidak dapat terhubung ke server API.",
            },
            status_code=502,
        )
    except httpx.HTTPStatusError as exc:
        if exc.response.status_code == 401:
            return RedirectResponse(
                url=request.app.url_path_for("login_page"),
                status_code=303,
            )
        return templates.TemplateResponse(
            request=request,
            name="customer/jastip_form.html",
            context={
                "app_name": get_settings().app_name,
                "user": user,
                "locations": [],
                "error_message": "Gagal memuat daftar lokasi dari API.",
            },
            status_code=502,
        )
    except (RuntimeError, ValueError) as exc:
        return templates.TemplateResponse(
            request=request,
            name="customer/jastip_form.html",
            context={
                "app_name": get_settings().app_name,
                "user": user,
                "locations": [],
                "error_message": str(exc),
            },
            status_code=500,
        )

    return templates.TemplateResponse(
        request=request,
        name="customer/jastip_form.html",
        context={
            "app_name": get_settings().app_name,
            "user": user,
            "locations": locations,
        },
    )


@router.post(
    "/jastip/",
    response_class=HTMLResponse,
    name="customer_jastip_submit",
)
def submit_jastip(
    request: Request,
    pickup_location_id: int = Form(...),
    destination_location_id: int = Form(...),
    description: str = Form(...),
    expected_cost: str = Form(""),
):
    user, tolak = cek_akses(request, "CUSTOMER")
    if tolak:
        return tolak

    token = _get_token(request)
    if not token:
        return RedirectResponse(
            url=request.app.url_path_for("login_page"),
            status_code=303,
        )

    form_data = {
        "pickup_location_id": str(pickup_location_id),
        "destination_location_id": str(destination_location_id),
        "description": description,
        "expected_cost": expected_cost,
    }

    try:
        locations = _fetch_locations(token)
    except httpx.RequestError:
        return templates.TemplateResponse(
            request=request,
            name="customer/jastip_form.html",
            context={
                "app_name": get_settings().app_name,
                "user": user,
                "locations": [],
                "error_message": "Tidak dapat terhubung ke server API.",
                "form_data": form_data,
            },
            status_code=502,
        )
    except httpx.HTTPStatusError as exc:
        if exc.response.status_code == 401:
            return RedirectResponse(
                url=request.app.url_path_for("login_page"),
                status_code=303,
            )
        return templates.TemplateResponse(
            request=request,
            name="customer/jastip_form.html",
            context={
                "app_name": get_settings().app_name,
                "user": user,
                "locations": [],
                "error_message": "Gagal memuat daftar lokasi dari API.",
                "form_data": form_data,
            },
            status_code=502,
        )
    except (RuntimeError, ValueError) as exc:
        return templates.TemplateResponse(
            request=request,
            name="customer/jastip_form.html",
            context={
                "app_name": get_settings().app_name,
                "user": user,
                "locations": [],
                "error_message": str(exc),
                "form_data": form_data,
            },
            status_code=500,
        )

    error_message = None
    parsed_cost = None

    if pickup_location_id <= 0 or destination_location_id <= 0:
        error_message = "Pilih lokasi penjemputan dan tujuan yang valid."
    elif pickup_location_id == destination_location_id:
        error_message = "Lokasi penjemputan dan tujuan tidak boleh sama."
    elif not description.strip():
        error_message = "Deskripsi pesanan wajib diisi."
    elif expected_cost.strip():
        try:
            parsed_cost = float(expected_cost)
            if parsed_cost < 0:
                error_message = "Perkiraan biaya tidak boleh negatif."
        except ValueError:
            error_message = "Format perkiraan biaya tidak valid."

    if error_message:
        return templates.TemplateResponse(
            request=request,
            name="customer/jastip_form.html",
            context={
                "app_name": get_settings().app_name,
                "user": user,
                "locations": locations,
                "error_message": error_message,
                "form_data": form_data,
            },
            status_code=400,
        )

    payload: dict[str, Any] = {
        "service_type": "JASA_TITIP",
        "pickup_location_id": pickup_location_id,
        "destination_location_id": destination_location_id,
        "description": description.strip(),
    }

    if parsed_cost is not None:
        payload["expected_cost"] = parsed_cost

    try:
        with create_api_client() as client:
            response = client.post(
                "orders",
                json=payload,
                headers={"Authorization": f"Bearer {token}"},
            )
    except httpx.RequestError:
        return templates.TemplateResponse(
            request=request,
            name="customer/jastip_form.html",
            context={
                "app_name": get_settings().app_name,
                "user": user,
                "locations": locations,
                "error_message": "Tidak dapat terhubung ke server API.",
                "form_data": form_data,
            },
            status_code=502,
        )
    except RuntimeError as exc:
        return templates.TemplateResponse(
            request=request,
            name="customer/jastip_form.html",
            context={
                "app_name": get_settings().app_name,
                "user": user,
                "locations": locations,
                "error_message": str(exc),
                "form_data": form_data,
            },
            status_code=500,
        )

    if response.status_code == 401:
        return RedirectResponse(
            url=request.app.url_path_for("login_page"),
            status_code=303,
        )

    if response.status_code == 201:
        try:
            response_payload = response.json()
        except ValueError:
            response_payload = {}
        order = (
            _extract_order(response_payload)
            if isinstance(response_payload, dict)
            else None
        )
        order_id = order.get("id") if order else None
        if type(order_id) is int and order_id > 0:
            return RedirectResponse(
                url=request.app.url_path_for(
                    "order_confirmation", order_id=order_id
                ),
                status_code=303,
            )
        return RedirectResponse(
            url=request.app.url_path_for("customer_order_history") + "?created=1",
            status_code=303,
        )

    detail = "Gagal membuat pesanan jasa titip."
    try:
        error_payload = response.json()
    except ValueError:
        error_payload = None

    if isinstance(error_payload, dict) and error_payload.get("detail"):
        detail = str(error_payload["detail"])

    return templates.TemplateResponse(
        request=request,
        name="customer/jastip_form.html",
        context={
            "app_name": get_settings().app_name,
            "user": user,
            "locations": locations,
            "error_message": detail,
            "form_data": form_data,
        },
        status_code=response.status_code if response.status_code >= 400 else 400,
    )
