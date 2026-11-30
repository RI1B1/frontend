from fastapi import APIRouter, Request

from app.config import get_settings
from app.router.auth import cek_akses
from app.templating import templates

router = APIRouter(prefix="/chat", tags=["chat"])


@router.get("/", name="chat_home")
def chat_page(request: Request):
    user, tolak = cek_akses(request, ("CUSTOMER", "DRIVER"))
    if tolak:
        return tolak
    return templates.TemplateResponse(
        request=request,
        name="chat/index.html",
        context={"app_name": get_settings().app_name, "user": user},
    )