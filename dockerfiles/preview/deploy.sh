#!/bin/sh
# Deploy (or remove) the dashboard preview of a pull request on Cloudflare.
#
# Uses CLOUDFLARE_API_TOKEN, or your `wrangler login` session. The account
# comes from CLOUDFLARE_ACCOUNT_ID, or your first account in `wrangler whoami`.
# Set GITHUB_TOKEN to include readthedocs-ext. Run from the repository root.
#
# Usage: dockerfiles/preview/deploy.sh <pr number> <branch>
#        dockerfiles/preview/deploy.sh --delete <pr number>
set -eu

cd dockerfiles/preview
npm install --silent --no-audit --no-fund
cd ../..
wrangler="dockerfiles/preview/node_modules/.bin/wrangler"

if [ -z "${CLOUDFLARE_ACCOUNT_ID:-}" ]; then
    CLOUDFLARE_ACCOUNT_ID="$("$wrangler" whoami --json | node -e '
        let json = "";
        process.stdin.on("data", (data) => (json += data));
        process.stdin.on("end", () => console.log(JSON.parse(json).accounts[0].id));
    ')"
    export CLOUDFLARE_ACCOUNT_ID
fi

if [ "$1" = "--delete" ]; then
    "$wrangler" delete --name "rtd-preview-pr-$2" --force
    exit 0
fi

pr="$1"
branch="$2"
name="rtd-preview-pr-$pr"
image="$name:$(git rev-parse --short HEAD)"

# Cloudflare Containers run linux/amd64 images.
dockerfiles/preview/build.sh "$branch" "$image" --platform linux/amd64
"$wrangler" containers push "$image"

cat > dockerfiles/preview/wrangler.json <<JSON
{
  "name": "$name",
  "main": "worker.js",
  "compatibility_date": "2026-11-01",
  "workers_dev": true,
  "containers": [
    {
      "class_name": "Preview",
      "image": "registry.cloudflare.com/$CLOUDFLARE_ACCOUNT_ID/$image",
      "instance_type": "standard-1",
      "max_instances": 1
    }
  ],
  "durable_objects": {
    "bindings": [{ "name": "PREVIEW", "class_name": "Preview" }]
  },
  "migrations": [{ "tag": "v1", "new_sqlite_classes": ["Preview"] }]
}
JSON
"$wrangler" deploy --config dockerfiles/preview/wrangler.json
