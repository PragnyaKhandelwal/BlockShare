import json

import requests
from web3 import Web3
from django.db import IntegrityError
from django.conf import settings
from django.contrib.auth import get_user_model
from django.db.models import Avg, Count, Sum
from django.http import JsonResponse, StreamingHttpResponse
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_POST
from drf_spectacular.utils import extend_schema
from rest_framework import mixins, status, viewsets
from rest_framework.authtoken.models import Token
from rest_framework.authtoken.views import ObtainAuthToken
from rest_framework.decorators import action, api_view, permission_classes
from rest_framework.parsers import FormParser, JSONParser, MultiPartParser
from rest_framework.permissions import AllowAny, IsAdminUser, IsAuthenticated
from rest_framework.response import Response

from accounts.models import MetaMaskChallenge, Profile, generate_nonce
from accounts.wallet import (
    build_metamask_challenge,
    ensure_wallet,
    find_or_create_metamask_user,
    metamask_challenge_expired,
    metamask_challenge_fields,
    request_site,
    siwe_chain_id,
    spa_site,
    verify_metamask_signature,
)
from coordination import get_coordinator
from coordination.base import CoordinationError
from coordination.eth import CONTRACT_NAMES, ChainTxError, ChainUnavailable, get_chain
from coordination.models import ChainTransaction
from core.models import OperationMetric, SystemConfig
from core.ratelimit import ClientIPScopedRateThrottle, throttle_scope
from core.services import set_blockchain_mode, update_settings
from files import services
from files.models import StoredFile, Transfer
from storage.controller import StorageController
from storage.models import ChunkLocation, StorageNode
from storage.monitor import check_nodes
from storage_node.client import NodeClient, NodeError

from . import serializers as s


def _error(exc, code=status.HTTP_400_BAD_REQUEST):
    return Response({"detail": str(exc)}, status=code)


# ---------------------------------------------------------------- auth

class ObtainToken(ObtainAuthToken):
    throttle_classes = [ClientIPScopedRateThrottle]
    throttle_scope = "auth"


@extend_schema(request=s.RegisterSerializer, responses=s.UserSerializer)
@throttle_scope("register")
@api_view(["POST"])
@permission_classes([AllowAny])
def register(request):
    ser = s.RegisterSerializer(data=request.data)
    ser.is_valid(raise_exception=True)
    user = get_user_model().objects.create_user(**ser.validated_data)
    ensure_wallet(user)
    token, _ = Token.objects.get_or_create(user=user)
    return Response({**s.UserSerializer(user).data, "token": token.key}, status=status.HTTP_201_CREATED)


@extend_schema(responses=s.UserSerializer)
@api_view(["GET"])
def me(request):
    ensure_wallet(request.user)
    return Response(s.UserSerializer(request.user).data)


# ------------------------------------------------- MetaMask auth (token-based, used by the standalone SPA)

def _challenge_fields(challenge):
    return metamask_challenge_fields(
        address=challenge.address, purpose=challenge.purpose, domain=challenge.domain, uri=challenge.uri,
        chain_id=challenge.chain_id, nonce=challenge.nonce, issued_at=challenge.created_at,
    )


def _request_domains(request):
    """Domains a challenge presented by this request may name.

    The API host counts even when an allowlisted Origin is present: behind a
    same-origin proxy, browsers send Origin with the POST but not with the GET
    that created the challenge.
    """
    spa = spa_site(request)
    return [request_site(request)[0]] + ([spa[0]] if spa else [])


def _mint_challenge(request, address, purpose):
    """Store a fresh nonce for the wallet - one row per (address, purpose), replaced on every request."""
    challenge = MetaMaskChallenge.objects.filter(address__iexact=address, purpose=purpose).first()
    if challenge is None:
        challenge = MetaMaskChallenge(address=address, purpose=purpose)
    challenge.nonce = generate_nonce()
    challenge.domain, challenge.uri = spa_site(request) or request_site(request)
    challenge.chain_id = siwe_chain_id()
    challenge.save()  # auto_now keeps created_at current, restarting the TTL
    return challenge


def _pop_challenge(address, purpose):
    """Return the stored message fields only if still fresh; the challenge is single-use either way."""
    challenge = MetaMaskChallenge.objects.filter(address__iexact=address, purpose=purpose).first()
    if challenge is None:
        return None
    # Of several simultaneous requests only the one that deletes the row may use it.
    deleted, _ = MetaMaskChallenge.objects.filter(pk=challenge.pk, nonce=challenge.nonce).delete()
    fields = _challenge_fields(challenge)
    return fields if deleted and not metamask_challenge_expired(fields) else None


@extend_schema(responses={"address": str, "nonce": str, "message": str})
@throttle_scope("metamask_nonce")
@api_view(["GET"])
@permission_classes([AllowAny])
def metamask_nonce(request):
    """Step 1 of MetaMask sign-in: mint the challenge message for the wallet to sign."""
    raw_address = (request.query_params.get("address") or "").strip()
    purpose = request.query_params.get("mode", "login")

    if purpose not in (MetaMaskChallenge.LOGIN, MetaMaskChallenge.LINK):
        return _error("Invalid challenge mode.")
    if not Web3.is_address(raw_address):
        return _error("Invalid Ethereum address.")
    if purpose == MetaMaskChallenge.LINK and not request.user.is_authenticated:
        return _error("Authentication required to link a wallet.", 401)

    address = Web3.to_checksum_address(raw_address)
    challenge = _mint_challenge(request, address, purpose)
    return Response({
        "address": address,
        "nonce": challenge.nonce,
        "message": build_metamask_challenge(_challenge_fields(challenge)),
    })


@extend_schema(request=s.MetaMaskSignatureSerializer)
@throttle_scope("metamask_verify")
@api_view(["POST"])
@permission_classes([AllowAny])
def metamask_verify(request):
    """Step 2 of MetaMask sign-in: verify the signature and return an auth token."""
    ser = s.MetaMaskSignatureSerializer(data=request.data)
    ser.is_valid(raise_exception=True)
    address = Web3.to_checksum_address(ser.validated_data["address"])

    challenge = _pop_challenge(address, MetaMaskChallenge.LOGIN)
    if challenge is None:
        return _error("Sign-in challenge expired or missing. Please try again.", 401)
    if not verify_metamask_signature(challenge, ser.validated_data["signature"], _request_domains(request)):
        return _error("MetaMask signature verification failed.", 401)

    try:
        user, profile, _created = find_or_create_metamask_user(address)
    except IntegrityError:
        return _error("Account creation conflict. Please try again.", 409)

    token, _ = Token.objects.get_or_create(user=user)
    return Response({
        **s.UserSerializer(user).data,
        "token": token.key,
        "metamask_address": address,
        "custodial_address": profile.eth_address,
    })


@extend_schema(request=s.MetaMaskSignatureSerializer)
@api_view(["POST"])
@permission_classes([IsAuthenticated])
def metamask_link(request):
    """Link (or unlink) the caller's MetaMask wallet, mirroring the web flow."""
    profile = ensure_wallet(request.user)

    if request.data.get("unlink"):
        if not request.user.has_usable_password():
            return _error("Cannot unlink MetaMask because this account has no password set.")
        profile.metamask_address = None
        profile.save(update_fields=["metamask_address"])
        return Response({"metamask_address": None, "custodial_address": profile.eth_address})

    ser = s.MetaMaskSignatureSerializer(data=request.data)
    ser.is_valid(raise_exception=True)
    address = Web3.to_checksum_address(ser.validated_data["address"])

    challenge = _pop_challenge(address, MetaMaskChallenge.LINK)
    if challenge is None:
        return _error("Wallet link challenge expired or missing. Please try again.", 401)
    if Profile.objects.filter(metamask_address__iexact=address).exclude(pk=profile.pk).exists():
        return _error("This MetaMask wallet is already linked to another account.", 409)
    if not verify_metamask_signature(challenge, ser.validated_data["signature"], _request_domains(request)):
        return _error("Invalid signature for wallet linking.", 401)

    try:
        profile.metamask_address = address
        profile.save(update_fields=["metamask_address"])
    except IntegrityError:
        return _error("This MetaMask wallet is already linked to another account.", 409)
    return Response({"metamask_address": profile.metamask_address, "custodial_address": profile.eth_address})


# ---------------------------------------------------------------- files

class FileViewSet(mixins.ListModelMixin, mixins.RetrieveModelMixin, mixins.DestroyModelMixin,
                  viewsets.GenericViewSet):
    """Files owned by the caller. Authorization is delegated to the active coordinator."""

    serializer_class = s.FileSerializer
    parser_classes = [JSONParser, MultiPartParser, FormParser]

    def get_queryset(self):
        return StoredFile.objects.filter(deleted=False)

    def _file(self, pk):
        return services.accessible_file(self.request.user, pk)

    def list(self, request):
        try:
            files = get_coordinator().owned_files(request.user)
        except CoordinationError as exc:
            return _error(exc, 503)
        ctx = {"permissions": {f.pk: "owner" for f in files}}
        return Response(s.FileSerializer(files, many=True, context=ctx).data)

    def retrieve(self, request, pk=None):
        try:
            file, perm = self._file(pk)
        except (services.ServiceError, CoordinationError) as exc:
            return _error(exc, 404)
        return Response(s.FileDetailSerializer(file, context={"permissions": {file.pk: perm}}).data)

    @extend_schema(responses=s.SharingActivitySerializer(many=True))
    @action(detail=True, methods=["get"])
    def activity(self, request, pk=None):
        try:
            file, _ = self._file(pk)
            events = services.sharing_activity(request.user, file)
        except (services.ServiceError, CoordinationError) as exc:
            return _error(exc, 403)
        page = self.paginate_queryset(events)
        if page is not None:
            return self.get_paginated_response(s.SharingActivitySerializer(page, many=True).data)
        return Response(s.SharingActivitySerializer(events, many=True).data)

    def destroy(self, request, pk=None):
        try:
            file, _ = self._file(pk)
            services.delete(request.user, file)
        except (services.ServiceError, CoordinationError) as exc:
            return _error(exc, 403)
        return Response(status=status.HTTP_204_NO_CONTENT)

    @extend_schema(request=s.UploadSerializer, responses=s.FileSerializer)
    @action(detail=False, methods=["post"])
    def upload(self, request):
        ser = s.UploadSerializer(data=request.data)
        ser.is_valid(raise_exception=True)
        try:
            file = services.upload_file(request.user, ser.validated_data["file"], ser.validated_data.get("comment", ""))
        except (services.ServiceError, CoordinationError) as exc:
            return _error(exc)
        return Response(s.FileSerializer(file, context={"permissions": {file.pk: "owner"}}).data,
                        status=status.HTTP_201_CREATED)

    @extend_schema(request=s.UploadSerializer, responses=s.VersionSerializer)
    @action(detail=True, methods=["post"])
    def versions(self, request, pk=None):
        ser = s.UploadSerializer(data=request.data)
        ser.is_valid(raise_exception=True)
        try:
            file, _ = self._file(pk)
            version = services.upload_version(request.user, file, ser.validated_data["file"],
                                              ser.validated_data.get("comment", ""))
        except (services.ServiceError, CoordinationError) as exc:
            return _error(exc)
        return Response(s.VersionSerializer(version).data, status=status.HTTP_201_CREATED)

    @extend_schema(request=s.RestoreVersionSerializer, responses={201: s.VersionSerializer})
    @action(detail=True, methods=["post"])
    def restore(self, request, pk=None):
        ser = s.RestoreVersionSerializer(data=request.data)
        ser.is_valid(raise_exception=True)
        try:
            file, _ = self._file(pk)
            version = services.restore_version(request.user, file, ser.validated_data["version"])
        except CoordinationError as exc:
            return _error(exc, 403)
        except services.ServiceError as exc:
            return _error(exc)
        return Response(s.VersionSerializer(version).data, status=status.HTTP_201_CREATED)

    @extend_schema(responses={200: bytes})
    @action(detail=True, methods=["get"])
    def download(self, request, pk=None):
        try:
            file, _ = self._file(pk)
            version, stream, info = services.open_download(request.user, file, request.query_params.get("version"))
        except (services.ServiceError, CoordinationError) as exc:
            return _error(exc, 403)
        resp = StreamingHttpResponse(stream, content_type=file.mime_type or "application/octet-stream")
        resp["Content-Disposition"] = f'attachment; filename="{file.name}"'
        resp["Content-Length"] = str(version.size)
        resp["X-BlockShare-Merkle-Root"] = info["root"]
        resp["X-BlockShare-Coordinator"] = info["mode"]
        return resp

    @extend_schema(request=s.ShareRequestSerializer, responses=s.ShareSerializer)
    @action(detail=True, methods=["post"])
    def share(self, request, pk=None):
        ser = s.ShareRequestSerializer(data=request.data)
        ser.is_valid(raise_exception=True)
        try:
            file, _ = self._file(pk)
            share = services.share(request.user, file, ser.validated_data["username"],
                                   ser.validated_data["permission"], ser.validated_data.get("expires_at"))
        except (services.ServiceError, CoordinationError) as exc:
            return _error(exc)
        return Response(s.ShareSerializer(share).data)

    @extend_schema(request=s.UsernameSerializer, responses=None)
    @action(detail=True, methods=["post"])
    def revoke(self, request, pk=None):
        ser = s.UsernameSerializer(data=request.data)
        ser.is_valid(raise_exception=True)
        try:
            file, _ = self._file(pk)
            services.revoke(request.user, file, ser.validated_data["username"])
        except (services.ServiceError, CoordinationError) as exc:
            return _error(exc)
        return Response({"revoked": ser.validated_data["username"]})

    @extend_schema(request=s.UsernameSerializer, responses=None)
    @action(detail=True, methods=["post"], url_path="transfer-ownership")
    def transfer_ownership(self, request, pk=None):
        ser = s.UsernameSerializer(data=request.data)
        ser.is_valid(raise_exception=True)
        try:
            file, _ = self._file(pk)
            services.transfer_ownership(request.user, file, ser.validated_data["username"])
        except (services.ServiceError, CoordinationError) as exc:
            return _error(exc)
        return Response({"owner": ser.validated_data["username"]})

    @extend_schema(request=s.RenameSerializer, responses=s.FileSerializer)
    @action(detail=True, methods=["post"])
    def rename(self, request, pk=None):
        ser = s.RenameSerializer(data=request.data)
        ser.is_valid(raise_exception=True)
        try:
            file, perm = self._file(pk)
            services.rename(request.user, file, ser.validated_data["name"])
        except (services.ServiceError, CoordinationError) as exc:
            return _error(exc, 403 if isinstance(exc, CoordinationError) else status.HTTP_400_BAD_REQUEST)
        return Response(s.FileSerializer(file, context={"permissions": {file.pk: perm}}).data)

    @extend_schema(responses=None)
    @action(detail=True, methods=["post"])
    def verify(self, request, pk=None):
        try:
            file, _ = self._file(pk)
            report = services.verify_file(request.user, file, request.data.get("version"))
        except (services.ServiceError, CoordinationError) as exc:
            return _error(exc)
        report["file"] = str(report["file"].pk)
        report["version"] = report["version"].number
        return Response(report)

    @extend_schema(responses=None)
    @action(detail=True, methods=["get"])
    def chunks(self, request, pk=None):
        try:
            file, _ = self._file(pk)
            version = services.get_version(file, request.query_params.get("version"))
        except (services.ServiceError, CoordinationError) as exc:
            return _error(exc, 404)
        locs = StorageController().locations(list(version.chunks.values_list("sha256", flat=True)))
        return Response([{**s.ChunkSerializer(c).data, "nodes": [n.node_id for n in locs.get(c.sha256, [])]}
                         for c in version.chunks.all()])


@extend_schema(responses=s.FileSerializer(many=True))
@api_view(["GET"])
def shared_with_me(request):
    try:
        pairs = get_coordinator().shared_files(request.user)
    except CoordinationError as exc:
        return _error(exc, 503)
    files = [f for f, _ in pairs]
    return Response(s.FileSerializer(files, many=True, context={"permissions": {f.pk: p for f, p in pairs}}).data)


# ---------------------------------------------------------------- cluster

class NodeViewSet(viewsets.ModelViewSet):
    queryset = StorageNode.objects.all()
    serializer_class = s.NodeSerializer

    def get_permissions(self):
        if self.action in ("list", "retrieve"):
            return [IsAuthenticated()]
        return [IsAdminUser()]

    @action(detail=False, methods=["post"])
    def refresh(self, request):
        check_nodes()
        return Response(s.NodeSerializer(StorageNode.objects.all(), many=True).data)

    @extend_schema(responses=None)
    @action(detail=True, methods=["post"])
    def simulate(self, request, pk=None):
        """Body: {"offline": true|false, "latency_ms": int} - network fault injection."""
        node = self.get_object()
        cmd = {k: request.data[k] for k in ("offline", "latency_ms") if k in request.data}
        try:
            state = NodeClient(node.endpoint, settings.CLUSTER_KEY, 3).admin(**cmd)
        except NodeError as exc:
            return _error(exc, 502)
        check_nodes()
        return Response(state)


class TransferViewSet(viewsets.ReadOnlyModelViewSet):
    serializer_class = s.TransferSerializer

    def get_queryset(self):
        qs = Transfer.objects.select_related("user", "file")
        return qs if self.request.user.is_staff else qs.filter(user=self.request.user)


@extend_schema(request=s.SystemSerializer, responses=s.SystemSerializer)
@api_view(["GET", "PATCH"])
def system(request):
    if request.method == "PATCH":
        if not request.user.is_staff:
            return _error("Only administrators can change the system configuration.", 403)
        serializer = s.SystemSerializer(SystemConfig.get(), data=request.data, partial=True)
        if not serializer.is_valid():
            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)
        data = serializer.validated_data
        try:
            if "blockchain_enabled" in data:
                set_blockchain_mode(data["blockchain_enabled"])
        except (ChainUnavailable, ChainTxError, CoordinationError, OSError) as exc:
            return _error(exc, 503)
        update_settings(data.get("chunk_size"), data.get("replication_factor"), data.get("auto_repair"))
    return Response(s.SystemSerializer(SystemConfig.get()).data)


@api_view(["POST"])
@permission_classes([IsAdminUser])
def maintenance(request, task):
    ctrl = StorageController()
    if task == "repair":
        return Response(ctrl.repair())
    if task == "gc":
        return Response(ctrl.garbage_collect())
    if task == "sync-chain":
        from coordination.blockchain import ensure_chain_ready

        try:
            return Response(ensure_chain_ready())
        except Exception as exc:
            return _error(exc, 503)
    return _error("unknown task", 404)


@api_view(["GET"])
def stats(request):
    by_mode = (OperationMetric.objects.values("op", "mode").annotate(avg_ms=Avg("duration_ms"), n=Count("id"))
               .order_by("op", "mode"))
    gas = ChainTransaction.objects.filter(ok=True).values("function").annotate(avg_gas=Avg("gas_used"), n=Count("id"))
    return Response({
        "files": StoredFile.objects.filter(deleted=False).count(),
        "nodes_up": StorageNode.objects.filter(status="up").count(),
        "nodes_total": StorageNode.objects.count(),
        "stored_bytes": ChunkLocation.objects.aggregate(b=Sum("size"))["b"] or 0,
        "transfers": Transfer.objects.count(),
        "chain_transactions": ChainTransaction.objects.count(),
        "latency_by_mode": list(by_mode),
        "gas_by_function": list(gas),
    })


@api_view(["GET"])
@permission_classes([AllowAny])
def chain_config(request):
    """Public deployment info for wallets / the CLI (no secrets)."""
    config = SystemConfig.get()
    return Response({
        "mode": config.mode,
        "chain_id": config.chain_id,
        "rpc_proxy": request.build_absolute_uri("/rpc"),
        "contracts": {"NodeRegistry": config.node_registry_address, "FileRegistry": config.file_registry_address,
                      "FileSharing": config.file_sharing_address},
    })


@api_view(["GET"])
def blockchain_explorer(request):
    """Chain state for the standalone SPA's explorer page (JSON mirror of the server-rendered view)."""
    ensure_wallet(request.user)
    config = SystemConfig.get()
    data = {
        "mode": config.mode,
        "connected": False,
        "contracts": {name: getattr(config, field) for name, field in
                      zip(CONTRACT_NAMES, ("node_registry_address", "file_registry_address", "file_sharing_address"))},
    }
    chain = get_chain()
    data["connected"] = chain.ping()
    if data["connected"]:
        try:
            w3 = chain.w3
            latest = w3.eth.block_number
            blocks = [
                {"number": n, "hash": "0x" + bytes(w3.eth.get_block(n)["hash"]).hex(),
                 "txs": len(w3.eth.get_block(n)["transactions"]), "gas": w3.eth.get_block(n)["gasUsed"],
                 "ts": w3.eth.get_block(n)["timestamp"]}
                for n in range(latest, max(-1, latest - 9), -1)
            ]
            wallets = [
                {"user": u.username, "address": (addr := ensure_wallet(u).eth_address),
                 "balance_eth": chain.balance_eth(addr), "is_me": u.pk == request.user.pk}
                for u in get_user_model().objects.order_by("username")
            ]
            data.update({"chain_id": chain.chain_id, "latest": latest, "blocks": blocks,
                         "client": w3.client_version, "wallets": wallets})
        except Exception as exc:
            data["error"] = str(exc)
    data["transactions"] = s.ChainTxSerializer(
        ChainTransaction.objects.select_related("user", "file")[:30], many=True).data
    data["gas_by_function"] = list(
        ChainTransaction.objects.filter(ok=True).values("function")
        .annotate(avg_gas=Avg("gas_used"), n=Count("id"), avg_latency_ms=Avg("latency_ms")).order_by("function"))
    return Response(data)


# ---------------------------------------------------------------- read-only JSON-RPC proxy

RPC_READ_METHODS = {
    "eth_chainId", "net_version", "eth_blockNumber", "eth_call", "eth_getLogs", "eth_getBlockByNumber",
    "eth_getBlockByHash", "eth_getTransactionByHash", "eth_getTransactionReceipt", "eth_getBalance",
    "eth_getCode", "eth_gasPrice", "eth_estimateGas", "web3_clientVersion", "eth_getTransactionCount",
}


@csrf_exempt
@require_POST
def rpc_proxy(request):
    """Lets anyone verify on-chain state (ownership, grants, Merkle roots) without trusting Django's database.

    Only read methods are forwarded - the proxy can never be used to send transactions.
    """
    try:
        payload = json.loads(request.body or b"{}")
    except ValueError:
        return JsonResponse({"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "parse error"}},
                            status=400)
    calls = payload if isinstance(payload, list) else [payload]
    if len(calls) > 50:
        return JsonResponse({"error": "batch too large"}, status=400)
    for c in calls:
        if c.get("method") not in RPC_READ_METHODS:
            return JsonResponse({"jsonrpc": "2.0", "id": c.get("id"),
                                 "error": {"code": -32601, "message": f"method {c.get('method')} not allowed"}},
                                status=403)
    try:
        upstream = requests.post(settings.BLOCKCHAIN_RPC_URL, json=payload, timeout=15)
    except requests.RequestException as exc:
        return JsonResponse({"jsonrpc": "2.0", "id": None, "error": {"code": -32000, "message": str(exc)}},
                            status=502)
    return JsonResponse(upstream.json(), safe=False)
