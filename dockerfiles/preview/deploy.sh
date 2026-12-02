#!/bin/sh
# Deploy (or delete) the dashboard preview of a pull request on Cloudflare.
#
# ext-theme and readthedocs-ext use the branch with the same name if it
# exists, otherwise main. Set GITHUB_TOKEN to include readthedocs-ext.
# Cloudflare access comes from CLOUDFLARE_API_TOKEN or `wrangler login`.
#
# Usage: dockerfiles/preview/deploy.sh <pull request number> [branch]
#        dockerfiles/preview/deploy.sh --delete <pull request number>
set -eu
cd "$(dirname "$0")"

npm install --no-package-lock --no-audit --no-fund

if [ "$1" = "--delete" ]; then
    npx wrangler delete --name "rtd-preview-pr-$2" --force
    exit 0
fi

branch="${2:-$(git rev-parse --abbrev-ref HEAD)}"

# Never wait on a hidden password prompt for the private repository.
export GIT_TERMINAL_PROMPT=0
auth="${GITHUB_TOKEN:+x-access-token:$GITHUB_TOKEN@}"
ref() {
    if git ls-remote --exit-code --heads "https://${auth}github.com/readthedocs/$1" "$branch" >/dev/null 2>&1; then
        echo "$branch"
    else
        echo main
    fi
}
ext_theme_ref="$(ref ext-theme)"
ext_ref="$(ref readthedocs-ext)"
echo "ext-theme: $ext_theme_ref, readthedocs-ext: $ext_ref"

# Build from committed files only, so nothing local ends up in the image.
# Cloudflare Containers run linux/amd64.
git -C ../.. archive --format=tar HEAD | docker build \
    --file dockerfiles/preview/Dockerfile \
    --platform linux/amd64 \
    --build-arg EXT_THEME_REF="$ext_theme_ref" \
    --build-arg EXT_REF="$ext_ref" \
    --secret id=github_token,env=GITHUB_TOKEN \
    --tag rtd-preview \
    -

# The container is named after the Worker, and only the config file can set that.
sed "s/^name = .*/name = \"rtd-preview-pr-$1\"/" wrangler.toml > wrangler.deploy.toml
npx wrangler deploy --config wrangler.deploy.toml
