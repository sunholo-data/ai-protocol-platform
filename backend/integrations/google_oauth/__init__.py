"""Per-user Google OAuth for Drive access.

A signed-in user connects their Google account once; the backend stores an
encrypted refresh token per uid, and Drive MCP calls run with *that user's*
credential so results never exceed their native Drive access.

Design: docs/design/v6.44.0/google-drive-per-user-oauth.md
"""
