"""License commands for the Elasticsearch behind DPE: ``python -m dpe_obs.license_cli status`` and
``python -m dpe_obs.license_cli start-trial --acknowledge``.

Both read ``DPE_ELASTICSEARCH_URL`` (https unless ``DPE_DEV_MODE=true``), ``DPE_ELASTICSEARCH_CA_BUNDLE`` and the API
key from ``DPE_ELASTICSEARCH_API_KEY_ENV`` or ``DPE_ELASTICSEARCH_API_KEY_FILE``. They print the license type, status
and expiry, never a key. ``start-trial`` starts the 30 day Elastic trial; it refuses to run without
``--acknowledge``, which confirms that the Elastic trial terms are accepted. The trial is started only by this
command or by the install bootstraps (compose, Helm, Ansible); DPE never starts it on its own.
"""
from __future__ import annotations

import argparse
import sys
from typing import Any, Mapping

from dpe_obs.es_http import ES_URL_ENV, HttpElasticsearch, configured_url
from dpe_obs.license import LicenseStatus, parse_license


def _client(environ: Mapping[str, str] | None) -> HttpElasticsearch | None:
    url = configured_url(ES_URL_ENV, environ)
    return HttpElasticsearch(url, environ) if url is not None else None


def _line(status: LicenseStatus) -> str:
    return f"license type={status.type} status={status.status} expires_at={status.expires_at or 'never'}"


def main(argv: list[str] | None = None, environ: Mapping[str, str] | None = None, client: Any = None) -> int:
    parser = argparse.ArgumentParser(prog="dpe_obs.license_cli")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("status", help="print the license type, status and expiry")
    trial = sub.add_parser("start-trial", help="start the 30 day Elastic trial license")
    trial.add_argument("--acknowledge", action="store_true", help="accept the Elastic trial terms")
    args = parser.parse_args(argv)
    if args.command == "start-trial" and not args.acknowledge:
        print("start-trial needs --acknowledge to confirm the Elastic trial terms", file=sys.stderr)
        return 2
    es = client or _client(environ)
    if es is None:
        print(f"{ES_URL_ENV} must be set and use https", file=sys.stderr)
        return 2
    try:
        if args.command == "start-trial":
            if es.trial_status().get("eligible_to_start_trial") is False:
                print("trial cannot be started: " + _line(parse_license(es.license())), file=sys.stderr)
                return 1
            if es.start_trial().get("trial_was_started") is not True:
                print("trial was not started", file=sys.stderr)
                return 1
        print(_line(parse_license(es.license())))
    except Exception as exc:  # noqa: BLE001 - report the type only; messages may carry request detail
        print(f"license request failed: {type(exc).__name__}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
