"""Create or rotate a tenant's Kibana signal token: ``python -m dpe_obs.signal_token_cli create --tenant <id> ...``.
The token is generated with ``secrets.token_urlsafe(32)`` and written only to the chosen target. It is never logged
and never printed except as the value inside the Kubernetes Secret manifest that ``--target k8s-secret`` writes to
standard output (pipe it to ``kubectl apply -f -``). Targets:
``k8s-secret``  a Secret manifest on stdout; the key is the secret's file name under ``tenants/<tenant>/``.
``file``        a 0400 file under ``--root`` (the ``DPE_PLATFORM_SECRETS_DIR`` layout ``tree``; ``--layout flat`` for
                one directory), optionally ``--uid`` owned. For compose (a Docker secret source file).
``systemd-creds``  pipes the token into ``systemd-creds encrypt`` and writes the encrypted credential to ``--out``.
An existing target is refused unless ``--rotate`` is given (rotation replaces it; run
``python -m dpe_obs.setup_cli --rules`` afterwards so Kibana's connector takes the new token).
"""
from __future__ import annotations
import argparse
import os
import secrets
import subprocess
import sys
from typing import Mapping
from dpe_obs.query import safe_tenant_id
from dpe_obs.signal_token import DEFAULT_TEMPLATE, TEMPLATE_ENV

SECRET_FILE_NAME = "kibana-signal-token"


def _secret_name(tenant: str, environ: Mapping[str, str]) -> str:
    template = environ.get(TEMPLATE_ENV, "").strip() or DEFAULT_TEMPLATE
    if "{tenant_id}" not in template:
        raise ValueError(f"{TEMPLATE_ENV} must contain {{tenant_id}}")
    return template.replace("{tenant_id}", tenant)


def _relative_name(tenant: str, environ: Mapping[str, str]) -> str:
    name = _secret_name(tenant, environ)
    prefix = f"dpe/tenants/{tenant}/"
    if not name.startswith(prefix) or len(name) == len(prefix):
        raise ValueError(f"{TEMPLATE_ENV} must name a secret under dpe/tenants/{{tenant_id}}/")
    return name[len(prefix):]


def _write_file(path: str, token: str, rotate: bool, uid: int | None) -> None:
    directory = os.path.dirname(path)
    os.makedirs(directory, mode=0o700, exist_ok=True)
    if os.path.lexists(path) and not rotate:
        raise FileExistsError("target exists; use --rotate to replace it")
    temp = f"{path}.new-{secrets.token_hex(4)}"
    fd = os.open(temp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o400)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(token + "\n")
        if uid is not None:
            os.chown(temp, uid, -1)
        os.replace(temp, path)
    except BaseException:
        if os.path.lexists(temp):
            os.unlink(temp)
        raise


def main(argv: list[str] | None = None, environ: Mapping[str, str] | None = None) -> int:
    env = os.environ if environ is None else environ
    parser = argparse.ArgumentParser(prog="dpe_obs.signal_token_cli")
    sub = parser.add_subparsers(dest="command", required=True)
    create = sub.add_parser("create", help="generate and store the tenant's Kibana signal token")
    create.add_argument("--tenant", required=True)
    create.add_argument("--target", choices=("k8s-secret", "file", "systemd-creds"), required=True)
    create.add_argument("--rotate", action="store_true", help="replace an existing token")
    create.add_argument("--namespace", help="k8s-secret: namespace of the Secret")
    create.add_argument("--secret-name", default="dpe-platform-secrets", help="k8s-secret: Secret name")
    create.add_argument("--root", help="file: the DPE_PLATFORM_SECRETS_DIR directory")
    create.add_argument("--layout", choices=("tree", "flat"), default="tree", help="file: directory layout")
    create.add_argument("--uid", type=int, help="file: owner uid (the container user, 10001 in the images)")
    create.add_argument("--out", help="systemd-creds: path of the encrypted credential file")
    args = parser.parse_args(argv)
    try:
        tenant = safe_tenant_id(args.tenant)
        relative = _relative_name(tenant, env)
        token = secrets.token_urlsafe(32)
        if args.target == "k8s-secret":
            key = f"tenants.{tenant}.{relative}" if "/" not in relative else None
            if key is None:
                raise ValueError("the secret name must be a single path segment for k8s-secret")
            meta = f"  name: {args.secret_name}\n" + (f"  namespace: {args.namespace}\n" if args.namespace else "")
            sys.stdout.write("apiVersion: v1\nkind: Secret\ntype: Opaque\nmetadata:\n" + meta
                             + f"stringData:\n  {key}: \"{token}\"\n")
        elif args.target == "file":
            if not args.root or not os.path.isabs(args.root):
                raise ValueError("--root must be an absolute directory")
            if args.layout == "flat":
                path = os.path.join(args.root, f"tenants.{tenant}.{relative}")
            else:
                path = os.path.join(args.root, "tenants", tenant, *relative.split("/"))
            _write_file(path, token, args.rotate, args.uid)
            print(f"signal token written for tenant {tenant}")
        else:
            if not args.out:
                raise ValueError("--out is required for systemd-creds")
            if os.path.lexists(args.out) and not args.rotate:
                raise FileExistsError("target exists; use --rotate to replace it")
            # The credential name must match the unit's LoadCredentialEncrypted= id: tenants.<tenant>.<name>.
            subprocess.run(["systemd-creds", "encrypt", f"--name=tenants.{tenant}.{relative}", "-", args.out],
                           input=token.encode(), check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            os.chmod(args.out, 0o600)
            print(f"signal token credential written for tenant {tenant}")
    except Exception as exc:  # noqa: BLE001 - report the type only; messages may carry detail
        print(f"signal token setup failed: {type(exc).__name__}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
