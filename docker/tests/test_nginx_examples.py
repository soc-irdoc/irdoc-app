"""docker/nginx/examples/*.conf are what install.sh copies, so they have to agree
with each other where it matters (#160)."""
from pathlib import Path

import pytest

EXAMPLES = Path(__file__).resolve().parents[1] / "nginx" / "examples"
ALL = ["https.conf", "demo-https.conf", "lb-reencrypt.conf", "lb-terminate.conf"]


def _body(name: str) -> str:
    """The config without the header comment that explains the example."""
    lines = (EXAMPLES / name).read_text(encoding="utf-8").splitlines(keepends=True)
    first_code = next(i for i, line in enumerate(lines) if line.strip() and not line.startswith("#"))
    return "".join(lines[first_code:])


def test_every_example_is_tested():
    assert sorted(p.name for p in EXAMPLES.glob("*.conf")) == sorted(ALL)


def test_demo_example_is_the_https_example():
    assert _body("demo-https.conf") == _body("https.conf")


def test_reencrypt_is_https_plus_trusting_the_load_balancer():
    real_ip = """
    # Client IPs: trust X-Forwarded-For only from the load balancer.
    set_real_ip_from 192.0.2.0/24;
    real_ip_header X-Forwarded-For;
    real_ip_recursive on;
"""
    assert _body("lb-reencrypt.conf").replace(real_ip, "", 1) == _body("https.conf")
    assert real_ip in _body("lb-terminate.conf")


@pytest.mark.parametrize("name", ALL)
def test_client_ip_headers_never_come_from_the_client(name):
    body = _body(name)
    assert body.count("proxy_set_header X-Real-IP $remote_addr;") == 2
    assert body.count("proxy_set_header X-Forwarded-For $remote_addr;") == 2
    assert "$proxy_add_x_forwarded_for" not in body


def test_lb_examples_tell_the_operator_to_replace_the_placeholder():
    for name in ("lb-reencrypt.conf", "lb-terminate.conf"):
        assert "REPLACE 192.0.2.0/24" in (EXAMPLES / name).read_text(encoding="utf-8")
