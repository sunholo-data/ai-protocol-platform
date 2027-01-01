#!/usr/bin/env bash
# Pull the Google Drive OAuth secrets from Secret Manager into backend/.env
# so the per-user Drive connect flow works under `make dev`.
#
# Usage: scripts/google-oauth-local-env.sh <project-id>
#        make google-oauth-local-env
#
# Writes a managed block between marker lines in backend/.env (gitignored);
# re-running replaces the block, nothing else in the file is touched. Secret
# VALUES are never printed. Needs gcloud signed in as an account with
# secretmanager.versions.access on the project.
#
# Local only needs the explicit redirect URI below — it must also be listed on
# the OAuth client's authorised redirect URIs (Google Auth Platform → Clients).
set -euo pipefail
umask 077 # every file this script creates holds secrets

PROJECT="${1:-}"
if [ -z "$PROJECT" ]; then
  echo "Usage: $0 <project-id>   (or: make google-oauth-local-env PROJECT=<project-id>)" >&2
  echo "  The GCP project whose Secret Manager holds the four Google OAuth secrets." >&2
  exit 2
fi
REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
ENV_FILE="$REPO_ROOT/backend/.env"
FRONTEND_PORT=3456 # scripts/dev.sh pins the frontend here
REDIRECT_URI="http://localhost:${FRONTEND_PORT}/api/proxy/api/integrations/google/callback"
BEGIN="# >>> google-oauth (managed by scripts/google-oauth-local-env.sh) >>>"
END="# <<< google-oauth <<<"
SECRETS=(GOOGLE_OAUTH_CLIENT_ID GOOGLE_OAUTH_CLIENT_SECRET GOOGLE_OAUTH_STATE_SECRET GOOGLE_TOKEN_ENC_KEY)

block="$(mktemp)"
trap 'rm -f "$block" "$block.env"' EXIT

missing=()
{
  echo "$BEGIN"
  for name in "${SECRETS[@]}"; do
    if value="$(gcloud secrets versions access latest --secret="$name" --project="$PROJECT" 2>/dev/null)"; then
      printf '%s=%s\n' "$name" "$value"
    else
      missing+=("$name")
    fi
  done
  echo "GOOGLE_OAUTH_REDIRECT_URI=$REDIRECT_URI"
  echo "$END"
} >"$block"

if ((${#missing[@]})); then
  echo "✗ Not readable in $PROJECT: ${missing[*]}" >&2
  echo "  Create them first (see backend/.env.example → Google Drive per-user OAuth)," >&2
  echo "  or check that gcloud is signed in as an account that can read them." >&2
  echo "  backend/.env left unchanged." >&2
  exit 1
fi

touch "$ENV_FILE"
# Drop any previous managed block, then append the fresh one.
awk -v b="$BEGIN" -v e="$END" '$0==b{skip=1;next} $0==e{skip=0;next} !skip' "$ENV_FILE" >"$block.env"
cat "$block" >>"$block.env"
mv "$block.env" "$ENV_FILE"
chmod 600 "$ENV_FILE"

echo "✓ Wrote ${#SECRETS[@]} Google OAuth secrets from $PROJECT + GOOGLE_OAUTH_REDIRECT_URI into backend/.env"
echo "  Redirect URI (must be on the OAuth client): $REDIRECT_URI"
echo "  Restart the backend (make dev-restart) to pick them up."
