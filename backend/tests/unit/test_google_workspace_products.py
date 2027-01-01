"""The product catalogue: which products an env offers and what each needs (v6.46.0)."""

from __future__ import annotations

import pytest

from integrations.google_oauth import products as p


@pytest.fixture(autouse=True)
def _configured(monkeypatch):
    monkeypatch.setenv("GOOGLE_OAUTH_CLIENT_ID", "client")
    monkeypatch.delenv("GOOGLE_WORKSPACE_PRODUCTS", raising=False)


def _keys() -> list[str]:
    return [product.key for product in p.enabled_products()]


class TestEnabledProducts:
    def test_without_google_oauth_nothing_is_enabled(self, monkeypatch):
        monkeypatch.delenv("GOOGLE_OAUTH_CLIENT_ID")
        monkeypatch.setenv("GOOGLE_WORKSPACE_PRODUCTS", "calendar")

        assert _keys() == []
        assert p.requested_scopes() == ("openid", "email")

    def test_unset_means_drive_read_as_before(self):
        assert _keys() == ["drive"]
        assert p.requested_scopes() == ("openid", "email", p.DRIVE_READONLY)

    @pytest.mark.parametrize("raw", ["calendar,gmail_read", "calendar gmail_read", " Calendar ; GMAIL_READ "])
    def test_separators_and_case(self, monkeypatch, raw):
        monkeypatch.setenv("GOOGLE_WORKSPACE_PRODUCTS", raw)

        assert _keys() == ["calendar", "gmail_read"]

    def test_saving_implies_reading_drive(self, monkeypatch):
        monkeypatch.setenv("GOOGLE_WORKSPACE_PRODUCTS", "drive_write")

        assert _keys() == ["drive", "drive_write"]

    def test_unknown_names_are_ignored_not_fatal(self, monkeypatch, caplog):
        monkeypatch.setenv("GOOGLE_WORKSPACE_PRODUCTS", "calendar,gmail_send")

        assert _keys() == ["calendar"]
        assert "gmail_send" in caplog.text


class TestScopes:
    def test_the_grant_ceiling_is_the_requested_scopes_plus_identity_aliases(self, monkeypatch):
        monkeypatch.setenv("GOOGLE_WORKSPACE_PRODUCTS", "drive_write,calendar")

        allowed = p.allowed_grant_scopes()
        assert {p.DRIVE_READONLY, p.DRIVE_FILE, p.CALENDAR_EVENTS} <= allowed
        assert p.GMAIL_READONLY not in allowed
        assert "https://www.googleapis.com/auth/drive" not in allowed, "never full Drive"
        assert "https://www.googleapis.com/auth/userinfo.email" in allowed

    def test_product_states_follow_the_grant(self, monkeypatch):
        monkeypatch.setenv("GOOGLE_WORKSPACE_PRODUCTS", "drive_write,gmail_read")

        states = p.product_states({p.DRIVE_READONLY, p.GMAIL_READONLY})
        assert states == {"drive": "active", "drive_write": "missing_scopes", "gmail_read": "active"}
        assert p.covers_any({p.GMAIL_READONLY})
        assert not p.covers_any({"openid", "email"})


class TestTools:
    def test_server_tools_are_the_enabled_products_only(self, monkeypatch):
        assert p.server_tools("google-drive") == p.PRODUCTS["drive"].read_tools
        monkeypatch.setenv("GOOGLE_WORKSPACE_PRODUCTS", "drive_write")
        assert "trash_file" in p.server_tools("google-drive")
        assert p.server_tools("google-calendar") == ()

    def test_granted_tools_follow_the_persons_grant(self, monkeypatch):
        monkeypatch.setenv("GOOGLE_WORKSPACE_PRODUCTS", "drive_write")

        assert p.granted_tools("google-drive", {p.DRIVE_READONLY}) == p.PRODUCTS["drive"].read_tools
        assert "create_file" in p.granted_tools("google-drive", {p.DRIVE_READONLY, p.DRIVE_FILE})

    def test_no_sharing_or_mail_sending_tool_is_in_any_product(self):
        every = {tool for product in p.PRODUCTS.values() for tool in product.tools}
        assert not every & {"share_file", "request_access", "send_message", "reply", "forward", "trash_thread"}

    def test_every_server_has_a_url(self):
        assert {product.server_id for product in p.PRODUCTS.values()} <= set(p.SERVER_URLS)


class TestSheetsProduct:
    def test_sheets_asks_for_the_spreadsheets_scope_and_nothing_wider(self, monkeypatch):
        monkeypatch.setenv("GOOGLE_WORKSPACE_PRODUCTS", "sheets")

        assert _keys() == ["sheets"]
        assert p.requested_scopes() == ("openid", "email", p.SPREADSHEETS)
        assert p.server_tools("google-sheets") == (
            "get_spreadsheet",
            "get_values",
            "update_values",
            "append_values",
            "update_formulas",
            "update_spreadsheet",
            "insert_dimension",
        )

    def test_copying_between_files_and_bulk_clearing_are_left_out(self):
        tools = p.PRODUCTS["sheets"].tools
        assert "copy_sheet_to_another_spreadsheet" not in tools and "batch_clear_values" not in tools

    def test_writes_are_write_tools(self):
        assert all(p.is_write_tool(t) for t in p.PRODUCTS["sheets"].write_tools)
        assert not p.is_write_tool("get_values")
