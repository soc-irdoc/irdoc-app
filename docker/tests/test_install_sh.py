"""docker/install.sh against a stub `docker` (Refs #205): the questions, what it
writes, what it refuses, and continuing after an interruption. openssl is real.
docker/tests/smoke.sh installs for real.
"""
import os
import re
import shutil
import stat
import subprocess
from pathlib import Path

import pytest

DOCKER = Path(__file__).resolve().parents[1]
BASH = shutil.which("bash")
pytestmark = pytest.mark.skipif(
    BASH is None or shutil.which("openssl") is None, reason="needs bash and openssl"
)

PASSWORD = "a long admin password"
ADMIN = ("--admin-email", "ada@example.com", "--admin-name", "Ada", "--http-port", "18080", "--https-port", "18443")

# Records every call and the admin data it is sent. FAIL_ON makes one call fail.
STUB = r"""#!/bin/bash
echo "$*" | head -n 1 >> "@DIR@/docker.log"
if [ -n "${FAIL_ON:-}" ] && [[ "$*" == *"${FAIL_ON}"* ]]; then exit 1; fi
case "$*" in
  "ps -aq"*)         echo -n "${EXISTING_CONTAINER:-}" ;;
  "volume ls"*)      echo -n "${EXISTING_VOLUME:-}" ;;
  *setup-status*)    echo '{"data":{"setup_complete":false}}' ;;
  *"exec -T backend python -c"*) tr '\0' '\n' > "@DIR@/admin.txt" ;;
esac
exit 0
"""


@pytest.fixture
def host(tmp_path):
    return Host(tmp_path)


class Host:
    def __init__(self, tmp: Path):
        self.tmp = tmp
        self.docker = tmp / "irdoc" / "docker"
        (self.docker / "nginx" / "local").mkdir(parents=True)
        shutil.copy(DOCKER / "install.sh", self.docker)
        shutil.copytree(DOCKER / "nginx" / "examples", self.docker / "nginx" / "examples")
        (self.docker / "docker-compose.prod.yml").write_text("services: {}\n")
        (tmp / "irdoc" / "VERSION").write_text("0.3.0-alpha\n")
        bin_dir = tmp / "bin"
        bin_dir.mkdir()
        stub = bin_dir / "docker"
        stub.write_text(STUB.replace("@DIR@", tmp.as_posix()), newline="\n")
        stub.chmod(0o755)
        self.path = f"{bin_dir}{os.pathsep}{os.environ['PATH']}"

    def run(self, *args: str, stdin: str = "", **env) -> subprocess.CompletedProcess:
        return subprocess.run(
            [BASH, "install.sh", *args], cwd=self.docker, input=stdin,
            env={**os.environ, "PATH": self.path, **env},
            capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=120,
        )

    def install(self, *args: str, **env) -> subprocess.CompletedProcess:
        return self.run("--yes", *ADMIN, *args, **{"IRDOC_ADMIN_PASSWORD": PASSWORD, **env})

    @property
    def env(self) -> dict:
        lines = (self.docker / ".env").read_text().splitlines()
        return dict(line.split("=", 1) for line in lines if line and not line.startswith("#"))

    @property
    def calls(self) -> str:
        log = self.tmp / "docker.log"
        return log.read_text() if log.exists() else ""

    @property
    def conf(self) -> Path:
        return self.docker / "nginx" / "local" / "nginx.conf"

    def certificate(self, name="irdoc.example.com", days="30", password="") -> tuple[str, str]:
        cert, key = self.tmp / f"{name}.crt", self.tmp / f"{name}.key"
        protect = ["-passout", f"pass:{password}"] if password else ["-nodes"]
        subprocess.run(
            ["openssl", "req", "-x509", "-newkey", "rsa:2048", "-days", days, "-subj", f"/CN={name}",
             "-addext", f"subjectAltName=DNS:{name}", *protect, "-keyout", str(key), "-out", str(cert)],
            check=True, capture_output=True, env={**os.environ, "MSYS2_ARG_CONV_EXCL": "/CN="},
        )
        return str(cert), str(key)


def test_unattended_install_writes_private_random_settings(host):
    result = host.install("--url", "irdoc.example.com")
    assert result.returncode == 0, result.stderr

    env = host.env
    assert env["BASE_URL"] == "https://irdoc.example.com"
    assert env["VERSION"] == "0.3.0-alpha"
    assert env["ALLOW_REGISTRATION"] == "false"
    secrets = [env[k] for k in ("DB_PASSWORD", "REDIS_PASSWORD", "SECRET_KEY", "BACKUP_ENCRYPTION_KEY")]
    assert len(set(secrets)) == 4
    assert all(re.fullmatch(r"[0-9a-f]{48}|[0-9a-f]{64}", s) for s in secrets)
    if os.name == "posix":
        for private in (host.docker / ".env", host.docker / "ssl" / "key.pem"):
            assert stat.S_IMODE(private.stat().st_mode) == 0o600
    assert "listen 443 ssl;" in host.conf.read_text()
    assert (host.docker / "storage").is_dir() and (host.docker / "backups").is_dir()
    assert not (host.docker / ".install-in-progress").exists()


def test_password_never_reaches_a_command_line_or_the_output(host):
    result = host.install()
    assert result.returncode == 0, result.stderr
    assert PASSWORD in (host.tmp / "admin.txt").read_text()
    assert PASSWORD not in host.calls + result.stdout + result.stderr
    assert PASSWORD not in (host.docker / ".env").read_text()


def test_nginx_starts_only_after_the_admin_exists(host):
    assert host.install().returncode == 0
    ups = [line for line in host.calls.splitlines() if " up -d" in line]
    assert ups[0].endswith("up -d db redis backend")
    create = host.calls.index("exec -T backend python -c")
    assert host.calls.index(ups[0]) < create < host.calls.index(ups[1])


def test_questions(host):
    answers = ["not a/valid name", "irdoc.example.com", "9", "3", "0.0.0.0/0", "10.0.5.0/24, 10.0.6.7",
               "nobody", "ada@example.com", "", "ACME", "short", "short", PASSWORD, "typo", PASSWORD, PASSWORD, "y"]
    result = host.run(*ADMIN[4:], stdin="\n".join(answers) + "\n")
    assert result.returncode == 0, result.stderr
    assert host.env["BASE_URL"] == "https://irdoc.example.com"
    conf = host.conf.read_text()
    assert re.findall(r"set_real_ip_from (\S+);", conf) == ["10.0.5.0/24", "10.0.6.7"]
    assert "192.0.2.0" not in conf
    assert (host.tmp / "admin.txt").read_text().splitlines()[:4] == ["ada@example.com", "IRDoc Admin", "ACME", PASSWORD]


def test_saying_no_changes_nothing(host):
    answers = ["", "5", "ada@example.com", "", "", PASSWORD, PASSWORD, "n"]
    result = host.run(*ADMIN[4:], stdin="\n".join(answers) + "\n")
    assert result.returncode == 0
    assert "Nothing has been changed" in result.stdout
    assert not (host.docker / ".env").exists()
    assert " up " not in host.calls


@pytest.mark.parametrize("existing", ["env", "container", "volume"])
def test_refuses_an_existing_install(host, existing):
    env = {}
    if existing == "env":
        (host.docker / ".env").write_text("DB_PASSWORD=mine\n")
    else:
        env = {f"EXISTING_{existing.upper()}": "irdoc"}
    result = host.install(**env)
    assert result.returncode != 0
    assert "already set up" in result.stderr
    assert " up " not in host.calls
    if existing == "env":
        assert (host.docker / ".env").read_text() == "DB_PASSWORD=mine\n"


@pytest.mark.parametrize("fail_on", [" pull", "up -d db redis backend", "python -c"])
def test_continues_after_an_interruption_with_the_same_secrets(host, fail_on):
    assert host.install("--url", "irdoc.example.com", FAIL_ON=fail_on).returncode != 0
    before = (host.docker / ".env").read_text()
    result = host.install()
    assert result.returncode == 0, result.stderr
    assert "Continuing the installation" in result.stdout
    assert (host.docker / ".env").read_text() == before
    assert not (host.docker / ".install-in-progress").exists()


def test_own_certificate_pem_and_pfx(host):
    cert, key = host.certificate(password="s3cret")
    pfx = host.tmp / "both.pfx"
    subprocess.run(["openssl", "pkcs12", "-export", "-in", cert, "-inkey", key, "-passin", "pass:s3cret",
                    "-passout", "pass:s3cret", "-out", str(pfx)], check=True, capture_output=True)
    result = host.install("--url", "irdoc.example.com", "--cert", cert, "--key", key, IRDOC_CERT_PASSWORD="s3cret")
    assert result.returncode == 0, result.stderr
    assert "browsers will show a warning" not in result.stderr
    installed = (host.docker / "ssl" / "cert.pem").read_text()
    assert installed.strip() == Path(cert).read_text().strip()
    assert "ENCRYPTED" not in (host.docker / "ssl" / "key.pem").read_text()  # nginx can't ask for a password

    result = host.run("--tls", "--yes", "--pfx", str(pfx), IRDOC_CERT_PASSWORD="s3cret")
    assert result.returncode == 0, result.stderr
    assert (host.docker / "ssl" / "cert.pem").read_text().strip() == installed.strip()


def test_bad_certificates_are_refused_before_anything_is_written(host):
    cert, key = host.certificate(password="s3cret")
    _, other_key = host.certificate("other.example.com")
    for args, env, message in [
        (("--cert", cert, "--key", other_key), {}, "does not belong"),
        (("--cert", cert, "--key", key), {"IRDOC_CERT_PASSWORD": "wrong"}, "wrong password"),
        (("--cert", key, "--key", key), {"IRDOC_CERT_PASSWORD": "s3cret"}, "not a certificate"),
        (("--pfx", cert), {"IRDOC_CERT_PASSWORD": "s3cret"}, "not a PFX"),
        (("--cert", "/does/not/exist", "--key", key), {}, "Can't read"),
    ]:
        result = host.install(*args, **env)
        assert result.returncode != 0
        assert message in result.stderr
        assert not (host.docker / ".env").exists()
        assert not (host.docker / "ssl").exists()


@pytest.mark.parametrize("subnets", ["", "0.0.0.0/0", "10.0.0.0/7", "::/0", "10.0.0.256", "10.0.0.1;}", "lb.example.com"])
def test_load_balancer_range_must_be_narrow_and_valid(host, subnets):
    result = host.install("--https", "lb-terminate", "--lb-subnets", subnets)
    assert result.returncode != 0
    assert not (host.docker / ".env").exists()


def test_tls_renewal_keeps_settings_and_an_edited_nginx_config(host):
    assert host.install("--url", "irdoc.example.com").returncode == 0
    host.conf.write_text(host.conf.read_text() + "# my own change\n")
    env, conf, cert = host.docker / ".env", host.conf.read_text(), host.docker / "ssl" / "cert.pem"
    before, old_cert = env.read_text(), cert.read_text()

    result = host.run("--tls", "--yes", "--https", "selfsigned")
    assert result.returncode == 0, result.stderr
    assert env.read_text() == before
    assert host.conf.read_text() == conf
    assert cert.read_text() != old_cert


def test_tls_change_is_undone_when_nginx_rejects_it(host):
    assert host.install("--url", "irdoc.example.com").returncode == 0
    files = [host.docker / ".env", host.conf, host.docker / "ssl" / "cert.pem", host.docker / "ssl" / "key.pem"]
    before = [f.read_text() for f in files]
    result = host.run("--tls", "--yes", "--https", "lb-terminate", "--lb-subnets", "10.0.0.1",
                      "--url", "other.example.com", FAIL_ON="nginx -t")
    assert result.returncode != 0
    assert "previous ones are back" in result.stderr
    assert [f.read_text() for f in files] == before


def test_tls_needs_an_install(host):
    result = host.run("--tls", "--yes")
    assert result.returncode != 0
    assert "not installed here" in result.stderr


def test_every_option_in_the_help_is_accepted(host):
    text = host.run("--help").stdout
    for option in set(re.findall(r"--[a-z][a-z-]+", text)) - {"--help"}:
        assert f"Unknown option: {option}." not in host.run(option, "x", "--help").stderr, option
    assert "Unknown option" in host.run("--nope").stderr
