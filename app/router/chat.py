from typing import Any

import httpx
from fastapi import APIRouter, Form, Query, Request
from fastapi.responses import RedirectResponse
from starlette.responses import Response

from app.config import get_settings
from app.router.auth import COOKIE_NAME, alamat, cek_akses
from app.services.api_client import (
    api_get_my_orders,
    api_get_order_messages,
    api_send_order_message,
)
from app.templating import templates

router = APIRouter(prefix="/chat", tags=["chat"])
MAX_MESSAGE_LENGTH = 2000
ACTIVE_ORDER_STATUSES = {"ACCEPTED", "ON_THE_WAY"}


def _active_orders_from_payload(payload: Any) -> list[dict[str, Any]]:
    data = payload.get("data", payload) if isinstance(payload, dict) else None
    if isinstance(data, dict):
        data = data.get("orders")
    if not isinstance(data, list):
        raise ValueError("Format daftar pesanan aktif dari API tidak valid.")

    active_orders = []
    for order in data:
        if not isinstance(order, dict):
            raise ValueError("Daftar pesanan aktif berisi data yang tidak valid.")
        order_id = order.get("id")
        status = order.get("status")
        if not isinstance(order_id, int) or not isinstance(status, str):
            raise ValueError("ID atau status pesanan aktif tidak valid.")
        if status not in ACTIVE_ORDER_STATUSES:
            continue
        destination = order.get("destination_location")
        destination_name = (
            destination.get("name")
            if isinstance(destination, dict)
            and isinstance(destination.get("name"), str)
            else "Tujuan belum tersedia"
        )
        active_orders.append(
            {
                "id": order_id,
                "status_label": (
                    "Dalam perjalanan" if status == "ON_THE_WAY" else "Diterima Driver"
                ),
                "destination": destination_name,
            }
        )
    return active_orders


@router.get("/", name="chat_home")
def chat_page(request: Request, order_id: int | None = Query(default=None)):
    user, tolak = cek_akses(request, ("CUSTOMER", "DRIVER"))
    if tolak:
        return tolak
    token = request.cookies.get(COOKIE_NAME)
    if not token:
        return RedirectResponse(alamat(request, "login_page"), status_code=303)
    if order_id is not None:
        if order_id < 1:
            return templates.TemplateResponse(
                request=request,
                name="chat/index.html",
                context={
                    "app_name": get_settings().app_name,
                    "user": user,
                    "error_message": "Nomor order harus lebih besar dari 0.",
                },
                status_code=400,
            )
        return RedirectResponse(
            request.app.url_path_for("chat_conversation", order_id=order_id),
            status_code=303,
        )
    try:
        response = api_get_my_orders(token)
        response.raise_for_status()
        active_orders = _active_orders_from_payload(response.json())
        error_message = None
    except httpx.HTTPStatusError as exc:
        if exc.response.status_code == 401:
            return RedirectResponse(alamat(request, "login_page"), status_code=303)
        active_orders = []
        error_message = f"Pesanan aktif gagal dimuat (HTTP {exc.response.status_code})."
    except httpx.RequestError:
        active_orders = []
        error_message = "Server API tidak dapat dihubungi. Coba muat ulang."
    except RuntimeError as exc:
        active_orders = []
        error_message = str(exc)
    except ValueError as exc:
        active_orders = []
        error_message = str(exc)
    return templates.TemplateResponse(
        request=request,
        name="chat/index.html",
        context={
            "app_name": get_settings().app_name,
            "user": user,
            "active_orders": active_orders,
            "error_message": error_message,
        },
    )


def _read_messages(
    token: str,
    order_id: int,
    user_id: int,
) -> list[dict[str, Any]]:
    response = api_get_order_messages(token, order_id)
    response.raise_for_status()
    payload = response.json()
    if (
        not isinstance(payload, dict)
        or not isinstance(payload.get("messages"), list)
        or not all(
            isinstance(message, dict)
            and isinstance(message.get("id"), int)
            and isinstance(message.get("sender_id"), int)
            and isinstance(message.get("message"), str)
            and isinstance(message.get("created_at"), str)
            for message in payload["messages"]
        )
    ):
        raise ValueError("Respons daftar pesan dari API tidak valid.")
    return [
        {**message, "is_own": message["sender_id"] == user_id}
        for message in payload["messages"]
    ]


def _render_chat(
    request: Request,
    user: dict[str, Any],
    order_id: int,
    messages: list[dict[str, Any]],
    *,
    error_message: str | None = None,
    success_message: str | None = None,
    message_draft: str = "",
    read_only: bool = False,
    status_code: int = 200,
) -> Response:
    return templates.TemplateResponse(
        request=request,
        name="chat/index.html",
        context={
            "app_name": get_settings().app_name,
            "user": user,
            "order_id": order_id,
            "messages": messages,
            "error_message": error_message,
            "success_message": success_message,
            "message_draft": message_draft,
            "read_only": read_only,
            "max_message_length": MAX_MESSAGE_LENGTH,
        },
        status_code=status_code,
    )


def _http_error_message(status_code: int) -> tuple[str, bool, int]:
    if status_code == 403:
        return "Kamu tidak memiliki akses ke chat order ini.", True, 403
    if status_code == 404:
        return "Order tidak ditemukan.", True, 404
    if status_code == 409:
        return "Order sudah selesai atau dibatalkan. Chat hanya dapat dibaca.", True, 409
    if status_code == 422:
        return "Pesan tidak valid. Pastikan panjangnya 1-2.000 karakter.", False, 422
    return f"Permintaan chat gagal (HTTP {status_code}).", False, 502


@router.get("/{order_id}", name="chat_conversation")
def chat_conversation(
    request: Request,
    order_id: int,
    sent: int | None = Query(default=None),
):
    user, tolak = cek_akses(request, ("CUSTOMER", "DRIVER"))
    if tolak:
        return tolak
    token = request.cookies.get(COOKIE_NAME)
    if not token:
        return RedirectResponse(alamat(request, "login_page"), status_code=303)

    try:
        messages = _read_messages(token, order_id, user["id"])
    except httpx.HTTPStatusError as exc:
        if exc.response.status_code == 401:
            return RedirectResponse(alamat(request, "login_page"), status_code=303)
        error_message, read_only, status_code = _http_error_message(
            exc.response.status_code
        )
        return _render_chat(
            request,
            user,
            order_id,
            [],
            error_message=error_message,
            read_only=read_only,
            status_code=status_code,
        )
    except httpx.RequestError:
        return _render_chat(
            request,
            user,
            order_id,
            [],
            error_message="Server API tidak dapat dihubungi. Coba muat ulang.",
            read_only=True,
            status_code=502,
        )
    except (RuntimeError, ValueError) as exc:
        return _render_chat(
            request,
            user,
            order_id,
            [],
            error_message=str(exc),
            read_only=True,
            status_code=503 if isinstance(exc, RuntimeError) else 502,
        )

    return _render_chat(
        request,
        user,
        order_id,
        messages,
        success_message="Pesan berhasil dikirim." if sent == 1 else None,
    )


@router.post("/{order_id}", name="chat_send_message")
def chat_send_message(request: Request, order_id: int, message: str = Form("")):
    user, tolak = cek_akses(request, ("CUSTOMER", "DRIVER"))
    if tolak:
        return tolak
    token = request.cookies.get(COOKIE_NAME)
    if not token:
        return RedirectResponse(alamat(request, "login_page"), status_code=303)

    message = message.strip()
    error_message = None
    if not message:
        error_message = "Pesan tidak boleh kosong."
    elif len(message) > MAX_MESSAGE_LENGTH:
        error_message = (
            f"Pesan tidak boleh lebih dari {MAX_MESSAGE_LENGTH} karakter."
        )

    if error_message is None:
        try:
            response = api_send_order_message(token, order_id, message)
            if response.status_code == 201:
                return RedirectResponse(
                    f"{request.app.url_path_for('chat_conversation', order_id=order_id)}?sent=1",
                    status_code=303,
                )
            if response.status_code == 401:
                return RedirectResponse(alamat(request, "login_page"), status_code=303)
            error_message, read_only, status_code = _http_error_message(
                response.status_code
            )
        except httpx.RequestError:
            error_message = (
                "Server API tidak dapat dihubungi. Pesan belum dipastikan terkirim."
            )
            read_only = False
            status_code = 502
        except RuntimeError as exc:
            error_message = str(exc)
            read_only = False
            status_code = 503
    else:
        read_only = False
        status_code = 400

    try:
        messages = _read_messages(token, order_id, user["id"])
    except httpx.HTTPStatusError as exc:
        if exc.response.status_code == 401:
            return RedirectResponse(alamat(request, "login_page"), status_code=303)
        if exc.response.status_code == 409:
            read_only = True
        error_message = (
            f"{error_message} Riwayat pesan gagal dimuat "
            f"(HTTP {exc.response.status_code})."
        )
        messages = []
    except httpx.RequestError:
        error_message = (
            f"{error_message} Riwayat pesan gagal dimuat karena server API "
            "tidak dapat dihubungi."
        )
        messages = []
    except (RuntimeError, ValueError) as exc:
        error_message = f"{error_message} Riwayat pesan gagal dimuat: {exc}"
        messages = []

    return _render_chat(
        request,
        user,
        order_id,
        messages,
        error_message=error_message,
        message_draft=message,
        read_only=read_only,
        status_code=status_code,
    )