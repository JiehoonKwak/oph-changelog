#!/usr/bin/env bash
set -euo pipefail
: "${CLOUDFLARE_ACCOUNT_ID:?}" "${CLOUDFLARE_API_TOKEN:?}"

wrangler="$PWD/worker/node_modules/.bin/wrangler"
db_id=$("$wrangler" d1 list --json | jq -er '.[] | select(.name == "oph-changelog") | .uuid')
[[ "$db_id" =~ ^[0-9a-fA-F-]{36}$ ]]
config=worker/wrangler.ci.toml
sed "s/00000000-0000-0000-0000-000000000000/$db_id/" worker/wrangler.toml > "$config"
grep -Fq "$db_id" "$config"

baseline_args=()
if grep -q '"upstream-failure"' data/events/sources.jsonl && [[ -n "${GH_TOKEN:-}" && -n "${GH_REPO:-}" ]]; then
  prev_tag=$(gh release list --repo "$GH_REPO" --exclude-drafts --exclude-pre-releases --limit 10 --json tagName --jq "[.[] | select(.tagName != \"data-${GITHUB_SHA:-}\")][0].tagName // empty")
  if [[ -n "$prev_tag" ]]; then
    gh release download "$prev_tag" --repo "$GH_REPO" --pattern oph-changelog.db --output "$RUNNER_TEMP/baseline.db"
    ok=$(sqlite3 -safe -bail "$RUNNER_TEMP/baseline.db" \
      "PRAGMA quick_check; PRAGMA foreign_key_check; SELECT EXISTS(SELECT 1 FROM sources);")
    if [[ "$ok" != $'ok\n1' ]]; then
      echo "Prior release baseline failed SQLite integrity check: $ok" >&2
      exit 1
    fi
    baseline_args=(--baseline "$RUNNER_TEMP/baseline.db")
  fi
fi

# A release can succeed independently of D1. Compare with the live database,
# never a release, a cache hit or an assumed last successful workflow.
tables=$("$wrangler" d1 execute DB --config "$config" --remote --json \
  --command="SELECT count(*) AS n FROM sqlite_schema WHERE type='table' AND name NOT GLOB 'sqlite_*' AND name NOT GLOB '_cf_*'" |
  jq -er '.[0] | select(.success) | .results[0].n | numbers')
if [[ "$tables" == 0 ]]; then
  uv run --no-sync oph compile "${baseline_args[@]}"
  cat build/d1-reserve.sql build/d1-schema.sql build/d1.sql > "$RUNNER_TEMP/sync.sql"
else
  "$wrangler" d1 export DB --config "$config" --remote --skip-confirmation --output "$RUNNER_TEMP/live.sql"
  # D1 exports rows in table order. Check all references once the restore is complete.
  valid=$({
    echo 'PRAGMA foreign_keys=OFF; BEGIN;'
    cat "$RUNNER_TEMP/live.sql"
    echo
    echo 'COMMIT; PRAGMA foreign_key_check; SELECT EXISTS(SELECT 1 FROM sources);'
  } | sqlite3 -safe -bail "$RUNNER_TEMP/live.db")
  if [[ "$valid" != 1 ]]; then
    echo "Refusing to sync against an empty or inconsistent D1 export." >&2
    exit 1
  fi
  uv run --no-sync oph compile --previous "$RUNNER_TEMP/live.db" "${baseline_args[@]}"
  cat build/d1-reserve.sql build/d1.sql > "$RUNNER_TEMP/sync.sql"
fi

if [[ -s "$RUNNER_TEMP/sync.sql" ]]; then
  "$wrangler" d1 execute DB --config "$config" --remote --yes --file "$RUNNER_TEMP/sync.sql"
fi
"$wrangler" deploy --config "$config"
"$wrangler" pages deploy dist --cwd web --project-name oph-changelog --branch main
