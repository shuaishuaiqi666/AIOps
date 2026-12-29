"""Root URL configuration for AIOps Agent platform."""

from pathlib import Path
from django.conf import settings
from django.contrib import admin
from django.http import FileResponse, HttpResponse
from django.urls import include, path, re_path


def serve_spa_index(request):
    index_file = Path(settings.FRONTEND_DIST) / "index.html"
    if index_file.exists():
        return FileResponse(index_file.open("rb"), content_type="text/html; charset=utf-8")
    return HttpResponse(
        "<h1>AIOps Agent API Running</h1><p>Frontend not built yet. Run <code>npm run build</code> in <code>frontend/</code> or use Vite dev server.</p>",
        content_type="text/html; charset=utf-8",
    )


def serve_spa_asset(request, asset_path: str):
    target = (Path(settings.FRONTEND_DIST) / "assets" / asset_path).resolve()
    assets_root = (Path(settings.FRONTEND_DIST) / "assets").resolve()
    if str(target).startswith(str(assets_root)) and target.is_file():
        ctype = "application/javascript" if target.suffix == ".js" else (
            "text/css" if target.suffix == ".css" else "application/octet-stream"
        )
        return FileResponse(target.open("rb"), content_type=ctype)
    return HttpResponse(status=404)


urlpatterns = [
    path("admin/", admin.site.urls),
    path("api/", include("ops_agent.urls")),
    re_path(r"^assets/(?P<asset_path>.+)$", serve_spa_asset),
    re_path(r"^(?!api/|admin/|assets/).*$", serve_spa_index),
]
