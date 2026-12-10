"""Talking to an LDAP directory (Active Directory, OpenLDAP and similar, #166).

The only module that uses ldap3. Everything here blocks on the network, so
ldap_service runs it in a worker thread. Nothing here knows about IRDoc users.
"""
import logging
import re
import ssl
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from urllib.parse import urlsplit

import ldap3
from ldap3.core import exceptions as ldap_errors
from ldap3.utils.conv import escape_filter_chars

logger = logging.getLogger(__name__)

# Seconds, per server. ldap3 wants whole numbers.
CONNECT_TIMEOUT = 4
RECEIVE_TIMEOUT = 8

USERNAME_PLACEHOLDER = "{username}"

# Every group a member belongs to, nested ones included, worked out by AD itself
_AD_IN_CHAIN = "1.2.840.113556.1.4.1941"
_MAX_NESTING = 10
_PAGE_SIZE = 500

_SUCCESS = 0
_SIZE_LIMIT_EXCEEDED = 4
_STRONGER_AUTH_REQUIRED = 8
_CONFIDENTIALITY_REQUIRED = 13
_INVALID_CREDENTIALS = 49

# AD only gives these reasons when the password itself was right:
# 532 password expired, 773 must be changed at next logon
_AD_PASSWORD_EXPIRED = re.compile(r"\bdata (532|773)\b")


class DirectoryError(Exception):
    """The directory can't be used as configured. The message is for admins."""

    def __init__(self, step: str, message: str):
        super().__init__(message)
        self.step = step
        self.message = message


class DirectoryUnavailableError(DirectoryError):
    """No configured server answered."""


class PasswordExpiredError(Exception):
    """The password is right but must be changed in the directory first."""


@dataclass(frozen=True)
class DirectorySettings:
    preset: str  # "ad" or "openldap": how groups are looked up
    servers: tuple[str, ...]  # "host" or "host:port"
    security: str  # "ldaps", "starttls" or "none"
    bind_dn: str
    bind_password: str = field(repr=False)
    base_dn: str
    user_filter: str
    email_attribute: str
    name_attribute: str
    id_attribute: str
    ca_certificate: str | None = None
    group_base_dn: str | None = None


@dataclass(frozen=True)
class DirectoryUser:
    dn: str
    external_id: str
    email: str
    full_name: str


# ─── Names ───────────────────────────────────────────────────────────────────

def split_server(server: str) -> tuple[str, int | None]:
    """(host, port) of "host", "host:port" or "[IPv6]:port". Raises ValueError."""
    parts = urlsplit(f"//{server}")
    if not parts.hostname or parts.netloc != server or "@" in server:
        raise ValueError(f"Not a server name: {server}")
    return parts.hostname, parts.port


def _unescape_dn_value(value: str) -> str:
    """The value itself, whichever way it was escaped: "a\\, b" and "a\\2C b"
    are the same name."""
    raw = re.sub(
        rb"\\([0-9a-fA-F]{2}|.)",
        lambda m: bytes.fromhex(m[1].decode()) if len(m[1]) == 2 else m[1],
        value.encode(),
        flags=re.DOTALL,
    )
    return raw.decode("utf-8", errors="backslashreplace")


# One "name=value", up to the next separator that isn't escaped
_RDN = re.compile(r"(?:\\.|[^\\,;+])*", re.DOTALL)
_ATTRIBUTE_TYPE = re.compile(r"[A-Za-z][A-Za-z0-9-]*|[0-9]+(\.[0-9]+)*")


def normalize_dn(dn: str) -> str:
    """Comparable form of a DN: case, spacing and escaping don't matter.
    Raises ValueError when it isn't one. Not ldap3's parse_dn, which refuses
    names Active Directory hands out, such as "CN=a=b"."""
    parts = []
    position, separator = 0, ","
    while separator:
        rdn = _RDN.match(dn, position)[0]
        position += len(rdn)
        separator = dn[position:position + 1]
        position += 1
        name, _, value = rdn.partition("=")
        name = name.strip().lower()
        value = " ".join(_unescape_dn_value(value).split()).lower()
        # A backslash here is one at the very end, with nothing to escape
        if not value or separator == "\\" or not _ATTRIBUTE_TYPE.fullmatch(name):
            raise ValueError(f"Not a distinguished name: {dn}")
        parts.append((name, value, separator == "+"))
    # A list's repr keeps the parts apart, whatever characters they contain
    return repr(parts)


# ─── Connections ─────────────────────────────────────────────────────────────

class _VerifiedTls(ldap3.Tls):
    """TLS done by Python's own ssl module: certificate and host name are always
    checked, with the timeout covering the handshake."""

    def __init__(self, ca_certificate: str | None):
        super().__init__(validate=ssl.CERT_REQUIRED)
        self._context = ssl.create_default_context(cadata=ca_certificate or None)

    def wrap_socket(self, connection, do_handshake=False):
        connection.socket.settimeout(RECEIVE_TIMEOUT)
        connection.socket = self._context.wrap_socket(
            connection.socket, server_hostname=connection.server.host,
        )


def _describe_connection_error(host: str, exc: Exception) -> tuple[str, str]:
    """(step, message) an admin can act on."""
    text = str(exc)
    lower = text.lower()
    if "certificate_verify_failed" in lower:
        if "hostname mismatch" in lower or "ip address mismatch" in lower:
            return "certificate", (
                f"The certificate is not for {host}. Enter the server name that is in its certificate."
            )
        if "expired" in lower:
            return "certificate", f"The certificate of {host} has expired."
        return "certificate", (
            f"The certificate of {host} is not trusted. Paste the certificate of the CA that issued it."
        )
    if "starttls" in lower or isinstance(exc, ldap_errors.LDAPStartTLSError):
        return "network", f"{host} refused StartTLS. Try LDAPS."
    if "name or service not known" in lower or "name resolution" in lower or "getaddrinfo" in lower \
            or "no address associated" in lower or "invalid server address" in lower:
        return "network", f"The name {host} could not be resolved."
    if "timed out" in lower:
        return "network", f"{host} did not answer in time. Check the port and the firewall."
    if "refused" in lower:
        return "network", f"{host} refused the connection. Check the port."
    if "ssl" in lower or "wrong_version_number" in lower:
        return "network", f"{host} did not answer with TLS. Check the port and the security setting."
    return "network", f"Could not connect to {host}."


def _open(settings: DirectorySettings, server: str, user: str, password: str) -> ldap3.Connection:
    host, port = split_server(server)
    use_ssl = settings.security == "ldaps"
    connection = ldap3.Connection(
        ldap3.Server(
            host, port=port or (636 if use_ssl else 389), use_ssl=use_ssl,
            tls=_VerifiedTls(settings.ca_certificate) if settings.security != "none" else None,
            connect_timeout=CONNECT_TIMEOUT, get_info=ldap3.NONE,
        ),
        user=user,
        password=password.encode(),  # bytes are sent unchanged
        authentication=ldap3.SIMPLE,
        receive_timeout=RECEIVE_TIMEOUT,
        auto_referrals=False,  # never send credentials to a server nobody configured
        read_only=True,
        raise_exceptions=False,
    )
    connection.open()
    if settings.security == "starttls" and not connection.start_tls():
        raise ldap_errors.LDAPStartTLSError("starttls refused")
    return connection


def _close(connection: ldap3.Connection) -> None:
    try:
        connection.unbind()
    except (ldap_errors.LDAPException, OSError):
        pass


@contextmanager
def service_connection(settings: DirectorySettings) -> Iterator[tuple[ldap3.Connection, str]]:
    """(connection, server) signed in as the service account, on the first
    configured server that answers."""
    if not settings.bind_password:
        raise DirectoryError("credentials", "The password of the service account is missing.")
    unavailable: DirectoryUnavailableError | None = None
    for server in settings.servers:
        try:
            connection = _open(settings, server, settings.bind_dn, settings.bind_password)
            accepted = connection.bind()
        except (ldap_errors.LDAPException, OSError) as exc:
            logger.warning("LDAP server %s: %s", server, exc)
            unavailable = DirectoryUnavailableError(*_describe_connection_error(server, exc))
            continue
        try:
            if not accepted:
                raise _service_bind_error(connection.result)
            yield connection, server
        except (ldap_errors.LDAPCommunicationError, ldap_errors.LDAPResponseTimeoutError, OSError) as exc:
            logger.warning("LDAP server %s: %s", server, exc)
            raise DirectoryUnavailableError(*_describe_connection_error(server, exc)) from exc
        except ldap_errors.LDAPException as exc:
            logger.warning("LDAP server %s: %s", server, exc)
            raise DirectoryError("search", f"The directory search failed: {type(exc).__name__}.") from exc
        finally:
            _close(connection)
        return
    raise unavailable or DirectoryUnavailableError("network", "No LDAP server is configured.")


def _service_bind_error(result: dict) -> DirectoryError:
    code = result["result"]
    if code == _INVALID_CREDENTIALS:
        return DirectoryError("credentials", "The directory refused the service account. Check its name and password.")
    if code in (_STRONGER_AUTH_REQUIRED, _CONFIDENTIALITY_REQUIRED):
        return DirectoryError("credentials", "The directory only accepts encrypted connections. Use LDAPS or StartTLS.")
    return DirectoryError("credentials", f"The directory refused the service account: {result['description']}.")


# ─── Searches ────────────────────────────────────────────────────────────────

def _search(connection, base: str, search_filter: str, attributes: list[str], *, limit: int = 0,
            scope=ldap3.SUBTREE) -> list[dict]:
    """Entries found, at most `limit` (0: all, page by page)."""
    entries: list[dict] = []
    cookie = None
    while True:
        connection.search(
            base, search_filter, search_scope=scope, attributes=attributes, size_limit=limit,
            time_limit=RECEIVE_TIMEOUT, paged_size=None if limit else _PAGE_SIZE, paged_cookie=cookie,
        )
        result = connection.result
        if result["result"] != _SUCCESS and not (limit and result["result"] == _SIZE_LIMIT_EXCEEDED):
            raise DirectoryError("search", f"The search in {base} failed: {result['description']}.")
        # AD also answers with references to other domains; those are skipped
        entries += [e for e in connection.response or [] if e["type"] == "searchResEntry"]
        if limit:
            return entries
        control = (result.get("controls") or {}).get("1.2.840.113556.1.4.319")
        cookie = control["value"]["cookie"] if control else None
        if not cookie:
            return entries


def _first_value(entry: dict, attribute: str) -> bytes:
    for name, values in entry["raw_attributes"].items():
        if name.lower() == attribute.lower() and values:
            return values[0]
    return b""


def _text(entry: dict, attribute: str) -> str:
    return _first_value(entry, attribute).decode("utf-8", errors="replace").strip()


def _identifier(attribute: str, raw: bytes) -> str:
    """The ID as text. Two IDs must never become the same text, because the ID
    decides whose account it is. So nothing is lower-cased, trimmed or replaced."""
    if attribute.lower() == "objectguid" and len(raw) == 16:
        return str(uuid.UUID(bytes_le=raw))
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        text = ""
    if text.isprintable() and text and not text.startswith("hex:"):
        return text
    return f"hex:{raw.hex()}"  # binary, such as objectSid


def user_filter_for(settings: DirectorySettings, username: str) -> str:
    return settings.user_filter.replace(USERNAME_PLACEHOLDER, escape_filter_chars(username))


def find_user(connection, settings: DirectorySettings, username: str) -> DirectoryUser | None:
    """The one directory user `username` stands for, or None."""
    attributes = [settings.id_attribute, settings.email_attribute, settings.name_attribute]
    if settings.preset == "ad":
        attributes.append("userPrincipalName")
    entries = _search(
        connection, settings.base_dn, user_filter_for(settings, username), list(dict.fromkeys(attributes)), limit=2,
    )
    if len(entries) > 1:
        logger.warning("LDAP sign-in refused: %r matches more than one directory user", username)
        return None
    if not entries:
        return None
    entry = entries[0]

    raw_id = _first_value(entry, settings.id_attribute)
    if not raw_id:
        raise DirectoryError("user", f"The directory returned no {settings.id_attribute} for {entry['dn']}.")
    email = _text(entry, settings.email_attribute)
    if not email and settings.preset == "ad":
        email = _text(entry, "userPrincipalName")
    email = email.lower()
    return DirectoryUser(
        dn=entry["dn"],
        external_id=f"ldap:{_identifier(settings.id_attribute, raw_id)}",
        email=email,
        full_name=_text(entry, settings.name_attribute) or email.split("@")[0] or username,
    )


def find_groups(connection, settings: DirectorySettings, user_dn: str) -> list[str]:
    """DNs of the groups the user is in, groups within groups included."""
    base = settings.group_base_dn or settings.base_dn
    if settings.preset == "ad":
        entries = _search(
            connection, base, f"(member:{_AD_IN_CHAIN}:={escape_filter_chars(user_dn)})", ["cn"],
        )
        return sorted(e["dn"] for e in entries)

    found: dict[str, str] = {}
    level = [user_dn]
    for _ in range(_MAX_NESTING):
        next_level = []
        for i in range(0, len(level), 50):
            members = "".join(
                f"(member={dn})(uniqueMember={dn})" for dn in map(escape_filter_chars, level[i:i + 50])
            )
            for entry in _search(connection, base, f"(|{members})", ["cn"]):
                key = entry["dn"].lower()
                if key not in found:
                    found[key] = entry["dn"]
                    next_level.append(entry["dn"])
        if not next_level:
            break
        level = next_level
    return sorted(found.values())


# ─── What ldap_service calls ─────────────────────────────────────────────────

def authenticate(settings: DirectorySettings, username: str, password: str) -> tuple[DirectoryUser, list[str]] | None:
    """(user, group DNs) when the directory accepts the password, else None."""
    # Many servers treat a bind without a password as an anonymous one and say yes
    if not username or not password:
        return None
    with service_connection(settings) as (connection, server):
        user = find_user(connection, settings, username)
        if user is None:
            return None
        as_user = _open(settings, server, user.dn, password)
        try:
            accepted = as_user.bind()
            result = as_user.result
        finally:
            _close(as_user)
        if not accepted:
            if _AD_PASSWORD_EXPIRED.search(str(result.get("message") or "")):
                raise PasswordExpiredError
            if result["result"] != _INVALID_CREDENTIALS:
                logger.warning("LDAP sign-in of %s refused: %s", user.dn, result["description"])
            return None
        return user, find_groups(connection, settings, user.dn)


def look_up(settings: DirectorySettings, username: str) -> DirectoryUser | None:
    """The directory user, without a password check. For admins only."""
    with service_connection(settings) as (connection, _):
        return find_user(connection, settings, username)


def check(settings: DirectorySettings, test_username: str = "") -> tuple[DirectoryUser, list[str]] | None:
    """Check every part of the configuration. Raises DirectoryError naming the
    part that is wrong. Returns the test user and their groups when asked for."""
    with service_connection(settings) as (connection, _):
        for label, base in (("Base DN", settings.base_dn), ("Group base DN", settings.group_base_dn)):
            if not base:
                continue
            connection.search(base, "(objectClass=*)", search_scope=ldap3.BASE, attributes=ldap3.NO_ATTRIBUTES)
            if not any(e["type"] == "searchResEntry" for e in connection.response or []):
                raise DirectoryError(
                    "search", f"{label} not found, or the service account may not read it: {base}",
                )
        try:
            user = find_user(connection, settings, test_username or "irdoc-connection-test")
        except ldap_errors.LDAPInvalidFilterError as exc:
            raise DirectoryError("search", "The user filter is not a valid LDAP filter.") from exc
        if not test_username:
            return None
        if user is None:
            raise DirectoryError(
                "user", f"The connection works, but the user filter does not find exactly one user for {test_username}.",
            )
        return user, find_groups(connection, settings, user.dn)
