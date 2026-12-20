"""Download the pinned contracts package and extract its JSON Schema files.

The schema files are never copied into this repository: they are fetched from the npm registry
named in ``[tool.gastroflow.contracts]`` of ``pyproject.toml`` and cached under
``.cache/contracts/<version>/``.
"""

from __future__ import annotations

import base64
import hashlib
import io
import json
import os
import re
import sys
import tarfile
import tomllib
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Mapping

ROOT = Path(__file__).resolve().parent.parent
_SCHEMA_MEMBER = re.compile(r"^package/schemas/([A-Za-z0-9._-]+\.json)$")
_TIMEOUT_SECONDS = 60


class ContractFetchError(Exception):
    """The contracts package could not be downloaded or failed verification."""


class _DropAuthOnRedirect(urllib.request.HTTPRedirectHandler):
    """Never forward the registry token to the host a download redirects to."""

    def redirect_request(  # noqa: PLR0913, PLR0917
        self,
        req: urllib.request.Request,
        fp: io.IOBase,
        code: int,
        msg: str,
        headers: Mapping[str, str],
        newurl: str,
    ) -> urllib.request.Request | None:
        """Build the redirected request without the Authorization header."""
        new = super().redirect_request(req, fp, code, msg, headers, newurl)  # type: ignore[arg-type]
        if new is not None:
            new.remove_header("Authorization")
        return new


def load_config() -> dict[str, str]:
    """Read ``[tool.gastroflow.contracts]`` from ``pyproject.toml``.

    Returns:
        The ``package``, ``version`` and ``registry`` settings.
    """
    with (ROOT / "pyproject.toml").open("rb") as handle:
        config: dict[str, str] = tomllib.load(handle)["tool"]["gastroflow"]["contracts"]
    return config


def _get(url: str, token: str) -> bytes:
    if urllib.parse.urlparse(url).scheme not in {"http", "https"}:
        msg = f"unsupported URL scheme: {url}"
        raise ContractFetchError(msg)
    request = urllib.request.Request(url, headers={"Authorization": f"Bearer {token}"})  # noqa: S310
    opener = urllib.request.build_opener(_DropAuthOnRedirect)
    try:
        with opener.open(request, timeout=_TIMEOUT_SECONDS) as response:
            data: bytes = response.read()
    except urllib.error.URLError as error:
        msg = f"download failed for {url}: {error}"
        raise ContractFetchError(msg) from error
    return data


def fetch(
    version: str,
    dest: Path,
    token: str,
    *,
    package: str | None = None,
    registry: str | None = None,
) -> list[Path]:
    """Download one version of the contracts package and extract its schema files.

    The tarball is verified against the ``dist.integrity`` value of the registry metadata before
    anything is written; on a mismatch nothing is created.

    Args:
        version: Exact package version.
        dest: Directory that receives the ``*.json`` files.
        token: Registry token with read access.
        package: Scoped package name; defaults to ``pyproject.toml``.
        registry: Registry base URL; defaults to ``pyproject.toml``.

    Returns:
        The written files.

    Raises:
        ContractFetchError: On network errors, missing metadata or an integrity mismatch.
    """
    config = load_config()
    package = package or config["package"]
    registry = (registry or config["registry"]).rstrip("/")
    metadata = json.loads(_get(f"{registry}/{package.replace('/', '%2f')}", token))
    try:
        dist = metadata["versions"][version]["dist"]
        tarball_url: str = dist["tarball"]
        integrity: str = dist["integrity"]
    except KeyError as error:
        msg = f"{package}@{version} not found in the registry metadata"
        raise ContractFetchError(msg) from error

    algorithm, _, expected = integrity.partition("-")
    if algorithm != "sha512":
        msg = f"unsupported integrity algorithm: {algorithm}"
        raise ContractFetchError(msg)
    tarball = _get(tarball_url, token)
    actual = base64.b64encode(hashlib.sha512(tarball).digest()).decode()
    if actual != expected:
        msg = f"integrity check failed for {package}@{version}"
        raise ContractFetchError(msg)

    files: dict[str, bytes] = {}
    with tarfile.open(fileobj=io.BytesIO(tarball), mode="r:gz") as archive:
        for member in archive.getmembers():
            match = _SCHEMA_MEMBER.match(member.name)
            extracted = archive.extractfile(member) if match and member.isfile() else None
            if match and extracted is not None:
                files[match.group(1)] = extracted.read()
    if not files:
        msg = f"{package}@{version} contains no schema files"
        raise ContractFetchError(msg)

    dest.mkdir(parents=True, exist_ok=True)
    written: list[Path] = []
    for name, content in sorted(files.items()):
        target = dest / name
        target.write_bytes(content)
        written.append(target)
    return written


def main() -> int:
    """Fetch the pinned contract into ``.cache/contracts/<version>/``.

    Returns:
        Process exit code.
    """
    token = os.environ.get("NODE_AUTH_TOKEN") or os.environ.get("GITHUB_TOKEN")
    if not token:
        sys.stderr.write(
            "Set NODE_AUTH_TOKEN (a token with read:packages) to fetch the contract.\n"
        )
        return 1
    version = load_config()["version"]
    try:
        files = fetch(version, ROOT / ".cache" / "contracts" / version, token)
    except ContractFetchError as error:
        sys.stderr.write(f"{error}\n")
        return 1
    sys.stdout.write("".join(f"{path.relative_to(ROOT)}\n" for path in files))
    return 0


if __name__ == "__main__":
    sys.exit(main())
