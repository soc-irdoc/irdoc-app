"""docker/upgrade.sh against a fixture install: it uses the git-ignored
docker-compose.local.yml, warns about local edits to tracked files, and leaves
the operator's own files alone (Refs #162).

A stub `docker` on PATH records every call and succeeds, so no Docker is
needed; git is real.
"""
import os
import shutil
import subprocess
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
UPGRADE_SH = REPO / "docker" / "upgrade.sh"

BASH = shutil.which("bash")
pytestmark = pytest.mark.skipif(BASH is None, reason="needs bash")

ENV = """DB_PASSWORD=keep-me
REDIS_PASSWORD=keep-me-too
SECRET_KEY=custom-secret
BASE_URL=https://irdoc.corp.example
VERSION=0.1.11-alpha
CUSTOM_SETTING=untouched
"""
NGINX = "# my own nginx config\nserver { listen 8443; }\n"
CERT = "-----BEGIN CERTIFICATE-----\nmine\n-----END CERTIFICATE-----\n"
LOCAL_COMPOSE = "services:\n  backend:\n    mem_limit: 2g\n"


# Records every call. Answers what a snapshot asks; FAIL_ON makes one call fail.
DOCKER_STUB = r"""#!/bin/bash
echo "$*" >> "@LOG@"
if [ -n "${FAIL_ON:-}" ] && [[ "$*" == *"${FAIL_ON}"* ]]; then exit 1; fi
case "$*" in
  *Config.Env*)        echo "APP_VERSION=0.1.11-alpha" ;;
  *pg_database_size*)  echo 1000 ;;
  *"pg_dump "*)        echo "a database dump" ;;
  *"du -sk"*)          echo "1000 /app/storage" ;;
  *"tar -C /app -czf"*) echo files | gzip ;;
esac
exit 0
"""


def _install(tmp_path: Path, local_compose: bool = True) -> Path:
    root = tmp_path / "install"
    docker = root / "docker"
    (docker / "nginx" / "local").mkdir(parents=True)
    (docker / "ssl").mkdir()
    shutil.copy(UPGRADE_SH, docker / "upgrade.sh")
    (docker / "docker-compose.prod.yml").write_text("services: {}\n", newline="\n")
    (docker / ".env").write_text(ENV, newline="\n")
    (docker / "nginx" / "local" / "nginx.conf").write_text(NGINX, newline="\n")
    (docker / "ssl" / "cert.pem").write_text(CERT, newline="\n")
    if local_compose:
        (docker / "docker-compose.local.yml").write_text(LOCAL_COMPOSE, newline="\n")
    (root / "VERSION").write_text("0.2.0-alpha\n")
    return root


def _fake_docker(tmp_path: Path) -> tuple[Path, Path]:
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    log = tmp_path / "docker.log"
    stub = bin_dir / "docker"
    stub.write_text(DOCKER_STUB.replace("@LOG@", log.as_posix()), newline="\n")
    stub.chmod(0o755)
    return bin_dir, log


def _run(root: Path, bin_dir: Path, *args: str, stdin: str = "", **extra) -> subprocess.CompletedProcess:
    env = {**os.environ, **extra}
    env["PATH"] = f"{bin_dir}{os.pathsep}{env['PATH']}"
    return subprocess.run(
        [BASH, "docker/upgrade.sh", *(args or ("0.2.0-alpha",))], cwd=root, env=env, input=stdin,
        capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=120,
    )


def _git(root: Path, *args: str) -> None:
    subprocess.run(["git", "-C", str(root), *args], check=True, capture_output=True,
                   env={**os.environ, "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t",
                        "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@t"})


def test_every_compose_call_includes_the_local_file(tmp_path):
    root = _install(tmp_path)
    bin_dir, log = _fake_docker(tmp_path)
    result = _run(root, bin_dir)
    assert result.returncode == 0, result.stderr
    assert "Using your docker-compose.local.yml" in result.stdout

    compose_calls = [line for line in log.read_text().splitlines() if line.startswith("compose ")]
    assert compose_calls, "upgrade.sh made no compose calls"
    for call in compose_calls:
        assert "docker-compose.local.yml" in call, call


def test_without_a_local_file_only_the_prod_file_is_used(tmp_path):
    root = _install(tmp_path, local_compose=False)
    bin_dir, log = _fake_docker(tmp_path)
    assert _run(root, bin_dir).returncode == 0
    assert "docker-compose.local.yml" not in log.read_text()


def test_operator_files_survive_the_upgrade(tmp_path):
    root = _install(tmp_path)
    bin_dir, _ = _fake_docker(tmp_path)
    assert _run(root, bin_dir).returncode == 0
    docker = root / "docker"

    env = (docker / ".env").read_text()
    for line in ENV.splitlines():
        if not line.startswith("VERSION="):
            assert line in env, line  # nothing of the operator's is lost
    assert "VERSION=0.2.0-alpha" in env  # only the version moves
    assert (docker / "nginx" / "local" / "nginx.conf").read_text() == NGINX
    assert (docker / "ssl" / "cert.pem").read_text() == CERT
    assert (docker / "docker-compose.local.yml").read_text() == LOCAL_COMPOSE


@pytest.mark.skipif(shutil.which("git") is None, reason="needs git")
def test_warns_about_local_edits_to_tracked_files(tmp_path):
    root = _install(tmp_path)
    _git(root, "init", "-q")
    _git(root, "add", "docker/docker-compose.prod.yml", "docker/upgrade.sh")
    _git(root, "commit", "-q", "-m", "fixture")
    (root / "docker" / "docker-compose.prod.yml").write_text("services: {edited: {}}\n", newline="\n")

    bin_dir, _ = _fake_docker(tmp_path)
    result = _run(root, bin_dir)
    assert result.returncode == 0, result.stderr
    assert "have local changes" in result.stderr
    assert "docker-compose.prod.yml" in result.stderr
    assert "docker-compose.local.yml" in result.stderr


@pytest.mark.skipif(shutil.which("git") is None, reason="needs git")
def test_no_warning_on_a_clean_checkout(tmp_path):
    root = _install(tmp_path)
    _git(root, "init", "-q")
    _git(root, "add", "docker/docker-compose.prod.yml", "docker/upgrade.sh")
    _git(root, "commit", "-q", "-m", "fixture")
    bin_dir, _ = _fake_docker(tmp_path)
    assert "have local changes" not in _run(root, bin_dir).stderr


# ─── Snapshots and rollback (#206); docker/tests/smoke.sh does this for real ──

def _snapshots(root: Path) -> list[Path]:
    return sorted((root / "docker" / "snapshots").glob("*"))


def test_snapshot_is_complete_and_taken_before_anything_changes(tmp_path):
    root = _install(tmp_path)
    bin_dir, log = _fake_docker(tmp_path)
    assert _run(root, bin_dir).returncode == 0

    (snapshot,) = _snapshots(root)
    assert snapshot.name.endswith("-0.1.11-alpha")
    assert (snapshot / "files" / ".env").read_text() == ENV  # still the old VERSION
    assert (snapshot / "files" / "nginx" / "local" / "nginx.conf").read_text() == NGINX
    assert (snapshot / "files" / "ssl" / "cert.pem").read_text() == CERT
    assert (snapshot / "files" / "docker-compose.local.yml").read_text() == LOCAL_COMPOSE
    assert (snapshot / "database.dump").read_text().strip() == "a database dump"
    assert "storage.tar.gz" in (snapshot / "SHA256SUMS").read_text()
    calls = log.read_text()
    assert calls.index("pg_dump") < calls.index(" pull") < calls.index("alembic upgrade head")


@pytest.mark.parametrize("fail_on", ["pg_dump ", "pg_restore --list", "du -sk", "pg_database_size"])
def test_failed_snapshot_stops_the_upgrade_and_leaves_nothing_behind(tmp_path, fail_on):
    root = _install(tmp_path)
    bin_dir, log = _fake_docker(tmp_path)
    result = _run(root, bin_dir, FAIL_ON=fail_on)
    assert result.returncode != 0
    assert "alembic" not in log.read_text()
    assert (root / "docker" / ".env").read_text() == ENV
    assert _snapshots(root) == []


@pytest.mark.parametrize("fail_on", [" pull", "alembic upgrade head"])
def test_failed_upgrade_prints_the_rollback_command(tmp_path, fail_on):
    root = _install(tmp_path)
    bin_dir, _ = _fake_docker(tmp_path)
    result = _run(root, bin_dir, FAIL_ON=fail_on)
    assert result.returncode != 0
    assert f"--rollback {_snapshots(root)[0].name}" in result.stderr


def test_no_snapshot_option(tmp_path):
    root = _install(tmp_path)
    bin_dir, log = _fake_docker(tmp_path)
    assert _run(root, bin_dir, "0.2.0-alpha", "--no-snapshot").returncode == 0
    assert "pg_dump" not in log.read_text()
    assert not (root / "docker" / "snapshots").exists()


def test_external_database_is_not_silently_skipped(tmp_path):
    root = _install(tmp_path)
    env = root / "docker" / ".env"
    env.write_text(ENV + "DATABASE_URL=postgresql+asyncpg://irp:x@db.corp/irp\n", newline="\n")
    bin_dir, log = _fake_docker(tmp_path)
    result = _run(root, bin_dir)
    assert result.returncode != 0
    assert "--no-snapshot" in result.stderr
    assert "alembic" not in log.read_text()


@pytest.mark.parametrize("host", ["db", "db:5432", "irdoc-db", "irdoc-db:5432"])
def test_bundled_database_written_out_in_an_old_env_is_snapshotted(tmp_path, host):
    """.env files from before 0.2.0 name the bundled database by its service name."""
    root = _install(tmp_path)
    env = root / "docker" / ".env"
    env.write_text(ENV + f"DATABASE_URL=postgresql+asyncpg://irp:x@{host}/irp\n", newline="\n")
    bin_dir, log = _fake_docker(tmp_path)
    result = _run(root, bin_dir)
    assert result.returncode == 0, result.stderr
    assert "pg_dump" in log.read_text()
    assert len(_snapshots(root)) == 1


def test_rollback_needs_confirmation(tmp_path):
    root = _install(tmp_path)
    bin_dir, log = _fake_docker(tmp_path)
    assert _run(root, bin_dir).returncode == 0
    log.write_text("")
    result = _run(root, bin_dir, "--rollback", stdin="yes\n")
    assert "Nothing has been changed" in result.stdout
    assert log.read_text() == ""

    result = _run(root, bin_dir, "--rollback", stdin="rollback\n")
    assert result.returncode == 0, result.stderr
    assert (root / "docker" / ".env").read_text() == ENV


def test_rollback_keeps_the_current_database_when_the_restore_fails(tmp_path):
    root = _install(tmp_path)
    bin_dir, log = _fake_docker(tmp_path)
    assert _run(root, bin_dir).returncode == 0
    log.write_text("")
    result = _run(root, bin_dir, "--rollback", "--yes", FAIL_ON="pg_restore -U irp")
    assert result.returncode != 0
    assert "dropdb -U irp --force irp\n" not in log.read_text()
    assert "VERSION=0.2.0-alpha" in (root / "docker" / ".env").read_text()


def test_rollback_without_snapshots_changes_nothing(tmp_path):
    root = _install(tmp_path)
    bin_dir, log = _fake_docker(tmp_path)
    assert _run(root, bin_dir, "--rollback", "--yes").returncode != 0
    assert not log.exists()
