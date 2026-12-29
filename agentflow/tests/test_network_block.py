"""`network_block.py`, as `conftest.py` turns it on. Most cases run pytest in a child process on a small test file, with
the real `conftest.py` as a plugin, because a caught attempt fails the test that made it.

Only the reserved `host.invalid`, `192.0.2.1` and `2001:db8::1` are used, so a broken block still reaches nobody.
"""

from __future__ import annotations

import os
import socket
import subprocess
import sys
from pathlib import Path

import network_block
import pytest

TESTS = Path(__file__).resolve().parent


def run_child(tmp_path: Path, source: str) -> tuple[int, str]:
    """Run `source` as a test file under the real `conftest.py`: the exit code and everything pytest printed."""
    file = tmp_path / "test_child.py"
    file.write_text(source, encoding="utf-8")
    argv = [sys.executable, "-m", "pytest", "-p", "conftest", "-p", "no:cacheprovider", "--rootdir", str(tmp_path),
            "-q", "-rE", str(file)]
    done = subprocess.run(argv, cwd=tmp_path, capture_output=True, text=True, timeout=120,
                          env={**os.environ, "PYTHONPATH": str(TESTS)})
    return done.returncode, done.stdout + done.stderr


def teardown_errors(output: str) -> dict[str, str]:
    """Each "ERROR at teardown of <test>" section of `output`, by test name."""
    body = output.split("short test summary info")[0]
    sections = body.split("ERROR at teardown of ")[1:]
    return {section.split()[0]: section for section in sections}


SWALLOWED = """
import contextlib
import socket

import pytest


def quiet():
    return contextlib.suppress(OSError)


def tcp(family=socket.AF_INET):
    sock = socket.socket(family)
    sock.settimeout(1)
    return sock


def udp():
    return socket.socket(socket.AF_INET, socket.SOCK_DGRAM)


def test_connect():
    with tcp() as sock, quiet():
        sock.connect(("192.0.2.1", 80))


def test_connect_ex():
    with tcp() as sock, quiet():
        sock.connect_ex(("192.0.2.1", 80))


def test_create_connection():
    with quiet():
        socket.create_connection(("host.invalid", 443), 1)


def test_getaddrinfo():
    with quiet():
        socket.getaddrinfo("host.invalid", 443)


def test_gethostbyname():
    with quiet():
        socket.gethostbyname("host.invalid")


def test_gethostbyaddr():
    with quiet():
        socket.gethostbyaddr("192.0.2.1")


def test_ipv6():
    with tcp(socket.AF_INET6) as sock, quiet():
        sock.connect(("2001:db8::1", 80))


def test_sendto():
    with udp() as sock, quiet():
        sock.sendto(b"x", ("192.0.2.1", 9))


@pytest.mark.skipif(not hasattr(socket.socket, "sendmsg"), reason="no sendmsg on this platform")
def test_sendmsg():
    with udp() as sock, quiet():
        sock.sendmsg([b"x"], [], 0, ("192.0.2.1", 9))
"""


def test_a_swallowed_attempt_still_fails_its_test(tmp_path):
    code, output = run_child(tmp_path, SWALLOWED)
    hosts = {"test_connect": "192.0.2.1", "test_connect_ex": "192.0.2.1", "test_create_connection": "host.invalid",
             "test_getaddrinfo": "host.invalid", "test_gethostbyname": "host.invalid",
             "test_gethostbyaddr": "192.0.2.1", "test_ipv6": "2001:db8::1", "test_sendto": "192.0.2.1"}
    if hasattr(socket.socket, "sendmsg"):
        hosts["test_sendmsg"] = "192.0.2.1"
    assert code == 1, output
    errors = teardown_errors(output)
    assert sorted(errors) == sorted(hosts), output
    for name, host in hosts.items():
        assert host in errors[name], output
        assert f"ERROR test_child.py::{name}" in output


def test_an_unhandled_attempt_names_the_host(tmp_path):
    code, output = run_child(tmp_path, "import socket\n\n\ndef test_reaches():\n"
                                       "    socket.getaddrinfo('host.invalid', 443)\n")
    assert code == 1, output
    # the whole text: the teardown report names the host too, so a search for the host alone would find that one
    assert "network_block.Blocked: a test may not reach a real host: host.invalid" in output
    assert issubclass(network_block.Blocked, OSError)


LOCAL = """
import os
import shutil
import socket
import tempfile

import pytest


def listener():
    server = socket.socket()
    server.bind(("127.0.0.1", 0))
    server.listen()
    return server


def test_tcp():
    with listener() as server, socket.socket() as client:
        client.connect(server.getsockname())
        server.accept()[0].close()


def test_udp():
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as server:
        server.bind(("127.0.0.1", 0))
        server.settimeout(5)
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as client:
            client.sendto(b"x", server.getsockname())
        assert server.recv(1) == b"x"


def test_localhost():
    with listener() as server:
        socket.create_connection(("localhost", server.getsockname()[1]), 5).close()


@pytest.mark.parametrize("host", ["", None, "LOCALHOST", "::1", b"localhost"])
def test_lookup(host):
    try:
        socket.getaddrinfo(host, 80)
    except socket.gaierror:
        pass  # what the resolver answers is not the point: a refusal is `Blocked`, which is not a `gaierror`


def test_empty_name():
    socket.gethostbyname("")


def test_another_loopback_address():
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
        sock.connect(("127.0.0.2", 9))  # a UDP connect sends nothing


@pytest.mark.skipif(os.name == "nt", reason="no Unix sockets on Windows")
def test_unix_socket():
    folder = tempfile.mkdtemp()  # short: macOS limits the length of a socket's path
    try:
        path = os.path.join(folder, "s")
        with socket.socket(socket.AF_UNIX) as server:
            server.bind(path)
            server.listen()
            with socket.socket(socket.AF_UNIX) as client:
                client.connect(path)
    finally:
        shutil.rmtree(folder)
"""


def test_local_addresses_pass(tmp_path):
    code, output = run_child(tmp_path, LOCAL)
    assert code == 0, output


def test_an_attempt_at_import_is_reported_by_the_first_test(tmp_path):
    code, output = run_child(tmp_path, "import contextlib\nimport socket\n\n"
                                       "with contextlib.suppress(OSError):\n"
                                       "    socket.getaddrinfo('host.invalid', 1)\n\n\n"
                                       "def test_first():\n    pass\n\n\n"
                                       "def test_second():\n    pass\n")
    assert code == 1, output
    errors = teardown_errors(output)
    assert list(errors) == ["test_first"], output
    assert "host.invalid" in errors["test_first"]


def test_a_failed_attempt_does_not_fail_the_next_test(tmp_path):
    code, output = run_child(tmp_path, "import contextlib\nimport socket\n\n\n"
                                       "def test_reaches():\n"
                                       "    with contextlib.suppress(OSError):\n"
                                       "        socket.getaddrinfo('host.invalid', 1)\n\n\n"
                                       "def test_quiet():\n    pass\n")
    assert code == 1, output
    assert list(teardown_errors(output)) == ["test_reaches"], output
    assert "2 passed, 1 error" in output


def test_an_attempt_during_a_failing_teardown_is_reported_with_its_error(tmp_path):
    code, output = run_child(tmp_path, "import contextlib\nimport socket\n\nimport pytest\n\n\n"
                                       "@pytest.fixture\ndef broken():\n"
                                       "    yield\n"
                                       "    with contextlib.suppress(OSError):\n"
                                       "        socket.getaddrinfo('host.invalid', 1)\n"
                                       "    raise RuntimeError('the fixture broke')\n\n\n"
                                       "def test_one(broken):\n    pass\n")
    assert code == 1, output
    error = teardown_errors(output)["test_one"]
    assert "host.invalid" in error and "the fixture broke" in error, output


def test_take_attempts_forgets():
    network_block.install()  # a second call adds no second hook, which would record every attempt twice
    with pytest.raises(network_block.Blocked):
        socket.getaddrinfo("host.invalid", 443)
    assert network_block.take_attempts() == ["host.invalid"]
    assert network_block.take_attempts() == []


@pytest.mark.parametrize("url", ["https://host.invalid/x.git", "ssh://host.invalid/x.git"])
def test_git_refuses_https_and_ssh(tmp_path, url):
    done = subprocess.run(["git", "ls-remote", url], cwd=tmp_path, capture_output=True, text=True, timeout=60,
                          env={**os.environ, "LC_ALL": "C"})
    assert done.returncode != 0
    assert "not allowed" in done.stderr
