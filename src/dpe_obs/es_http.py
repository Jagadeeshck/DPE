"""HTTP adapters for the Elasticsearch-direct backend: ``HttpElasticsearch`` (``ElasticsearchAdmin`` and the
gateway's ``SearchClient``) and ``HttpKibana`` (``KibanaSetupApi``).

Each protocol method maps to one fixed API call; there is no generic request method that a caller could point at
another path. The API key comes from the environment variable named by ``DPE_ELASTICSEARCH_API_KEY_ENV`` (a name,
never a value) and is sent only over https. Plain http is accepted only when ``DPE_DEV_MODE=true``. Redirects are
not followed, so the key never goes to another host. Error text never includes the response body.
``DPE_ELASTICSEARCH_CA_BUNDLE`` names a PEM file that is added as the trust anchor for the stack's own CA (bundled
mode); certificate checks are never turned off. ``DPE_ELASTICSEARCH_API_KEY_FILE`` names a file that holds the key
when the environment variable is empty (compose and VM installs mount it as a secret file).
"""
from __future__ import annotations
import json
import os
import ssl
import time
import urllib.error
import urllib.request
from typing import Any, Callable, Mapping
from urllib.parse import quote
from dpe_obs.license import LicenseStatus, parse_license
from dpe_obs.version import VersionStatus, detect_versions
ES_URL_ENV = "DPE_ELASTICSEARCH_URL"
KIBANA_URL_ENV = "DPE_KIBANA_URL"
KEY_ENV_ENV = "DPE_ELASTICSEARCH_API_KEY_ENV"
KEY_FILE_ENV = "DPE_ELASTICSEARCH_API_KEY_FILE"
CA_BUNDLE_ENV = "DPE_ELASTICSEARCH_CA_BUNDLE"
DEFAULT_TIMEOUT_SECONDS = 3.0
MAX_RESPONSE_BYTES = 1_000_000
VERSION_CACHE_SECONDS = 30.0
LICENSE_CACHE_SECONDS = 30.0
class ObservabilityHttpError(RuntimeError):
    """A failed Elasticsearch or Kibana call. Carries the status code only, never the response body."""
    def __init__(self, method: str, status: int) -> None:
        super().__init__(f"{method} failed with HTTP status {status}")
        self.status = status
class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args: Any, **kwargs: Any) -> None:
        return None
_OPENER = urllib.request.build_opener(_NoRedirect())
def _opener_for(environ: Mapping[str, str]) -> Any:
    """The module opener, or one that trusts the CA bundle named by ``DPE_ELASTICSEARCH_CA_BUNDLE``."""
    bundle = environ.get(CA_BUNDLE_ENV, "").strip()
    if not bundle:
        return _OPENER
    context = ssl.create_default_context(cafile=bundle)
    return urllib.request.build_opener(_NoRedirect(), urllib.request.HTTPSHandler(context=context))


def api_key(environ: Mapping[str, str]) -> str | None:
    """The API key: the variable named by ``DPE_ELASTICSEARCH_API_KEY_ENV`` if set, else the first line of the file
    named by ``DPE_ELASTICSEARCH_API_KEY_FILE``. An unreadable file gives ``None``. The value is never logged."""
    key_env = environ.get(KEY_ENV_ENV, "").strip()
    if key_env and environ.get(key_env):
        return environ[key_env]
    path = environ.get(KEY_FILE_ENV, "").strip()
    if not path:
        return None
    try:
        with open(path, encoding="utf-8") as handle:
            return handle.read(4096).strip() or None
    except OSError:
        return None


def _dev_mode(environ: Mapping[str, str]) -> bool:
    return environ.get("DPE_DEV_MODE", "false").strip().lower() == "true"
def configured_url(url_env: str, environ: Mapping[str, str] | None = None) -> str | None:
    """The base URL named by ``url_env``. Must be https unless ``DPE_DEV_MODE=true``; otherwise ``None``."""
    env = environ if environ is not None else os.environ
    url = env.get(url_env, "").strip()
    allowed = ("http://", "https://") if _dev_mode(env) else ("https://",)
    return url.rstrip("/") if url.startswith(allowed) else None
class _Http:
    def __init__(self, base_url: str, environ: Mapping[str, str] | None = None,
                 timeout: float = DEFAULT_TIMEOUT_SECONDS, kibana: bool = False) -> None:
        self._base = base_url
        self._environ = environ if environ is not None else os.environ
        self._timeout = timeout
        self._kibana = kibana
    def call(self, method: str, path: str, body: dict[str, Any] | None = None,
             ok_statuses: tuple[int, ...] = ()) -> tuple[int, Any]:
        """Return (status, parsed JSON or None). Statuses 200-299 and ``ok_statuses`` are returned; others raise."""
        data = json.dumps(body).encode() if body is not None else None
        request = urllib.request.Request(self._base + path, data=data, method=method)
        request.add_header("Accept", "application/json")
        if data is not None:
            request.add_header("Content-Type", "application/json")
        if self._kibana:
            request.add_header("kbn-xsrf", "true")
        key = api_key(self._environ)
        if key:
            request.add_header("Authorization", "ApiKey " + key)
        try:
            opener = _opener_for(self._environ)
            with opener.open(request, timeout=self._timeout) as response:  # noqa: S310 - https enforced above
                status, raw = response.status, response.read(MAX_RESPONSE_BYTES)
        except urllib.error.HTTPError as exc:
            status, raw = exc.code, b""
            exc.close()
        except urllib.error.URLError as exc:
            raise ObservabilityHttpError(method, 0) from exc
        if not (200 <= status < 300 or status in ok_statuses):
            raise ObservabilityHttpError(method, status)
        try:
            return status, (json.loads(raw) if raw else None)
        except ValueError:
            return status, None
def _seg(value: str) -> str:
    return quote(value, safe="")
class HttpElasticsearch:
    """``ElasticsearchAdmin`` plus ``SearchClient`` over the Elasticsearch REST API."""
    def __init__(self, base_url: str, environ: Mapping[str, str] | None = None,
                 timeout: float = DEFAULT_TIMEOUT_SECONDS) -> None:
        self._http = _Http(base_url, environ, timeout)
    def put_index_template(self, name: str, body: dict[str, Any]) -> None:
        self._http.call("PUT", f"/_index_template/{_seg(name)}", body)
    def ensure_data_stream(self, name: str) -> None:
        # Check first so that a repeat run changes nothing.
        status, _ = self._http.call("GET", f"/_data_stream/{_seg(name)}", ok_statuses=(404,))
        if status == 404:
            self._http.call("PUT", f"/_data_stream/{_seg(name)}")
    def put_role(self, name: str, body: dict[str, Any]) -> None:
        self._http.call("PUT", f"/_security/role/{_seg(name)}", body)
    def put_role_mapping(self, name: str, body: dict[str, Any]) -> None:
        self._http.call("PUT", f"/_security/role_mapping/{_seg(name)}", body)
    def search(self, *, index: str, body: dict[str, Any], request_timeout: float) -> dict[str, Any]:
        http = _Http(self._http._base, self._http._environ, request_timeout)
        _, parsed = http.call("POST", f"/{quote(index, safe='*.-,_')}/_search", body)
        if not isinstance(parsed, dict):
            raise ObservabilityHttpError("POST", 0)
        return parsed
    def index(self, index: str, document: dict[str, Any], doc_id: str) -> None:
        """``DeliveryIndexer``: idempotent write of one document under a fixed id."""
        self._http.call("PUT", f"/{_seg(index)}/_doc/{_seg(doc_id)}", document)
    def info(self) -> dict[str, Any]:
        _, parsed = self._http.call("GET", "/")
        return parsed if isinstance(parsed, dict) else {}

    def license(self) -> dict[str, Any]:
        _, parsed = self._http.call("GET", "/_license")
        return parsed if isinstance(parsed, dict) else {}

    def trial_status(self) -> dict[str, Any]:
        _, parsed = self._http.call("GET", "/_license/trial_status")
        return parsed if isinstance(parsed, dict) else {}

    def start_trial(self) -> dict[str, Any]:
        """Start the 30 day trial. Elasticsearch allows it once per cluster; a repeat returns an error status."""
        _, parsed = self._http.call("POST", "/_license/start_trial?acknowledge=true")
        return parsed if isinstance(parsed, dict) else {}
class HttpKibana:
    """``KibanaSetupApi`` over the Kibana REST API. Create-or-update is done as update, then create on 404."""
    def __init__(self, base_url: str, environ: Mapping[str, str] | None = None,
                 timeout: float = DEFAULT_TIMEOUT_SECONDS) -> None:
        self._http = _Http(base_url, environ, timeout, kibana=True)
    def _upsert(self, update_path: str, create_path: str, body: dict[str, Any], update_body: dict[str, Any],
                create_method: str = "POST") -> None:
        status, _ = self._http.call("PUT", update_path, update_body, ok_statuses=(404,))
        if status == 404:
            self._http.call(create_method, create_path, body)
    def ensure_space(self, space_id: str, body: dict[str, Any]) -> None:
        self._upsert(f"/api/spaces/space/{_seg(space_id)}", "/api/spaces/space", body, body)
    def put_webhook_connector(self, space_id: str, connector_id: str, body: dict[str, Any]) -> None:
        base = f"/s/{_seg(space_id)}/api/actions/connector/{_seg(connector_id)}"
        update = {k: v for k, v in body.items() if k != "connector_type_id"}
        self._upsert(base, base, body, update)
    def put_alert_rule(self, space_id: str, rule_id: str, body: dict[str, Any]) -> None:
        base = f"/s/{_seg(space_id)}/api/alerting/rule/{_seg(rule_id)}"
        keep = ("name", "tags", "schedule", "params", "actions", "throttle", "notify_when", "alert_delay")
        self._upsert(base, base, body, {k: v for k, v in body.items() if k in keep})
    def version_info(self) -> dict[str, Any]:
        _, parsed = self._http.call("GET", "/api/status")
        return parsed if isinstance(parsed, dict) else {}
def build_clients(environ: Mapping[str, str] | None = None) -> tuple[HttpElasticsearch, HttpKibana] | None:
    """Both adapters from ``DPE_ELASTICSEARCH_URL`` and ``DPE_KIBANA_URL``, or ``None`` when either is unset or not
    https (outside dev mode)."""
    env = environ if environ is not None else os.environ
    es_url, kibana_url = configured_url(ES_URL_ENV, env), configured_url(KIBANA_URL_ENV, env)
    if es_url is None or kibana_url is None:
        return None
    return HttpElasticsearch(es_url, env), HttpKibana(kibana_url, env)
def fetch_json(url_env: str, path: str, environ: Mapping[str, str] | None = None) -> Callable[[], dict[str, Any]]:
    """A version probe: GET ``path`` on ``url_env``. An unset or non-https URL raises, which the gate reports as
    degraded."""
    def call() -> dict[str, Any]:
        base = configured_url(url_env, environ)
        if base is None:
            raise RuntimeError("not configured")
        _, parsed = _Http(base, environ).call("GET", path)
        if not isinstance(parsed, dict):
            raise RuntimeError("unexpected response")
        return parsed
    return call
def environment_version_status(environ: Mapping[str, str] | None = None) -> VersionStatus:
    return detect_versions(fetch_json(ES_URL_ENV, "/", environ), fetch_json(KIBANA_URL_ENV, "/api/status", environ))
def cached_version_status(environ: Mapping[str, str] | None = None, ttl: float = VERSION_CACHE_SECONDS,
                          clock: Callable[[], float] = time.monotonic) -> Callable[[], VersionStatus]:
    """The version gate, re-probed at most once per ``ttl`` seconds (used by the alert pull)."""
    state: dict[str, Any] = {}
    def get() -> VersionStatus:
        now = clock()
        if "at" not in state or now - state["at"] >= ttl:
            state["value"], state["at"] = environment_version_status(environ), now
        return state["value"]
    return get


def environment_license_status(environ: Mapping[str, str] | None = None) -> LicenseStatus | None:
    """The license read from ``GET /_license``, or ``None`` when it cannot be read (not configured, not https,
    unreachable, or not parseable)."""
    base = configured_url(ES_URL_ENV, environ)
    if base is None:
        return None
    try:
        parsed = HttpElasticsearch(base, environ).license()
    except Exception:  # noqa: BLE001 - the status route reports an unreadable license as unknown
        return None
    status = parse_license(parsed)
    return None if status.type == "unknown" and status.status == "unknown" else status


def cached_license_status(environ: Mapping[str, str] | None = None, ttl: float = LICENSE_CACHE_SECONDS,
                          clock: Callable[[], float] = time.monotonic) -> Callable[[], LicenseStatus | None]:
    """The license probe, repeated at most once per ``ttl`` seconds."""
    state: dict[str, Any] = {}

    def get() -> LicenseStatus | None:
        now = clock()
        if "at" not in state or now - state["at"] >= ttl:
            state["value"], state["at"] = environment_license_status(environ), now
        return state["value"]
    return get
