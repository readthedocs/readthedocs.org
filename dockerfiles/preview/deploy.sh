#!/bin/sh
# Deploy (or remove) the dashboard preview of a pull request on Cloudflare.
#
# Needs CLOUDFLARE_API_TOKEN and CLOUDFLARE_ACCOUNT_ID, and GITHUB_TOKEN to
# include readthedocs-ext. Run from the repository root.
#
# Usage: dockerfiles/preview/deploy.sh <pr number> <branch>
#        dockerfiles/preview/deploy.sh --delete <pr number>
set -eu

cd dockerfiles/preview
npm install --silent --no-audit --no-fund
cd ../..
wrangler="dockerfiles/preview/node_modules/.bin/wrangler"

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
