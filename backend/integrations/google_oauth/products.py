"""Which Google Workspace products a deployment offers, and what each needs.

One Google connection serves several products. Each product names its MCP
server, the OAuth scopes it needs and the tools it may call. A deployment
picks its products with ``GOOGLE_WORKSPACE_PRODUCTS``; connect asks for exactly
their scopes, and a person may untick some on Google's consent screen, so a
product is available to a person only while their stored grant covers it.

Least privilege lives here: the tool lists are the only tools any per-user
Google server can expose (``tools.mcp.registry`` intersects a server row's
``tool_filter`` with them), and the scope union is the most a stored grant may
carry (``routes`` revokes anything wider).

Design: docs/design/v6.46.0/google-workspace-read-write.md
"""

from __future__ import annotations

import logging
import os
import re
from collections.abc import Iterable
from dataclasses import dataclass
from typing import Literal

logger = logging.getLogger(__name__)

PRODUCTS_ENV = "GOOGLE_WORKSPACE_PRODUCTS"
CLIENT_ID_ENV = "GOOGLE_OAUTH_CLIENT_ID"  # presence = Google OAuth is configured (cloudbuild flag)

_AUTH = "https://www.googleapis.com/auth/"
DRIVE_READONLY = _AUTH + "drive.readonly"
DRIVE_FILE = _AUTH + "drive.file"
CALENDAR_LIST_READONLY = _AUTH + "calendar.calendarlist.readonly"
CALENDAR_FREEBUSY = _AUTH + "calendar.events.freebusy"
CALENDAR_EVENTS = _AUTH + "calendar.events"
GMAIL_READONLY = _AUTH + "gmail.readonly"
SPREADSHEETS = _AUTH + "spreadsheets"

IDENTITY_SCOPES = ("openid", "email")
# Names Google reports identity scopes under, plus the basic-profile pair it
# adds to sign-in grants. Allowed in a stored grant; never requested for a product.
IDENTITY_ALIASES = frozenset(
    {
        _AUTH + "userinfo.email",
        "profile",
        _AUTH + "userinfo.profile",
    }
)

SERVER_URLS = {
    "google-drive": "https://drivemcp.googleapis.com/mcp/v1",
    "google-calendar": "https://calendarmcp.googleapis.com/mcp/v1",
    "google-gmail": "https://gmailmcp.googleapis.com/mcp/v1",
    "google-sheets": "https://sheetsmcp.googleapis.com/mcp/v1",
}

ProductKey = Literal["drive", "drive_write", "calendar", "gmail_read", "sheets"]
ProductState = Literal["active", "missing_scopes"]


@dataclass(frozen=True)
class Product:
    key: str
    label: str
    server_id: str
    scopes: frozenset[str]
    read_tools: tuple[str, ...] = ()
    write_tools: tuple[str, ...] = ()
    #: Tools the platform itself calls for this person and the model never sees:
    #: not in ``tools``, so never in a server's tool_filter or the granted list a
    #: toolset shows. Only ``tools.mcp.google_tools.call_for_backend`` runs them.
    backend_tools: tuple[str, ...] = ()

    @property
    def tools(self) -> tuple[str, ...]:
        return self.read_tools + self.write_tools


# Order is display order. Tools left out on purpose (design §"Products"):
# Drive download_file_content (base64; the platform calls it to import a file,
# the model never sees it), request_access (mails an owner),
# share_file and comment tools (sharing/others' files); Gmail anything beyond read;
# Sheets copy_sheet_to_another_spreadsheet (moves data between files) and
# batch_clear_values (bulk erase; update_values can empty the cells it means to).
PRODUCTS: dict[str, Product] = {
    "drive": Product(
        key="drive",
        label="Google Drive (read)",
        server_id="google-drive",
        scopes=frozenset({DRIVE_READONLY}),
        read_tools=("search_files", "read_file_content", "get_file_metadata", "list_recent_files"),
        # The bytes of a file, for importing it as a document (google-drive-import.md).
        backend_tools=("download_file_content",),
    ),
    "drive_write": Product(
        key="drive_write",
        label="Google Drive (save files)",
        server_id="google-drive",
        # drive.file: create files, and change only files this app created or the
        # person opened with it. Reading the rest stays drive.readonly.
        scopes=frozenset({DRIVE_READONLY, DRIVE_FILE}),
        write_tools=("create_file", "copy_file", "update_file", "upload_file_revision", "trash_file"),
    ),
    "calendar": Product(
        key="calendar",
        label="Google Calendar",
        server_id="google-calendar",
        scopes=frozenset({CALENDAR_LIST_READONLY, CALENDAR_FREEBUSY, CALENDAR_EVENTS}),
        read_tools=("list_calendars", "list_events", "get_event", "search_events", "suggest_time"),
        write_tools=("create_event", "update_event", "respond_to_event", "delete_event"),
    ),
    "gmail_read": Product(
        key="gmail_read",
        label="Gmail (read)",
        server_id="google-gmail",
        scopes=frozenset({GMAIL_READONLY}),
        read_tools=("search_threads", "get_thread", "get_message", "list_labels", "list_drafts", "get_draft"),
    ),
    "sheets": Product(
        key="sheets",
        label="Google Sheets",
        server_id="google-sheets",
        # spreadsheets: read and edit the person's spreadsheets (cells, formulas,
        # tabs, formatting). drive.file would only reach files this app created,
        # which misses the trackers people actually keep.
        scopes=frozenset({SPREADSHEETS}),
        read_tools=("get_spreadsheet", "get_values"),
        write_tools=("update_values", "append_values", "update_formulas", "update_spreadsheet", "insert_dimension"),
    ),
}

# Implied products: saving files needs Drive read (the same server, and finding
# a folder to save into is a search).
_IMPLIES = {"drive_write": ("drive",)}

# Writes that always count as high risk (fresh web sign-in to approve).
HIGH_RISK_TOOLS = frozenset({"trash_file", "delete_event"})

# Spreadsheet changes (update_spreadsheet ``requests``) that are high risk:
# they delete a tab, rows, columns or cells.
HIGH_RISK_SHEET_REQUESTS = frozenset({"deleteSheet", "deleteDimension", "deleteRange", "deleteDuplicates"})

# Spreadsheet changes this integration never makes: protected ranges decide who
# may edit. Refused before any call leaves, like BLOCKED_ARGUMENTS.
BLOCKED_SHEET_REQUESTS = frozenset({"addProtectedRange", "updateProtectedRange", "deleteProtectedRange"})


def sheet_request_kinds(args: dict) -> list[str]:
    """The request types in an update_spreadsheet call (``{"addSheet": {...}}`` → ``addSheet``)."""
    kinds: list[str] = []
    for request in args.get("requests") or []:
        if isinstance(request, dict):
            kinds.extend(str(k) for k in request)
    return kinds


# Arguments a write may not carry: they change who can see or share a file,
# which this integration never does. Refused before any call leaves.
BLOCKED_ARGUMENTS: dict[str, frozenset[str]] = {
    "create_file": frozenset({"inheritedPermissionsDisabled"}),
    "update_file": frozenset(
        {"inheritedPermissionsDisabled", "writersCanShare", "downloadRestriction", "readOnly", "readOnlyReason"}
    ),
}


def _parse(raw: str) -> list[str]:
    return [p for p in re.split(r"[\s,;]+", raw.strip().lower()) if p]


def enabled_products() -> list[Product]:
    """The products this deployment offers, in display order. None without Google OAuth configured."""
    if not os.environ.get(CLIENT_ID_ENV):
        return []
    raw = os.environ.get(PRODUCTS_ENV, "")
    keys = set(_parse(raw)) if raw.strip() else {"drive"}
    unknown = sorted(keys - set(PRODUCTS))
    if unknown:
        logger.error("google_oauth: %s names unknown products %s; ignoring them", PRODUCTS_ENV, unknown)
    keys &= set(PRODUCTS)
    for key in list(keys):
        keys.update(_IMPLIES.get(key, ()))
    return [p for k, p in PRODUCTS.items() if k in keys]


def requested_scopes() -> tuple[str, ...]:
    """What connect asks Google for: identity plus every enabled product's scopes."""
    product_scopes: set[str] = set()
    for product in enabled_products():
        product_scopes |= product.scopes
    return (*IDENTITY_SCOPES, *sorted(product_scopes))


def allowed_grant_scopes() -> frozenset[str]:
    """The most a stored grant may carry. A grant with anything else is revoked at the callback."""
    return frozenset(requested_scopes()) | IDENTITY_ALIASES


def product_states(granted: Iterable[str]) -> dict[str, ProductState]:
    """For each enabled product, whether ``granted`` covers its scopes."""
    have = set(granted)
    return {p.key: ("active" if p.scopes <= have else "missing_scopes") for p in enabled_products()}


def covers_any(granted: Iterable[str]) -> bool:
    return "active" in product_states(granted).values()


def server_enabled(server_id: str) -> bool:
    return any(p.server_id == server_id for p in enabled_products())


def server_ids() -> list[str]:
    """Every per-user Google server this module knows, enabled or not."""
    return list(SERVER_URLS)


def server_tools(server_id: str) -> tuple[str, ...]:
    """Tools of the ENABLED products on ``server_id``: the ceiling for that server's tool_filter."""
    tools: list[str] = []
    for product in enabled_products():
        if product.server_id == server_id:
            tools.extend(t for t in product.tools if t not in tools)
    return tuple(tools)


def granted_tools(server_id: str, granted: Iterable[str]) -> tuple[str, ...]:
    """Tools on ``server_id`` this person's grant covers (enabled products only)."""
    have = set(granted)
    tools: list[str] = []
    for product in enabled_products():
        if product.server_id == server_id and product.scopes <= have:
            tools.extend(t for t in product.tools if t not in tools)
    return tuple(tools)


def products_on(server_id: str) -> list[Product]:
    return [p for p in enabled_products() if p.server_id == server_id]


def granted_backend_tools(server_id: str, granted: Iterable[str]) -> tuple[str, ...]:
    """Backend-only tools on ``server_id`` this person's grant covers (enabled products only)."""
    have = set(granted)
    tools: list[str] = []
    for product in enabled_products():
        if product.server_id == server_id and product.scopes <= have:
            tools.extend(t for t in product.backend_tools if t not in tools)
    return tuple(tools)


def is_write_tool(name: str) -> bool:
    return any(name in p.write_tools for p in PRODUCTS.values())


def product_for_tool(server_id: str, name: str) -> Product | None:
    for product in PRODUCTS.values():
        if product.server_id == server_id and (name in product.tools or name in product.backend_tools):
            return product
    return None
