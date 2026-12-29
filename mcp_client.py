"""Dependency-free Higgsfield remote MCP adapter for the ReelStudio backend.

Public interface
----------------
Higgsfield(store_secret_callback=None) owns no HTTP callback server or UI. The
backend sends the URL from start_login() to the browser and passes the query
dictionary from /oauth/callback to finish_login(). parse_qs dictionaries work.
The callback receives a deep-copied credentials dictionary after every change.
Persist it using the backend's encrypted secret store. Restore it with
load_credentials(dict), or assign a dictionary to .tokens before first use.
disconnect() clears local credentials. It does not claim server-side revocation.

probe() performs MCP initialization, tools/list and read-only model discovery
when an input enum does not identify a unique Seedance model. It never uploads,
estimates or generates. get_status() is entirely local.
list_tools() returns the original advertised tool schemas. call_tool(name,
arguments) is an explicit low-level operation and may incur provider charges.
It validates arguments first, never retries an ambiguous request, and returns
the original MCP CallToolResult. No method grants permission to spend money.
The backend must enforce approval, budgets and retry guards before submit().

upload(path) returns a normalized provider reference {url?, id?, raw}. Only
explicit base64 schemas or a signed PUT ticket plus confirmation are supported.
Local paths are never sent to the remote server. seedance_model() returns
{id, name, raw} from an advertised enum or read-only model discovery. A unique
Seedance selection is required. Set preferred_model to an exact advertised ID
when multiple Seedance variants exist. No alternate model is substituted.

prepare(job, analysis, prompt, refs) is local after discovery and returns the
validated {tool, arguments, model}. estimate(request) accepts this prepared
request or its arguments and calls only the advertised estimate tool.
submit(job, analysis, prompt, refs) returns {id, task_id, state, raw}.
refs is a dictionary containing identity and first_frame provider references,
and video for lip_sync_dance. audio is optional. Each reference is an HTTPS
URL or upload() result. Media IDs work only with explicit *_id schema fields.
job supplies mode, duration and optional resolution/aspect_ratio/quality/seed.
analysis is accepted for interface stability. The caller owns prompt creation.
Lists preserve identity, first_frame order. Array mapping requires advertised
role/order documentation. Unclear media roles, required fields, models or
JSON Schema features raise CapabilityError instead of claiming compatibility.

get_status()['capabilities'] reports schema presence separately from structural
verification. Its standard/lip_sync_dance entries describe each mode when a
model can be resolved. A verified schema is not a successful live generation.
poll(taskid) performs one status call and returns {state, url, error, raw}.
States are running/done/error/unknown. The backend owns timing and downloading.
SubmissionUncertain means the backend MUST persist an uncertain variant and
MUST NOT resubmit automatically. It can include a task_id for reconciliation.

All public error messages are Slovak. No network requests run at import time.
Only Python's standard library is used. Authenticated live schema compatibility
requires a real account and is deliberately not asserted by this module.
"""

import base64
import copy
import hashlib
import json
import math
import mimetypes
import re
import secrets
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path


RESOURCE = "https://mcp.higgsfield.ai/mcp"
RESOURCE_METADATA = "https://mcp.higgsfield.ai/.well-known/oauth-protected-resource/mcp"
AUTH_METADATA = "https://mcp.higgsfield.ai/.well-known/oauth-authorization-server"
AUTHORIZE = "https://mcp.higgsfield.ai/oauth2/authorize"
TOKEN = "https://mcp.higgsfield.ai/oauth2/token"
REGISTER = "https://mcp.higgsfield.ai/oauth2/register"
REDIRECT_URI = "http://127.0.0.1:8765/oauth/callback"
PROTOCOL = "2025-06-18"
MAX_RESPONSE = 16 * 1024 * 1024


class MCPError(RuntimeError):
    """Transport or protocol failure. Contains no credentials or raw HTTP body."""


class AuthenticationError(MCPError):
    """Login, metadata, token refresh or credential persistence failed."""


class CapabilityError(MCPError):
    """The advertised schema cannot safely express the requested operation."""


class _UnsupportedSchema(CapabilityError):
    """An unknown schema rule cannot be treated as a failed union alternative."""


class SubmissionUncertain(MCPError):
    """A submit may have reached the provider. Never automatically resubmit."""

    def __init__(self, message, task_id=""):
        super().__init__(message)
        self.task_id = task_id
        self.uncertain = True


class _HTTPFailure(MCPError):
    def __init__(self, status):
        self.status = status
        super().__init__(f"Higgsfield vrátil HTTP {status}.")


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        # Never forward bearer credentials or signed upload bodies to redirects.
        return None


def _https(value):
    if not isinstance(value, str):
        return False
    try:
        parsed = urllib.parse.urlsplit(value)
        return (parsed.scheme == "https" and bool(parsed.hostname)
                and not parsed.username and not parsed.password
                and not any(ord(c) < 33 for c in value))
    except ValueError:
        return False


def _query_value(query, key):
    value = query.get(key, "")
    if isinstance(value, (list, tuple)):
        if len(value) != 1:
            raise AuthenticationError("OAuth odpoveď obsahuje duplicitné parametre.")
        value = value[0]
    return value if isinstance(value, str) else ""


def _resolve(schema, root, depth=0):
    if depth > 24 or not isinstance(schema, (dict, bool)):
        raise _UnsupportedSchema("Schéma má nepodporovanú štruktúru.")
    if isinstance(schema, dict) and "$ref" in schema:
        if set(schema) - {"$ref", "description", "title"}:
            raise _UnsupportedSchema("Kombinovaná referencia schémy nie je podporovaná.")
        ref = schema["$ref"]
        if not isinstance(ref, str) or not ref.startswith("#/"):
            raise _UnsupportedSchema("Externé referencie schémy nie sú podporované.")
        target = root
        try:
            for part in ref[2:].split("/"):
                target = target[part.replace("~1", "/").replace("~0", "~")]
        except (KeyError, TypeError):
            raise _UnsupportedSchema("Referencia schémy sa nedá rozlíšiť.") from None
        return _resolve(target, root, depth + 1)
    return schema


def _json_equal(left, right):
    if isinstance(left, bool) or isinstance(right, bool):
        return type(left) is type(right) and left == right
    if isinstance(left, dict) and isinstance(right, dict):
        return left.keys() == right.keys() and all(_json_equal(left[k], right[k]) for k in left)
    if isinstance(left, list) and isinstance(right, list):
        return len(left) == len(right) and all(_json_equal(a, b) for a, b in zip(left, right))
    return left == right


def _validate(value, schema, root=None, depth=0):
    """Fail-closed validator for a deliberately bounded JSON Schema subset."""
    root = schema if root is None else root
    schema = _resolve(schema, root)
    if depth > 32:
        raise _UnsupportedSchema("Schéma je príliš vnorená.")
    if schema is True:
        return
    if schema is False:
        raise CapabilityError("Schéma túto hodnotu nepovoľuje.")
    allowed = {"$schema", "$id", "$defs", "definitions", "title", "description",
               "default", "examples", "deprecated", "readOnly", "writeOnly",
               "type", "enum", "const", "properties", "required",
               "additionalProperties", "items", "minItems", "maxItems",
               "uniqueItems", "minLength", "maxLength", "minimum", "maximum",
               "exclusiveMinimum", "exclusiveMaximum", "multipleOf", "anyOf",
               "oneOf", "allOf", "format", "pattern", "minProperties", "maxProperties"}
    if set(schema) - allowed:
        raise _UnsupportedSchema("Schéma používa nepodporované validačné pravidlá.")
    for keyword in ("anyOf", "oneOf", "allOf"):
        if keyword in schema:
            matches = 0
            for option in schema[keyword]:
                try:
                    _validate(value, option, root, depth + 1)
                    matches += 1
                except _UnsupportedSchema:
                    raise
                except CapabilityError:
                    pass
            total = len(schema[keyword])
            if ((keyword == "anyOf" and not matches)
                    or (keyword == "oneOf" and matches != 1)
                    or (keyword == "allOf" and matches != total)):
                raise CapabilityError("Hodnota nespĺňa variant schémy.")
    types = schema.get("type", [])
    types = [types] if isinstance(types, str) else types
    checks = {"object": isinstance(value, dict), "array": isinstance(value, list),
              "string": isinstance(value, str), "boolean": isinstance(value, bool),
              "null": value is None, "integer": type(value) is int,
              "number": type(value) in (int, float) and math.isfinite(value)}
    if types and not any(checks.get(t, False) for t in types):
        raise CapabilityError("Typ parametra nezodpovedá schéme.")
    if "const" in schema and not _json_equal(value, schema["const"]):
        raise CapabilityError("Parameter nezodpovedá konštante schémy.")
    if "enum" in schema and not any(_json_equal(value, option) for option in schema["enum"]):
        raise CapabilityError("Hodnota nie je medzi povolenými možnosťami.")
    if isinstance(value, dict):
        props = schema.get("properties", {})
        if any(k not in value for k in schema.get("required", [])):
            raise CapabilityError("Chýba povinný parameter nástroja.")
        for key, item in value.items():
            child = props.get(key, schema.get("additionalProperties", True))
            _validate(item, child, root, depth + 1)
        if not schema.get("minProperties", 0) <= len(value) <= schema.get("maxProperties", math.inf):
            raise CapabilityError("Počet parametrov nezodpovedá schéme.")
    if isinstance(value, list):
        if not schema.get("minItems", 0) <= len(value) <= schema.get("maxItems", math.inf):
            raise CapabilityError("Počet médií nezodpovedá schéme.")
        if schema.get("uniqueItems") and any(_json_equal(v, other) for i, v in enumerate(value) for other in value[:i]):
            raise CapabilityError("Schéma vyžaduje rozdielne položky.")
        for item in value:
            _validate(item, schema.get("items", True), root, depth + 1)
    if isinstance(value, str):
        if not schema.get("minLength", 0) <= len(value) <= schema.get("maxLength", math.inf):
            raise CapabilityError("Dĺžka parametra nezodpovedá schéme.")
        if "pattern" in schema:
            # Python and ECMA regular expressions differ. Do not assert parity.
            raise _UnsupportedSchema("Regulárny výraz schémy vyžaduje overený adaptér.")
        fmt = schema.get("format")
        if fmt in ("uri", "uri-reference"):
            if not _https(value):
                raise CapabilityError("Parameter vyžaduje platnú HTTPS adresu.")
        elif fmt:
            raise _UnsupportedSchema("Formát parametra vyžaduje overený adaptér.")
    if type(value) in (int, float):
        if not math.isfinite(value):
            raise CapabilityError("Číselný parameter musí byť konečný.")
        if value < schema.get("minimum", -math.inf) or value > schema.get("maximum", math.inf):
            raise CapabilityError("Číslo je mimo povoleného rozsahu.")
        if value <= schema.get("exclusiveMinimum", -math.inf) or value >= schema.get("exclusiveMaximum", math.inf):
            raise CapabilityError("Číslo je mimo povoleného rozsahu.")
        if "multipleOf" in schema:
            divisor = schema["multipleOf"]
            if divisor <= 0 or not math.isclose(value / divisor, round(value / divisor)):
                raise CapabilityError("Číslo nespĺňa krok schémy.")


class Higgsfield:
    """Thread-serialized remote MCP client. The backend owns all job state."""

    TOOL_NAMES = {
        "upload": ("media_upload_and_confirm", "media_upload"),
        "confirm": ("media_confirm",),
        "estimate": ("estimate_video_cost",),
        "submit": ("generate_video",),
        "poll": ("jobs_get", "job_get", "jobs_status", "job_status", "jobs_wait"),
        "models_search": ("models_search",),
        "models_get": ("models_get",),
    }
    ALIASES = {
        "model": ("model", "model_id", "model_name"),
        "prompt": ("prompt",),
        "duration": ("duration", "duration_seconds"),
        "identity": ("identity_image_url", "reference_image_url", "model_image_url"),
        "first_frame": ("first_frame_url", "start_image_url", "start_frame_url"),
        "video": ("video_url", "reference_video_url", "source_video_url"),
        "audio": ("audio_url", "reference_audio_url"),
        "identity_id": ("identity_image_id", "reference_image_id"),
        "first_frame_id": ("first_frame_id", "start_image_id"),
        "video_id": ("video_id", "reference_video_id"),
        "audio_id": ("audio_id", "reference_audio_id"),
        "images": ("image_urls", "reference_image_urls", "images"),
        "task": ("job_id", "task_id", "id"),
    }

    def __init__(self, store_secret_callback=None):
        self.tokens = {}
        self.preferred_model = ""
        self._store = store_secret_callback
        self._lock = threading.RLock()
        self._opener = urllib.request.build_opener(_NoRedirect())
        self._pending = None
        self._tools = {}
        self._session = ""
        self._initialized = False
        self._version = PROTOCOL
        self._sequence = 0
        self._model = None
        self._last_error = ""
        self._capabilities = {}
        self._scopes = []

    def _persist(self):
        if self._store:
            try:
                self._store(copy.deepcopy(self.tokens))
            except Exception:
                raise AuthenticationError("Uloženie prihlasovacích údajov zlyhalo.") from None

    def load_credentials(self, credentials):
        """Restore a secret-store snapshot without doing network I/O."""
        if not isinstance(credentials, dict):
            raise AuthenticationError("Neplatný formát prihlasovacích údajov.")
        with self._lock:
            self.tokens = copy.deepcopy(credentials)
            self._reset_session()

    def _reset_session(self):
        self._session = ""
        self._initialized = False
        self._tools = {}
        self._model = None
        self._capabilities = {}

    def _request(self, url, payload=None, headers=None, method=None, rpc_id=None):
        headers = dict(headers or {})
        req = urllib.request.Request(url, data=payload, headers=headers, method=method)
        try:
            with self._opener.open(req, timeout=60) as response:
                session = response.headers.get("Mcp-Session-Id")
                if url == RESOURCE and session:
                    if len(session) > 2048 or any(ord(c) < 33 or ord(c) > 126 for c in session):
                        raise MCPError("Server vrátil neplatný identifikátor relácie.")
                    self._session = session
                if response.status in (202, 204):
                    return None
                media_type = response.headers.get("Content-Type", "").split(";")[0].strip()
                if media_type == "text/event-stream":
                    # POST streams can stay open after the response message.
                    size, lines = 0, []
                    deadline = time.monotonic() + 120
                    while time.monotonic() < deadline:
                        line = response.readline(MAX_RESPONSE + 1)
                        size += len(line)
                        if size > MAX_RESPONSE:
                            raise MCPError("Odpoveď MCP prekročila limit veľkosti.")
                        if not line or line in (b"\n", b"\r\n"):
                            if lines:
                                message = json.loads(b"\n".join(lines).decode("utf-8"))
                                if isinstance(message, dict) and message.get("id") == rpc_id:
                                    return message
                            lines = []
                            if not line:
                                break
                        elif line.startswith(b"data:"):
                            lines.append(line[5:].lstrip(b" ").rstrip(b"\r\n"))
                    raise MCPError("MCP stream nevrátil odpoveď na požiadavku.")
                raw = response.read(MAX_RESPONSE + 1)
                if len(raw) > MAX_RESPONSE:
                    raise MCPError("Odpoveď prekročila limit veľkosti.")
                return json.loads(raw.decode("utf-8")) if raw else None
        except urllib.error.HTTPError as exc:
            status = exc.code
            exc.close()
            raise _HTTPFailure(status) from None
        except (OSError, urllib.error.URLError) as exc:
            reason = getattr(exc, 'reason', exc)
            code = getattr(reason, 'winerror', None) or getattr(reason, 'errno', None)
            detail = {10061:'Spojenie bolo odmietnuté',11001:'Adresa servera sa nenašla',10060:'Vypršal čas spojenia'}.get(code,'Sieťová chyba')
            raise MCPError(f"Higgsfield – {detail} ({code or type(reason).__name__}). Skús Overiť možnosti.") from None
        except (ValueError, UnicodeError):
            raise MCPError("Higgsfield vrátil neplatnú odpoveď JSON.") from None

    def _json(self, url, data=None):
        headers = {"Accept": "application/json"}
        body = None
        if data is not None:
            headers["Content-Type"] = "application/json"
            body = json.dumps(data, allow_nan=False).encode("utf-8")
        result = self._request(url, body, headers, "POST" if body is not None else "GET")
        if not isinstance(result, dict):
            raise MCPError("Server nevrátil objekt JSON.")
        return result

    def _metadata(self):
        resource = self._json(RESOURCE_METADATA)
        if resource.get("resource") != RESOURCE:
            raise AuthenticationError("OAuth metadáta nepatria prostriedku Higgsfield MCP.")
        issuers = resource.get("authorization_servers", [])
        if not isinstance(issuers, list) or not any(
                i in ("https://higgsfield.ai/_clerk", "https://mcp.higgsfield.ai") for i in issuers):
            raise AuthenticationError("OAuth autorizačný server nie je overený.")
        metadata = self._json(AUTH_METADATA)
        for name, expected in (("authorization_endpoint", AUTHORIZE),
                               ("token_endpoint", TOKEN), ("registration_endpoint", REGISTER)):
            if metadata.get(name) != expected:
                raise AuthenticationError("OAuth endpoint sa nezhoduje s oficiálnym Higgsfield endpointom.")
        if "S256" not in metadata.get("code_challenge_methods_supported", []):
            raise AuthenticationError("OAuth server nepotvrdil podporu PKCE S256.")
        if metadata.get("issuer") not in issuers + ["https://mcp.higgsfield.ai"]:
            raise AuthenticationError("OAuth issuer sa nezhoduje s metadátami.")
        scopes = resource.get("scopes_supported", [])
        if not isinstance(scopes, list) or any(not isinstance(s, str) or not s or " " in s for s in scopes):
            raise AuthenticationError("OAuth prostriedok vrátil neplatné scopes.")
        self._scopes = list(scopes)
        return metadata

    def start_login(self):
        """Discover metadata, register a public PKCE client and return login URL."""
        with self._lock:
            metadata = self._metadata()
            if not self.tokens.get("client_id"):
                client = self._json(REGISTER, {
                    "client_name": "ReelStudio", "redirect_uris": [REDIRECT_URI],
                    "grant_types": ["authorization_code", "refresh_token"],
                    "response_types": ["code"], "token_endpoint_auth_method": "none"})
                if not isinstance(client.get("client_id"), str) or not client["client_id"]:
                    raise AuthenticationError("Registrácia nevrátila client_id.")
                if client.get("token_endpoint_auth_method", "none") != "none":
                    raise AuthenticationError("Server nevrátil verejného PKCE klienta.")
                self.tokens["client_id"] = client["client_id"]
                self._persist()
            verifier = secrets.token_urlsafe(64)
            state = secrets.token_urlsafe(32)
            self._pending = {"state": state, "verifier": verifier,
                             "expires": time.monotonic() + 600}
            challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode("ascii")).digest()).rstrip(b"=").decode("ascii")
            params = {"response_type": "code", "client_id": self.tokens["client_id"],
                      "redirect_uri": REDIRECT_URI, "state": state,
                      "code_challenge": challenge, "code_challenge_method": "S256",
                      "resource": RESOURCE}
            # Use advertised MCP access scopes only. Never invent provider scopes.
            scopes = metadata.get("scopes_supported", [])
            selected = list(self._scopes)
            for scope in ("mcp", "offline_access"):
                if scope in scopes and scope not in selected:
                    selected.append(scope)
            if selected:
                params["scope"] = " ".join(selected)
            return AUTHORIZE + "?" + urllib.parse.urlencode(params)

    def _token_request(self, data):
        result = self._request(TOKEN, urllib.parse.urlencode(data).encode("ascii"),
                               {"Content-Type": "application/x-www-form-urlencoded",
                                "Accept": "application/json"}, "POST")
        if not isinstance(result, dict) or not isinstance(result.get("access_token"), str) or not result["access_token"]:
            raise AuthenticationError("OAuth nevrátil platný prístupový token.")
        if str(result.get("token_type", "")).lower() != "bearer":
            raise AuthenticationError("OAuth vrátil nepodporovaný typ tokenu.")
        updated = dict(self.tokens)
        updated["access_token"] = result["access_token"]
        updated.pop("expires_at", None)
        if "expires_in" in result:
            try:
                ttl = float(result["expires_in"])
                if not math.isfinite(ttl) or ttl <= 0:
                    raise ValueError()
            except (TypeError, ValueError):
                raise AuthenticationError("OAuth vrátil neplatnú platnosť tokenu.") from None
            updated["expires_at"] = time.time() + ttl
        if "refresh_token" in result:
            if not isinstance(result["refresh_token"], str) or not result["refresh_token"]:
                raise AuthenticationError("OAuth vrátil neplatný obnovovací token.")
            updated["refresh_token"] = result["refresh_token"]
        if isinstance(result.get("scope"), str):
            updated["scope"] = result["scope"]
        self.tokens = updated
        self._persist()

    def finish_login(self, query):
        """Consume a single-use callback state and persist the resulting tokens."""
        with self._lock:
            pending = self._pending
            state = _query_value(query, "state")
            if (not pending or time.monotonic() > pending["expires"]
                    or not secrets.compare_digest(state, pending["state"])):
                raise AuthenticationError("OAuth stav je neplatný alebo vypršal.")
            self._pending = None
            if _query_value(query, "error"):
                raise AuthenticationError("Prihlásenie do Higgsfield bolo odmietnuté.")
            code = _query_value(query, "code")
            if not code:
                raise AuthenticationError("OAuth callback neobsahuje autorizačný kód.")
            # A new account must never inherit a previous account's refresh token.
            self.tokens = {"client_id": self.tokens["client_id"]}
            self._reset_session()
            self._persist()
            self._token_request({"grant_type": "authorization_code", "code": code,
                                 "redirect_uri": REDIRECT_URI,
                                 "client_id": self.tokens["client_id"],
                                 "code_verifier": pending["verifier"], "resource": RESOURCE})
            return self.get_status()

    def refresh(self):
        """Refresh once and persist rotated credentials. Never retry token exchange."""
        with self._lock:
            if not self.tokens.get("refresh_token") or not self.tokens.get("client_id"):
                raise AuthenticationError("Prihláste sa znova do Higgsfield.")
            self._token_request({"grant_type": "refresh_token",
                                 "refresh_token": self.tokens["refresh_token"],
                                 "client_id": self.tokens["client_id"], "resource": RESOURCE})

    def disconnect(self):
        """Clear local account, pending login and MCP session. No revocation claim."""
        with self._lock:
            self.tokens = {}
            self._pending = None
            self._last_error = ""
            self._reset_session()
            self._persist()
            return self.get_status()

    def _access_token(self):
        if not self.tokens.get("access_token"):
            raise AuthenticationError("Najprv pripojte účet Higgsfield.")
        try:
            expiry = float(self.tokens["expires_at"]) if "expires_at" in self.tokens else None
            if expiry is not None and not math.isfinite(expiry):
                raise ValueError()
            expired = expiry is not None and expiry <= time.time() + 60
        except (TypeError, ValueError):
            raise AuthenticationError("Uložená platnosť tokenu je neplatná.") from None
        if expired:
            self.refresh()
        token = self.tokens["access_token"]
        if not isinstance(token, str) or any(ord(c) < 33 or ord(c) > 126 for c in token):
            raise AuthenticationError("Uložený token má neplatný formát.")
        return token

    def _rpc(self, method, params=None, notification=False):
        self._sequence += 1
        ident = self._sequence
        payload = {"jsonrpc": "2.0", "method": method}
        if not notification:
            payload["id"] = ident
        if params is not None:
            payload["params"] = params
        body = json.dumps(payload, allow_nan=False).encode("utf-8")
        for attempt in range(2):
            headers = {"Authorization": "Bearer " + self._access_token(),
                       "Content-Type": "application/json",
                       "Accept": "application/json, text/event-stream"}
            if self._initialized:
                headers["MCP-Protocol-Version"] = self._version
            if self._session:
                headers["Mcp-Session-Id"] = self._session
            try:
                response = self._request(RESOURCE, body, headers, "POST", ident)
                break
            except _HTTPFailure as exc:
                # A definite authentication rejection is the sole replay case.
                if exc.status == 401 and attempt == 0 and self.tokens.get("refresh_token"):
                    self.refresh()
                    continue
                raise
        if notification:
            return None
        if (not isinstance(response, dict) or response.get("jsonrpc") != "2.0"
                or response.get("id") != ident):
            raise MCPError("MCP vrátil neplatnú alebo chýbajúcu odpoveď.")
        if "error" in response:
            raise MCPError("MCP odmietol požiadavku. Skontrolujte aktuálne schémy nástrojov.")
        if "result" not in response:
            raise MCPError("MCP odpoveď neobsahuje výsledok.")
        return response["result"]

    def _initialize(self):
        if self._initialized:
            return
        self._session = ""
        result = self._rpc("initialize", {"protocolVersion": PROTOCOL,
                           "capabilities": {}, "clientInfo": {"name": "ReelStudio", "version": "2.0"}})
        if not isinstance(result, dict) or result.get("protocolVersion") not in ("2025-03-26", PROTOCOL):
            raise MCPError("Server používa nepodporovanú verziu protokolu MCP.")
        self._version = result["protocolVersion"]
        self._initialized = True
        try:
            self._rpc("notifications/initialized", notification=True)
        except MCPError:
            self._initialized = False
            raise

    def list_tools(self, refresh=False):
        """Return deep copies of actual schemas, following all cursor pages."""
        with self._lock:
            self._initialize()
            if self._tools and not refresh:
                return copy.deepcopy(list(self._tools.values()))
            tools, seen, cursor = {}, set(), None
            for _ in range(100):
                result = self._rpc("tools/list", {"cursor": cursor} if cursor else {})
                if not isinstance(result, dict) or not isinstance(result.get("tools"), list):
                    raise MCPError("tools/list nevrátil zoznam nástrojov.")
                for tool in result["tools"]:
                    if (not isinstance(tool, dict) or not isinstance(tool.get("name"), str)
                            or not isinstance(tool.get("inputSchema"), dict) or tool["name"] in tools):
                        raise MCPError("tools/list obsahuje neplatnú alebo duplicitnú schému.")
                    tools[tool["name"]] = tool
                cursor = result.get("nextCursor")
                if cursor is None:
                    break
                if not isinstance(cursor, str) or not cursor or cursor in seen:
                    raise MCPError("tools/list obsahuje neplatné stránkovanie.")
                seen.add(cursor)
            else:
                raise MCPError("tools/list prekročil limit stránkovania.")
            self._tools = tools
            self._model = None
            self._capabilities = {}
            return copy.deepcopy(list(tools.values()))

    def call_tool(self, name, args):
        """Validate and explicitly call a tool. No retry on uncertain completion."""
        with self._lock:
            self.list_tools()
            if name not in self._tools:
                raise CapabilityError("Požadovaný nástroj nie je dostupný.")
            _validate(args, self._tools[name]["inputSchema"])
            result = self._rpc("tools/call", {"name": name, "arguments": args})
            if not isinstance(result, dict):
                raise MCPError("Nástroj nevrátil platný výsledok MCP.")
            if result.get("isError"):
                raise MCPError("Nástroj Higgsfield oznámil chybu. Podrobnosti overte v účte poskytovateľa.")
            output_schema = self._tools[name].get("outputSchema")
            if output_schema is not None:
                if not isinstance(output_schema, dict):
                    raise CapabilityError("Výstupná schéma nástroja nie je podporovaná.")
                _validate(self._data(result), output_schema)
            return result

    @staticmethod
    def _data(result):
        if isinstance(result.get("structuredContent"), dict):
            return result["structuredContent"]
        content = result.get("content", [])
        texts = [v.get("text", "") for v in content if isinstance(v, dict) and v.get("type") == "text"]
        if len(texts) == 1:
            try:
                parsed = json.loads(texts[0])
                if isinstance(parsed, (dict, list)):
                    return parsed
            except (ValueError, TypeError):
                pass
        raise CapabilityError("Výsledok nástroja nemá jednoznačnú štruktúru JSON.")

    def _tool(self, capability):
        self.list_tools()
        for name in self.TOOL_NAMES[capability]:
            if name in self._tools:
                return self._tools[name]
        raise CapabilityError(f"Higgsfield neposkytuje podporovaný nástroj pre {capability}.")

    @staticmethod
    def _props(tool):
        schema = tool["inputSchema"]
        if schema.get("type") != "object" or not isinstance(schema.get("properties"), dict):
            raise CapabilityError("Nástroj nemá podporovanú objektovú schému parametrov.")
        if any(k in schema for k in ("$ref", "anyOf", "oneOf", "allOf")):
            raise CapabilityError("Kombinovaná vstupná schéma vyžaduje osobitný adaptér.")
        return schema["properties"]

    def _field(self, tool, semantic, required=False):
        props = self._props(tool)
        fields = [n for n in self.ALIASES.get(semantic, (semantic,)) if n in props]
        if len(fields) > 1:
            raise CapabilityError(f"Schéma nejednoznačne mapuje parameter {semantic}.")
        if not fields and required:
            raise CapabilityError(f"Schéma nedokáže vyjadriť parameter {semantic}.")
        if fields and fields[0] in ("reference_image_url", "reference_image_id"):
            schema = _resolve(props[fields[0]], tool["inputSchema"])
            description = schema.get("description", "") if isinstance(schema, dict) else ""
            if not re.search(r"identity|character|person|face", description, re.I):
                raise CapabilityError("Schéma nepotvrdzuje použitie referencie ako identity postavy.")
        return fields[0] if fields else None

    def _arguments(self, tool, values):
        args = {}
        for semantic, value in values.items():
            if value is None:
                continue
            field = self._field(tool, semantic, required=True)
            args[field] = value
        _validate(args, tool["inputSchema"])
        return args

    def _enum_models(self):
        tool = self._tool("submit")
        field = self._field(tool, "model", True)
        schema = _resolve(self._props(tool)[field], tool["inputSchema"])
        values = schema.get("enum", []) if isinstance(schema, dict) else []
        return [{"id": v, "name": v, "raw": {"source": "inputSchema.enum"}}
                for v in values if isinstance(v, str) and re.search(r"seedance", v, re.I)]

    def seedance_model(self):
        """Resolve an actual unique Seedance ID. Uses read-only model tools only."""
        with self._lock:
            if self._model and (not self.preferred_model or self._model["id"] == self.preferred_model):
                return copy.deepcopy(self._model)
            candidates = self._enum_models()
            if not candidates:
                tool = self._tool("models_search")
                props = self._props(tool)
                fields = [n for n in ("query", "search", "search_query") if n in props]
                if len(fields) != 1:
                    raise CapabilityError("Vyhľadávanie modelov nemá jednoznačný textový parameter.")
                args = {fields[0]: "Seedance"}
                _validate(args, tool["inputSchema"])
                data = self._data(self.call_tool(tool["name"], args))
                entries = data if isinstance(data, list) else data.get("models", data.get("results"))
                if not isinstance(entries, list):
                    raise CapabilityError("Katalóg modelov nemá podporovanú štruktúru.")
                # Paginated/truncated discovery cannot prove a unique selection.
                if isinstance(data, dict) and any(data.get(k) for k in ("nextCursor", "next_cursor", "has_more")):
                    raise CapabilityError("Katalóg modelov je neúplný. Vyžaduje presný výber modelu.")
                for entry in entries:
                    if not isinstance(entry, dict):
                        continue
                    model_id = entry.get("id", entry.get("model_id"))
                    name = entry.get("name", entry.get("display_name", model_id))
                    if (isinstance(model_id, str) and isinstance(name, str)
                            and re.search(r"seedance", model_id + " " + name, re.I)
                            and entry.get("available") is not False and entry.get("supported") is not False):
                        candidates.append({"id": model_id, "name": name, "raw": entry})
            candidates = list({m["id"]: m for m in candidates}.values())
            if self.preferred_model:
                candidates = [m for m in candidates if m["id"] == self.preferred_model]
            if len(candidates) != 1:
                raise CapabilityError("Seedance model nie je jednoznačne potvrdený. Vyžaduje presný podporovaný model.")
            self._model = candidates[0]
            return copy.deepcopy(self._model)

    @staticmethod
    def _ref(value, kind="url"):
        if isinstance(value, dict):
            value = value.get(kind)
        if kind == "url":
            if not _https(value):
                raise CapabilityError("Médium nemá potvrdenú HTTPS adresu poskytovateľa.")
        elif not isinstance(value, str) or not value:
            raise CapabilityError("Médium nemá potvrdený identifikátor poskytovateľa.")
        return value

    def _generation_arguments(self, tool, job, prompt, refs, model):
        if not isinstance(job, dict) or not isinstance(refs, dict) or not isinstance(prompt, str) or not prompt.strip():
            raise CapabilityError("Chýbajú vstupy pre generovanie videa.")
        mode = job.get("mode", "standard")
        if mode not in ("standard", "lip_sync_dance"):
            raise CapabilityError("Nepodporovaný režim videa.")
        if not refs.get("identity") or not refs.get("first_frame"):
            raise CapabilityError("Vyžaduje sa identita aj potvrdený vygenerovaný prvý záber.")
        values = {"model": model["id"], "prompt": prompt}
        for key in ("duration", "resolution", "aspect_ratio", "quality", "seed"):
            if job.get(key) is not None:
                values[key] = job[key]
        separate = all(self._field(tool, r) or self._field(tool, r + "_id") for r in ("identity", "first_frame"))
        if separate:
            for role in ("identity", "first_frame"):
                kind = "url" if self._field(tool, role) else "id"
                values[role if kind == "url" else role + "_id"] = self._ref(refs[role], kind)
        else:
            field = self._field(tool, "images", True)
            schema = self._props(tool)[field]
            description = (tool.get("description", "") + " " + schema.get("description", "")).lower()
            # Order is meaningful to ReelStudio prompts. It must be documented.
            identity_first = re.search(r"(?:image\s*1|first\s+image).{0,100}identity", description)
            frame_second = re.search(r"(?:image\s*2|second\s+image).{0,100}(?:first.frame|start.frame)", description)
            if not identity_first or not frame_second:
                raise CapabilityError("Schéma nepotvrdzuje poradie identity a prvého záberu.")
            values["images"] = [self._ref(refs[r]) for r in ("identity", "first_frame")]
        if mode == "lip_sync_dance":
            if not refs.get("video"):
                raise CapabilityError("Režim lip_sync_dance vyžaduje pôvodné video.")
            for role in ("video", "audio"):
                if refs.get(role):
                    kind = "url" if self._field(tool, role) else "id"
                    values[role if kind == "url" else role + "_id"] = self._ref(refs[role], kind)
        # Original video/audio are deliberately never mapped in standard mode.
        if self._field(tool, "mode"):
            values["mode"] = mode
        return self._arguments(tool, values)

    def prepare(self, job, analysis, prompt, refs):
        """Return a validated submit plan without creating a provider video job."""
        with self._lock:
            model = self.seedance_model()
            tool = self._tool("submit")
            args = self._generation_arguments(tool, job, prompt, refs, model)
            return {"tool": tool["name"], "arguments": args, "model": model}

    def estimate(self, request):
        """Explicitly estimate a prepared request using the actual estimate schema."""
        with self._lock:
            if not isinstance(request, dict):
                raise CapabilityError("Odhad vyžaduje pripravený objekt parametrov.")
            source = request.get("arguments", request)
            if not isinstance(source, dict):
                raise CapabilityError("Odhad nemá platné parametre.")
            tool = self._tool("estimate")
            # Only identically named advertised fields are portable between tools.
            props = self._props(tool)
            args = {k: v for k, v in source.items() if k in props}
            model_field = self._field(tool, "model", True)
            submit = self._tool("submit")
            source_model = self._field(submit, "model", True)
            if source_model not in source:
                raise CapabilityError("Odhad nemá potvrdený model.")
            args[model_field] = source[source_model]
            # Never discard fields that may change the cost except the text prompt.
            if set(source) - set(props) - {source_model, "prompt"}:
                raise CapabilityError("Schémy odhadu a generovania sa nedajú bezpečne zosúladiť.")
            _validate(args, tool["inputSchema"])
            return self._data(self.call_tool(tool["name"], args))

    def submit(self, job, analysis, prompt, refs):
        """Submit exactly once. Ambiguous completion raises SubmissionUncertain."""
        with self._lock:
            plan = self.prepare(job, analysis, prompt, refs)
            # Preflight authentication before entering the uncertain-submit region.
            self._access_token()
            try:
                data = self._data(self.call_tool(plan["tool"], plan["arguments"]))
            except _HTTPFailure as exc:
                if exc.status in (400, 401, 403, 404, 405, 413, 415, 422, 429):
                    raise
                raise SubmissionUncertain("Výsledok odoslania je neistý. Automatické opakovanie je zablokované.") from None
            except Exception:
                raise SubmissionUncertain("Výsledok odoslania je neistý. Automatické opakovanie je zablokované.") from None
            output = self._tools[plan["tool"]].get("outputSchema", {})
            id_schema = output.get("properties", {}).get("id", {}) if isinstance(output, dict) else {}
            description = id_schema.get("description", "") if isinstance(id_schema, dict) else ""
            root_id_is_task = isinstance(description, str) and bool(re.search(r"job|task|generation", description, re.I))
            task_id = self._task_id(data, allow_root_id=root_id_is_task)
            if not task_id:
                raise SubmissionUncertain("Generovanie nevrátilo jednoznačné ID úlohy. Neodosielajte ho znova.")
            return {"id": task_id, "task_id": task_id, "job_id": task_id, "state": "running", "raw": data}

    @staticmethod
    def _task_id(data, allow_root_id=False):
        if not isinstance(data, dict):
            return ""
        ids = []
        for container in (data, data.get("job"), data.get("task")):
            if isinstance(container, dict):
                keys = ("job_id", "task_id", "id") if container is not data or allow_root_id else ("job_id", "task_id")
                ids.extend(str(container[k]) for k in keys
                           if isinstance(container.get(k), (str, int)) and not isinstance(container[k], bool) and str(container[k]))
        return ids[0] if ids and len(set(ids)) == 1 else ""

    def poll(self, taskid):
        """Read one task status. Unknown response shapes never become success."""
        with self._lock:
            if not isinstance(taskid, str) or not taskid:
                raise CapabilityError("Chýba identifikátor úlohy.")
            tool = self._tool("poll")
            args = self._arguments(tool, {"task": taskid})
            data = self._data(self.call_tool(tool["name"], args))
            if not isinstance(data, dict):
                raise CapabilityError("Stav úlohy nemá podporovanú štruktúru.")
            record = data.get("job", data.get("task", data))
            if not isinstance(record, dict):
                raise CapabilityError("Stav úlohy nemá podporovanú štruktúru.")
            returned_id = self._task_id(record, allow_root_id=True)
            if not returned_id and any(k in record for k in ("job_id", "task_id", "id")):
                raise CapabilityError("Server vrátil neplatné alebo rozporné ID úlohy.")
            if returned_id and returned_id != taskid:
                raise CapabilityError("Server vrátil stav inej úlohy.")
            status = str(record.get("status", record.get("state", ""))).lower()
            groups = {"done": {"completed", "complete", "succeeded", "success", "done"},
                      "error": {"failed", "error", "cancelled", "canceled", "rejected"},
                      "running": {"queued", "pending", "running", "processing", "in_progress", "submitted"}}
            state = next((s for s, values in groups.items() if status in values), "unknown")
            urls = []
            for container in (record, record.get("output"), record.get("result")):
                if isinstance(container, dict):
                    for key in ("video_url", "output_url"):
                        if _https(container.get(key)):
                            urls.append(container[key])
            urls = list(dict.fromkeys(urls))
            if state == "done" and len(urls) != 1:
                raise CapabilityError("Hotová úloha nemá jednoznačnú HTTPS adresu videa.")
            return {"state": state, "url": urls[0] if len(urls) == 1 else "",
                    "error": "Poskytovateľ oznámil zlyhanie úlohy." if state == "error" else "",
                    "raw": data}

    @staticmethod
    def _provider_ref(data):
        if not isinstance(data, dict):
            raise CapabilityError("Upload nevrátil objekt média.")
        record = data.get("media", data)
        if not isinstance(record, dict):
            raise CapabilityError("Upload nevrátil objekt média.")
        ref = {"raw": data}
        for key in ("url", "media_url", "public_url", "download_url"):
            if _https(record.get(key)):
                ref["url"] = record[key]
                break
        for key in ("media_id", "id"):
            if isinstance(record.get(key), str) and record[key]:
                ref["id"] = record[key]
                break
        if len(ref) == 1:
            raise CapabilityError("Upload nevrátil potvrdenú adresu ani ID média.")
        return ref

    def _upload_plan(self, tool, name, mime, size, encoded=None):
        props = self._props(tool)
        aliases = {"filename": ("filename", "file_name"),
                   "content_type": ("content_type", "mime_type"),
                   "file_size": ("file_size", "size_bytes", "file_size_bytes"),
                   "base64": ("base64", "base64_data", "file_base64", "content_base64")}
        args = {}
        for semantic, value in (("filename", name), ("content_type", mime),
                                ("file_size", size), ("base64", encoded)):
            fields = [k for k in aliases[semantic] if k in props]
            if len(fields) > 1:
                raise CapabilityError("Upload má nejednoznačné parametre.")
            if fields and value is not None:
                args[fields[0]] = value
        if encoded is not None and not any(k in args for k in aliases["base64"]):
            raise CapabilityError("Upload nepotvrdzuje podporu base64 obsahu.")
        _validate(args, tool["inputSchema"])
        return args

    def _upload_capability(self):
        """Validate a byte-transfer plan without sending any media or tool call."""
        inline = self._tools.get("media_upload_and_confirm")
        if inline:
            props = self._props(inline)
            if any(k in props for k in ("base64", "base64_data", "file_base64", "content_base64")):
                self._upload_plan(inline, "schema-probe.png", "image/png", 3, "YWJj")
                return inline
        ticket = self._tools.get("media_upload")
        if not ticket:
            raise CapabilityError("Chýba schéma pre prenos obsahu média.")
        self._upload_plan(ticket, "schema-probe.png", "image/png", 3)
        # A filename-only tool does not prove that it returns an upload ticket.
        output = ticket.get("outputSchema")
        if not isinstance(output, dict):
            raise CapabilityError("Schéma uploadu nepotvrdzuje podpísaný PUT ticket.")
        props = output.get("properties", {})
        if not any(k in props for k in ("upload_url", "presigned_url")):
            raise CapabilityError("Schéma uploadu neobsahuje podpísanú adresu.")
        method = props.get("method", props.get("upload_method", {}))
        if not isinstance(method, dict) or not (method.get("const") == "PUT" or method.get("enum") == ["PUT"]):
            raise CapabilityError("Schéma uploadu nepotvrdzuje metódu PUT.")
        confirm = self._tool("confirm")
        confirm_args = {}
        for key in self._props(confirm):
            if key in ("media_id", "upload_id", "id") and key in props:
                confirm_args[key] = "schema-probe"
        _validate(confirm_args, confirm["inputSchema"])
        if not confirm_args:
            raise CapabilityError("Schéma nepotvrdzuje väzbu uploadu a potvrdenia média.")
        return ticket

    def upload(self, path):
        """Upload local bytes using explicit inline or signed PUT schemas only."""
        with self._lock:
            source = Path(path)
            if not source.is_file():
                raise CapabilityError("Súbor na upload neexistuje.")
            size = source.stat().st_size
            mime = mimetypes.guess_type(source.name)[0] or "application/octet-stream"
            if size <= 0:
                raise CapabilityError("Prázdny súbor sa nedá nahrať.")
            self.list_tools()
            inline = self._tools.get("media_upload_and_confirm")
            if inline and any(k in self._props(inline) for k in ("base64", "base64_data", "file_base64", "content_base64")):
                if size > 32 * 1024 * 1024:
                    raise CapabilityError("Súbor prekračuje lokálny bezpečnostný limit base64 uploadu 32 MB.")
                encoded = base64.b64encode(source.read_bytes()).decode("ascii")
                args = self._upload_plan(inline, source.name, mime, size, encoded)
                return self._provider_ref(self._data(self.call_tool(inline["name"], args)))
            ticket_tool = self._tools.get("media_upload")
            if not ticket_tool:
                raise CapabilityError("Chýba podporovaný upload obsahu alebo podpísaný PUT upload.")
            confirm = self._tool("confirm")
            args = self._upload_plan(ticket_tool, source.name, mime, size)
            ticket = self._data(self.call_tool(ticket_tool["name"], args))
            if not isinstance(ticket, dict):
                raise CapabilityError("Upload nevrátil podpísanú požiadavku.")
            url = ticket.get("upload_url", ticket.get("presigned_url"))
            method = ticket.get("method", ticket.get("upload_method"))
            # Never infer PUT from an arbitrary URL.
            if not _https(url) or str(method).upper() != "PUT":
                raise CapabilityError("Upload nepotvrdil podpísanú HTTPS PUT požiadavku.")
            headers = ticket.get("headers", ticket.get("upload_headers", {}))
            if not isinstance(headers, dict) or any(
                    not isinstance(k, str) or not isinstance(v, str)
                    or "\r" in k + v or "\n" in k + v
                    or k.lower() in ("authorization", "cookie", "host", "proxy-authorization", "content-length", "transfer-encoding")
                    for k, v in headers.items()):
                raise CapabilityError("Upload vrátil nepodporované hlavičky.")
            confirm_args = {}
            for key in self._props(confirm):
                if key in ("media_id", "upload_id", "id", "filename", "file_name", "content_type", "mime_type", "file_size", "size_bytes", "file_size_bytes"):
                    if key in ticket:
                        confirm_args[key] = ticket[key]
                    elif key in args:
                        confirm_args[key] = args[key]
            _validate(confirm_args, confirm["inputSchema"])
            # A file object gives urllib a streaming body. Supplying Content-Length
            # avoids chunked encoding, which signed object stores often reject.
            headers = dict(headers)
            headers["Content-Length"] = str(size)
            req = urllib.request.Request(url, headers=headers, method="PUT")
            try:
                with source.open("rb") as stream:
                    req.data = stream
                    with self._opener.open(req, timeout=180) as response:
                        if response.status not in (200, 201, 204):
                            raise MCPError("Prenos média nebol potvrdený.")
            except urllib.error.HTTPError as exc:
                status = exc.code
                exc.close()
                raise MCPError(f"Prenos média zlyhal s HTTP {status}.") from None
            except (OSError, urllib.error.URLError):
                raise MCPError("Prenos média zlyhal. Generovanie nebolo spustené.") from None
            return self._provider_ref(self._data(self.call_tool(confirm["name"], confirm_args)))

    def _detect(self):
        capabilities = {}
        for operation in ("upload", "estimate", "submit", "poll", "models_search", "models_get"):
            try:
                tool = self._upload_capability() if operation == "upload" else self._tool(operation)
                self._props(tool)
                reason = "Schéma je dostupná. Parametre vyžadujú kontrolu pred volaním."
                if operation == "poll":
                    self._arguments(tool, {"task": "schema-probe"})
                elif operation in ("submit", "estimate"):
                    self._field(tool, "model", True)
                    if operation == "submit":
                        self._field(tool, "prompt", True)
                verified = operation in ("upload", "poll")
                capabilities[operation] = {"available": True, "tool": tool["name"],
                                           "verified": verified, "reason": reason}
            except CapabilityError as exc:
                capabilities[operation] = {"available": False, "verified": False, "reason": str(exc)}
        return capabilities

    def probe(self):
        """Read tools, schemas and model catalog. Never upload, estimate or submit."""
        with self._lock:
            try:
                # An expired server-side session must not require account removal.
                # Reinitialize only at this explicit read-only boundary.
                self._reset_session()
                self.list_tools(refresh=True)
                self._capabilities = self._detect()
                # Model search is read-only. Actual video parameters are still
                # checked again for every concrete request in prepare().
                self.seedance_model()
                sample_refs = {"identity": {"url": "https://example.invalid/identity.png", "id": "identity"},
                               "first_frame": {"url": "https://example.invalid/frame.png", "id": "frame"},
                               "video": {"url": "https://example.invalid/source.mp4", "id": "video"}}
                mode_args = {}
                for mode in ("standard", "lip_sync_dance"):
                    try:
                        mode_args[mode] = self._generation_arguments(self._tool("submit"), {"mode": mode},
                                                                     "schema probe", sample_refs, self._model)
                        self._capabilities[mode] = {"available": True, "verified": True,
                                                    "reason": "Mapovanie médií zodpovedá schéme. Živé generovanie nebolo testované."}
                    except CapabilityError as exc:
                        self._capabilities[mode] = {"available": False, "verified": False, "reason": str(exc)}
                if "standard" not in mode_args:
                    raise CapabilityError(self._capabilities["standard"]["reason"])
                args = mode_args["standard"]
                for key in ("upload", "estimate", "poll"):
                    if not self._capabilities[key]["available"]:
                        raise CapabilityError(self._capabilities[key]["reason"])
                estimate = self._tool("estimate")
                estimate_props = self._props(estimate)
                if set(args) - set(estimate_props) - {"prompt"}:
                    raise CapabilityError("Schéma odhadu nepotvrdzuje všetky parametre generovania.")
                estimate_args = {k: v for k, v in args.items() if k in estimate_props}
                _validate(estimate_args, estimate["inputSchema"])
                self._last_error = ""
                self._capabilities["submit"]["verified"] = True
                self._capabilities["estimate"]["verified"] = True
            except MCPError as exc:
                self._last_error = str(exc)
            return self.get_status()

    def get_status(self):
        """Return secret-free, local diagnostics compatible with /api/state."""
        with self._lock:
            connected = bool(self.tokens.get("access_token"))
            ready = bool(connected and self._capabilities.get("submit", {}).get("verified") and not self._last_error)
            reason = self._last_error
            if not reason:
                reason = ("Schémy sú pripravené. Každá požiadavka sa overí pred odoslaním."
                          if ready else "Najprv overte schémy nástrojov." if connected else "Účet Higgsfield nie je pripojený.")
            return {"connected": connected, "account": "Higgsfield" if connected else "",
                    "ready": ready, "reason": reason, "tools_count": len(self._tools),
                    "tools": sorted(self._tools), "capabilities": copy.deepcopy(self._capabilities),
                    "last_error": self._last_error, "model": self._model["id"] if self._model else ""}
