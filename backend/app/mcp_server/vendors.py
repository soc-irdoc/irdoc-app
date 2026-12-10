"""The AI assistants an admin can allow, told apart by the address users are sent
back to after they approved. That address decides who gets the access, so it is
the only thing about an assistant that can be trusted: anyone can register with
the name "Claude"."""
import re
from dataclasses import dataclass
from urllib.parse import urlsplit


@dataclass(frozen=True)
class Vendor:
    id: str
    label: str
    pattern: re.Pattern


VENDORS: dict[str, Vendor] = {v.id: v for v in (
    Vendor("claude", "Claude", re.compile(r"https://claude\.(ai|com)/api/mcp/auth_callback")),
    Vendor("chatgpt", "ChatGPT", re.compile(
        r"https://chatgpt\.com/(connector_platform_oauth_redirect|connector/oauth/[A-Za-z0-9_-]{1,200})"
    )),
    Vendor("copilot", "Microsoft Copilot", re.compile(
        r"https://(teams\.microsoft\.com/api/platform/v1\.0/oAuthRedirect"
        r"|global\.consent\.azure-apim\.net/redirect/[A-Za-z0-9_-]{1,200})"
    )),
    # Claude Code and other apps that run where the user's browser runs. They
    # reach IRDoc from inside the company network.
    Vendor("local", "Apps on the user's computer", re.compile(
        r"http://(localhost|127\.0\.0\.1|\[::1\])(:[0-9]{1,5})?(/[A-Za-z0-9._/-]{0,200})?"
    )),
)}

MAX_URI_LENGTH = 500


def vendor_of(redirect_uris: list[str]) -> str | None:
    """The vendor all of these addresses belong to, or None."""
    for vendor in VENDORS.values():
        if redirect_uris and all(len(u) <= MAX_URI_LENGTH and vendor.pattern.fullmatch(u) for u in redirect_uris):
            return vendor.id
    return None


def check_manual_redirect_uri(uri: str) -> str:
    """For a client an admin creates by hand, who decides whom to trust. Raises ValueError."""
    uri = uri.strip()
    parts = urlsplit(uri)
    if (
        len(uri) > MAX_URI_LENGTH or not uri.isascii() or any(c.isspace() for c in uri)
        or parts.scheme != "https" or not parts.hostname or "@" in parts.netloc or parts.fragment
    ):
        raise ValueError("The redirect address must be a complete https address")
    return uri
