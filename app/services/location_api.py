"""
Pengambilan data lokasi preset dari Backend API.  (Tugas 3.4 - Abian)

Satu-satunya tempat yang memanggil endpoint lokasi:
    GET /api/v1/locations
    GET /api/v1/locations/{location_id}

Memakai client bersama `create_api_client()` (app/services/api_client.py), jadi
URL dan timeout Backend mengikuti APP_BACKEND_API_BASE_URL dan
APP_BACKEND_API_TIMEOUT_SECONDS di .env. Tidak ada akses database.

Client itu SINKRON (httpx.Client) dan base_url-nya sudah berakhiran /api/v1/,
sehingga path di sini RELATIF ("locations", bukan "/api/v1/locations").
Sama seperti router lain di repo ini, route pemanggil memakai `def` biasa
(FastAPI menjalankannya di threadpool):

    from app.services.location_api import LocationAPIError, get_active_locations

    try:
        locations = get_active_locations(token)
    except LocationAPIError as exc:
        ...  # exc.kind, exc.title, exc.message, exc.http_status
"""
from __future__ import annotations

import logging
from dataclasses import dataclass

import httpx

from app.services.api_client import create_api_client

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Pesan ramah pengguna (Bahasa Indonesia)
# ---------------------------------------------------------------------------
USER_TITLES = {
    "unauthorized": "Silakan login terlebih dahulu",
    "forbidden": "Akses ditolak",
    "not_found": "Lokasi tidak ditemukan",
    "unavailable": "Layanan sedang tidak dapat dihubungi",
    "unexpected": "Terjadi kesalahan",
}

USER_MESSAGES = {
    "unauthorized": "Sesi Anda telah berakhir atau Anda belum login. Silakan login kembali.",
    "forbidden": "Anda tidak memiliki akses untuk melihat data lokasi.",
    "not_found": "Lokasi yang Anda cari tidak ada atau sudah tidak tersedia.",
    "unavailable": (
        "Data lokasi belum dapat dimuat karena layanan sedang tidak dapat dihubungi. "
        "Silakan coba lagi beberapa saat lagi."
    ),
    "unexpected": "Data lokasi tidak dapat diproses saat ini. Silakan coba lagi.",
}


class LocationAPIError(Exception):
    """
    Error saat mengambil data lokasi dari Backend.

    kind:
        "unauthorized"  -> 401 atau token tidak ada
        "forbidden"     -> 403
        "not_found"     -> 404
        "unavailable"   -> Backend mati/timeout/5xx, atau URL Backend belum dikonfigurasi
        "unexpected"    -> respons aneh (status lain / JSON tidak sesuai kontrak)
    """

    def __init__(self, kind: str, status_code: int | None = None):
        self.kind = kind if kind in USER_MESSAGES else "unexpected"
        self.status_code = status_code
        self.title = USER_TITLES[self.kind]
        self.message = USER_MESSAGES[self.kind]
        super().__init__(self.message)

    @property
    def http_status(self) -> int:
        """Kode HTTP untuk halaman web yang dikirim ke browser."""
        return {
            "unauthorized": 401,
            "forbidden": 403,
            "not_found": 404,
            "unavailable": 503,
        }.get(self.kind, 502)


# ---------------------------------------------------------------------------
# Model data
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class Location:
    """Satu lokasi preset. Field mengikuti kontrak API (id, name, description, is_active)."""

    id: int
    name: str
    description: str
    is_active: bool

    @classmethod
    def from_api(cls, data: dict) -> "Location":
        try:
            return cls(
                id=int(data["id"]),
                name=str(data["name"]),
                description=str(data.get("description") or ""),
                is_active=data.get("is_active") is True,
            )
        except (KeyError, TypeError, ValueError, AttributeError) as exc:
            logger.warning("Bentuk data lokasi tidak sesuai kontrak API: %r", data)
            raise LocationAPIError("unexpected") from exc


# ---------------------------------------------------------------------------
# Pemanggilan API
# ---------------------------------------------------------------------------
def _get_json(path: str, token: str | None):
    """GET ke Backend dengan header Bearer. Semua kegagalan diubah menjadi LocationAPIError.

    `path` relatif terhadap base_url client (".../api/v1/"), mis. "locations".
    """
    if not token:
        raise LocationAPIError("unauthorized", 401)

    try:
        client = create_api_client()
    except RuntimeError:  # APP_BACKEND_API_BASE_URL belum diisi di .env
        logger.warning("APP_BACKEND_API_BASE_URL belum dikonfigurasi")
        raise LocationAPIError("unavailable") from None

    headers = {"Authorization": f"Bearer {token}", "Accept": "application/json"}

    try:
        with client:
            response = client.get(path, headers=headers)
    except httpx.RequestError as exc:  # termasuk ConnectError dan timeout
        logger.warning("Backend tidak dapat dihubungi (%s): %s", path, exc.__class__.__name__)
        raise LocationAPIError("unavailable") from exc

    status = response.status_code
    if status == 200:
        try:
            return response.json()
        except ValueError as exc:
            logger.warning("Respons %s bukan JSON valid", path)
            raise LocationAPIError("unexpected", status) from exc
    if status == 401:
        raise LocationAPIError("unauthorized", status)
    if status == 403:
        raise LocationAPIError("forbidden", status)
    if status == 404:
        raise LocationAPIError("not_found", status)
    if status >= 500:
        logger.warning("Backend mengembalikan %s untuk %s", status, path)
        raise LocationAPIError("unavailable", status)

    logger.warning("Status tidak terduga %s untuk %s", status, path)
    raise LocationAPIError("unexpected", status)


def get_active_locations(token: str | None) -> list[Location]:
    """
    GET /api/v1/locations  ->  daftar lokasi AKTIF.

    Backend sudah hanya mengirim lokasi aktif, tetapi di sini disaring lagi
    (is_active == True) sebagai pengaman supaya lokasi nonaktif tidak pernah
    muncul di katalog maupun dropdown pesanan baru.
    Daftar kosong adalah hasil valid (bukan error).
    """
    data = _get_json("locations", token)
    items = data.get("locations") if isinstance(data, dict) else None
    if not isinstance(items, list):
        logger.warning("Respons /locations tidak memiliki daftar 'locations'")
        raise LocationAPIError("unexpected")

    locations = [Location.from_api(item) for item in items]
    return [loc for loc in locations if loc.is_active]


def get_location(location_id: int, token: str | None) -> Location:
    """
    GET /api/v1/locations/{location_id}  ->  satu lokasi (aktif atau tidak).
    Raise LocationAPIError("not_found") bila Backend mengembalikan 404.
    """
    try:
        safe_id = int(location_id)  # hanya angka yang boleh masuk ke URL (anti path-injection)
    except (TypeError, ValueError):
        raise LocationAPIError("not_found", 404) from None
    data = _get_json(f"locations/{safe_id}", token)
    return Location.from_api(data)


# ---------------------------------------------------------------------------
# Validasi pilihan lokasi pada form pesanan
# ---------------------------------------------------------------------------
def _to_active_id(raw, active_ids: set[int]) -> int | None:
    try:
        value = int(str(raw).strip())
    except (TypeError, ValueError):
        return None
    return value if value in active_ids else None


def validate_location_pair(
    pickup_raw,
    destination_raw,
    active_locations: list[Location],
    *,
    reject_same: bool = False,
) -> tuple[int | None, int | None, dict[str, str]]:
    """
    Memeriksa nilai form pickup_location_id dan destination_location_id.

    Mengembalikan (pickup_id, destination_id, errors).
      - pickup_id / destination_id: int bila valid, None bila tidak.
      - errors: dict {nama_field: pesan}, kosong bila semuanya valid.
        Nama field sama dengan `name` di komponen dropdown, sehingga dict ini
        bisa langsung diberikan ke `location_pair_select(..., errors=errors)`.

    reject_same: bila True, lokasi awal dan tujuan tidak boleh sama. Form
    Antar-Jemput sudah menerapkan aturan ini, jadi di sana dipakai True.
    Aturannya belum tertulis di API Contract; Backend tetap penentu akhir.

    Ini hanya validasi tampilan. Validasi final tetap dilakukan Backend.
    """
    active_ids = {loc.id for loc in active_locations}
    errors: dict[str, str] = {}

    pickup_id = _to_active_id(pickup_raw, active_ids)
    destination_id = _to_active_id(destination_raw, active_ids)

    if pickup_id is None:
        errors["pickup_location_id"] = (
            "Lokasi awal wajib dipilih."
            if not str(pickup_raw or "").strip()
            else "Lokasi awal yang dipilih tidak tersedia. Silakan pilih lokasi lain."
        )
    if destination_id is None:
        errors["destination_location_id"] = (
            "Lokasi tujuan wajib dipilih."
            if not str(destination_raw or "").strip()
            else "Lokasi tujuan yang dipilih tidak tersedia. Silakan pilih lokasi lain."
        )
    if reject_same and pickup_id is not None and pickup_id == destination_id:
        errors["destination_location_id"] = "Lokasi tujuan tidak boleh sama dengan lokasi awal."

    return pickup_id, destination_id, errors
