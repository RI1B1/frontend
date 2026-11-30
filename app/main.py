from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.responses import RedirectResponse
from fastapi.staticfiles import StaticFiles

from app.config import get_settings
from app.router import router
from app.templating import templates

APP_DIR = Path(__file__).resolve().parent
settings = get_settings()

app = FastAPI(title=settings.app_name, debug=settings.debug)
app.mount(
    "/static",
    StaticFiles(directory=str(APP_DIR / "static")),
    name="static",
)
app.include_router(router)


@app.get("/login", include_in_schema=False)
@app.post("/login", include_in_schema=False)
async def legacy_login():
    return RedirectResponse(url="/auth/login", status_code=307)


@app.get("/register", include_in_schema=False)
@app.post("/register", include_in_schema=False)
async def legacy_register():
    return RedirectResponse(url="/auth/register", status_code=307)


@app.get("/", include_in_schema=False)
async def home(request: Request):
    return templates.TemplateResponse(
        request=request,
        name="index.html",
        context={"app_name": settings.app_name},
    )




