from typing import Any

import httpx
from fastapi import APIRouter, Form, Query, Request
from fastapi.responses import HTMLResponse, RedirectResponse

from app.config import get_settings
from app.router.auth import cek_akses
from app.services.api_client import create_api_client
from app.templating import templates

router = APIRouter(prefix="/customer", tags=["customer"])

SERVICE_TYPE_LABELS = {
    "ANTAR_JEMPUT": "Antar-Jemput",
    "JASA_TITIP": "Jasa Titip",
}

SAMPLE_PREVIEW_DATA = {
    "customer_name": "Abdul (Contoh)",
    "active_driver_count": 4,
    "orders": [
        {"id": 101, "service_type": "ANTAR_JEMPUT", "status": "OPEN"},
        {"id": 102, "service_type": "JASA_TITIP", "status": "ON_THE_WAY"},
    ],
}


def format_orders_for_dashboard(raw_orders: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Memformat daftar order agar sesuai dengan tampilan Dashboard Customer."""
    return [
        {
            "id": order.get("id"),
            "service_type": SERVICE_TYPE_LABELS.get(
                order.get("service_type", ""), order.get("service_type", "")
            ),
            "status": order.get("status", ""),
        }
        for order in raw_orders
    ]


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
        "history_url": None,
    }


@router.get("/", name="customer_dashboard")
def dashboard_page(request: Request, preview: str | None = Query(default=None)):
    user, tolak = cek_akses(request, "CUSTOMER")
    if tolak:
        return tolak
    context = build_customer_dashboard_context(preview=preview)
    context["user"] = user
    return templates.TemplateResponse(
        request=request,
        name="customer/dashboard.html",
        context=context,
    )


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
        return RedirectResponse(
            url=request.app.url_path_for("customer_dashboard"),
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
        return RedirectResponse(
            url=request.app.url_path_for("customer_dashboard"),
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
