import base64
import hashlib
import io
import json
import tarfile
import threading
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from types import ModuleType
from urllib.parse import unquote

import pytest

PACKAGE = "@kvnann/gastroflow-contracts"
VERSION = "9.9.9"
TOKEN = "test-token"  # noqa: S105


def build_tarball(files: dict[str, bytes]) -> bytes:
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w:gz") as archive:
        for name, content in files.items():
            info = tarfile.TarInfo(name)
            info.size = len(content)
            archive.addfile(info, io.BytesIO(content))
    return buffer.getvalue()


def integrity(data: bytes) -> str:
    return "sha512-" + base64.b64encode(hashlib.sha512(data).digest()).decode()


class Registry:
    """Local stand-in for the npm registry."""

    def __init__(self, tarball: bytes, advertised_integrity: str) -> None:
        self.seen_auth: list[str | None] = []
        registry = self

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self) -> None:
                registry.seen_auth.append(self.headers.get("Authorization"))
                path = unquote(self.path)
                if path == f"/{PACKAGE}":
                    body = json.dumps(
                        {
                            "versions": {
                                VERSION: {
                                    "dist": {
                                        "tarball": f"{registry.url}/download/pkg.tgz",
                                        "integrity": advertised_integrity,
                                    }
                                }
                            }
                        }
                    ).encode()
                elif path == "/download/pkg.tgz":
                    body = tarball
                else:
                    self.send_error(404)
                    return
                self.send_response(200)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, format: str, *args: object) -> None:
                pass

        self.server = HTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_port}"
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)

    def __enter__(self) -> "Registry":
        self.thread.start()
        return self

    def __exit__(self, *exc: object) -> None:
        self.server.shutdown()
        self.server.server_close()


TARBALL = build_tarball(
    {
        "package/package.json": b"{}",
        "package/schemas/schedule-request.v1.json": b'{"a": 1}',
        "package/schemas/schedule-result.v1.json": b'{"b": 2}',
        "package/README.md": b"readme",
        "package/schemas/../../evil.json": b"{}",
    }
)


@pytest.fixture
def registry() -> Iterator[Registry]:
    with Registry(TARBALL, integrity(TARBALL)) as server:
        yield server


def test_files_land_in_the_cache(
    fetch_contract_module: ModuleType, registry: Registry, tmp_path: Path
) -> None:
    dest = tmp_path / "cache"
    written = fetch_contract_module.fetch(VERSION, dest, TOKEN, registry=registry.url)
    assert sorted(path.name for path in written) == [
        "schedule-request.v1.json",
        "schedule-result.v1.json",
    ]
    assert (dest / "schedule-request.v1.json").read_bytes() == b'{"a": 1}'
    assert sorted(path.name for path in dest.iterdir()) == sorted(p.name for p in written)
    assert not (tmp_path / "evil.json").exists()
    assert set(registry.seen_auth) == {f"Bearer {TOKEN}"}


def test_tampered_tarball_fails_and_writes_nothing(
    fetch_contract_module: ModuleType, tmp_path: Path
) -> None:
    dest = tmp_path / "cache"
    with (
        Registry(TARBALL + b"tampered", integrity(TARBALL)) as server,
        pytest.raises(fetch_contract_module.ContractFetchError, match="integrity"),
    ):
        fetch_contract_module.fetch(VERSION, dest, TOKEN, registry=server.url)
    assert not dest.exists()


def test_unknown_version_fails(
    fetch_contract_module: ModuleType, registry: Registry, tmp_path: Path
) -> None:
    with pytest.raises(fetch_contract_module.ContractFetchError, match="not found"):
        fetch_contract_module.fetch("1.0.0", tmp_path / "cache", TOKEN, registry=registry.url)
