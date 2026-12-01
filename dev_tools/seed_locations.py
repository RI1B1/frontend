"""
Memasukkan lokasi dari dev_tools/lokasi_ugm.json ke Backend lewat API Admin.

Frontend tidak boleh menulis ke database, jadi data masuk lewat endpoint resmi:
    GET  /api/v1/admin/locations   (cek yang sudah ada)
    POST /api/v1/admin/locations   {"name": ..., "description": ...}   (role ADMIN)

Aman dijalankan berulang: nama yang sudah ada dilewati (dan 409 duplikat dianggap "sudah ada").
Tanpa --apply skrip hanya menampilkan rencana dan TIDAK mengirim apa pun.

Pemakaian (dari root proyek):
    python dev_tools/seed_locations.py --base-url http://127.0.0.1:9000            # rencana saja
    python dev_tools/seed_locations.py --base-url http://127.0.0.1:9000 --apply    # benar-benar kirim

Token ADMIN diberikan lewat variabel lingkungan, bukan ditulis di kode:
    $env:SEED_ADMIN_TOKEN = "<token admin>"        # PowerShell
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

import httpx

API_PREFIX = "/api/v1"
DATA_FILE = Path(__file__).with_name("lokasi_ugm.json")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Seed lokasi preset lewat API Admin.")
    parser.add_argument("--base-url", required=True, help="Alamat Backend, tanpa /api/v1")
    parser.add_argument("--apply", action="store_true", help="Kirim sungguhan (default: hanya rencana)")
    args = parser.parse_args(argv)

    token = os.getenv("SEED_ADMIN_TOKEN", "").strip()
    if not token:
        print("Isi dulu variabel lingkungan SEED_ADMIN_TOKEN dengan token akun ADMIN.")
        return 2

    rows = json.loads(DATA_FILE.read_text(encoding="utf-8"))
    headers = {"Authorization": f"Bearer {token}", "Accept": "application/json"}

    with httpx.Client(base_url=args.base_url.rstrip("/"), headers=headers, timeout=10.0) as client:
        resp = client.get(f"{API_PREFIX}/admin/locations")
        if resp.status_code in (401, 403):
            print(f"Ditolak ({resp.status_code}): token tidak valid atau bukan ADMIN.")
            return 1
        if resp.status_code != 200:
            print(f"Gagal membaca daftar lokasi (status {resp.status_code}).")
            return 1
        existing = {str(loc.get("name", "")).casefold() for loc in resp.json().get("locations", [])}

        todo = [row for row in rows if row["name"].casefold() not in existing]
        print(f"Di file: {len(rows)} | sudah ada di Backend: {len(rows) - len(todo)} | akan ditambahkan: {len(todo)}")
        if not args.apply:
            for row in todo:
                print(f"  + {row['name']}  [{row['description']}]")
            print("Mode rencana. Tambahkan --apply untuk mengirim.")
            return 0

        created = skipped = failed = 0
        for row in todo:
            r = client.post(f"{API_PREFIX}/admin/locations", json=row)
            if r.status_code == 201:
                created += 1
            elif r.status_code == 409:
                skipped += 1
            elif r.status_code in (401, 403):
                print(f"Ditolak ({r.status_code}). Dihentikan.")
                return 1
            else:
                failed += 1
                print(f"  ! Gagal ({r.status_code}): {row['name']}")
        print(f"Selesai. Ditambahkan: {created} | duplikat dilewati: {skipped} | gagal: {failed}")
        return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
