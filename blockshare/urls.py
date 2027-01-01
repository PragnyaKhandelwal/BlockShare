import requests
from django.conf import settings
from django.contrib import admin
from django.db import connection
from django.http import JsonResponse
from django.urls import include, path
from django.views.decorators.http import require_GET
from drf_spectacular.views import SpectacularAPIView, SpectacularSwaggerView

from api.views import rpc_proxy
from core.models import SystemConfig
from storage.models import StorageNode

# Connect and read timeouts kept short so /readyz fails fast when the RPC hangs.
READY_CHAIN_TIMEOUT_S = (0.4, 0.4)


def healthz(request):
    return JsonResponse({"status": "ok"})


def _check_blockchain_block(rpc_url: str) -> int:
    # Call JSON-RPC directly instead of Web3.HTTPProvider: web3.py retries
    # failed requests by default, which pushes a hung RPC past one second.
    resp = requests.post(
        rpc_url,
        json={"jsonrpc": "2.0", "method": "eth_blockNumber", "params": [], "id": 1},
        timeout=READY_CHAIN_TIMEOUT_S,
    )
    resp.raise_for_status()
    payload = resp.json()
    result = payload.get("result")
    if "error" in payload or not isinstance(result, str):
        raise ValueError("unexpected RPC response")
    return int(result, 16)


@require_GET
def readyz(request):
    checks: dict[str, dict] = {}

    try:
        with connection.cursor() as cursor:
            cursor.execute("SELECT 1")
            cursor.fetchone()
        checks["database"] = {"ok": True}
    except Exception:
        checks["database"] = {"ok": False}

    config = None
    if checks["database"]["ok"]:
        try:
            config = SystemConfig.get()
        except Exception:
            checks["storage_nodes"] = {"ok": False}
        else:
            try:
                up = StorageNode.objects.filter(status=StorageNode.STATUS_UP).count()
                required = config.replication_factor
                checks["storage_nodes"] = {"ok": up >= required, "up": up, "required": required}
            except Exception:
                checks["storage_nodes"] = {"ok": False}
    else:
        checks["storage_nodes"] = {"ok": False}

    if config is None:
        checks["blockchain"] = {"ok": False, "enabled": None}
    elif not config.blockchain_enabled:
        checks["blockchain"] = {"ok": True, "enabled": False}
    else:
        try:
            checks["blockchain"] = {
                "ok": True,
                "enabled": True,
                "block": _check_blockchain_block(settings.BLOCKCHAIN_RPC_URL),
            }
        except Exception:
            checks["blockchain"] = {"ok": False, "enabled": True}

    ready = all(check["ok"] for check in checks.values())
    return JsonResponse({"status": "ok" if ready else "error", "checks": checks}, status=200 if ready else 503)


urlpatterns = [
    path("admin/", admin.site.urls),
    path("api/", include("api.urls")),
    path("api/schema/", SpectacularAPIView.as_view(), name="schema"),
    path("api/docs/", SpectacularSwaggerView.as_view(url_name="schema"), name="api-docs"),
    path("rpc", rpc_proxy, name="rpc"),
    path("healthz", healthz),
    path("readyz", readyz),
    path("", include("web.urls")),
]
