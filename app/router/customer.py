from fastapi import APIRouter, Request

from app.config import get_settings
from app.router.auth import cek_akses
from app.templating import templates

router = APIRouter(prefix="/customer", tags=["customer"])


@router.get("/", name="customer_dashboard")
def dashboard_page(request: Request):
    user, tolak = cek_akses(request, "CUSTOMER")
    if tolak:
        return tolak
    return templates.TemplateResponse(
        request=request,
        name="customer/dashboard.html",
        context={"app_name": get_settings().app_name, "user": user},
    )