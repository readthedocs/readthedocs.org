#!/bin/sh
# Build the dashboard preview image for the current readthedocs.org checkout.
#
# ext-theme and readthedocs-ext use the branch with the same name if it
# exists, otherwise main. Set GITHUB_TOKEN to include readthedocs-ext.
#
# Usage: dockerfiles/preview/build.sh [branch] [image tag] [docker build options]
set -eu

branch="${1:-$(git rev-parse --abbrev-ref HEAD)}"
tag="${2:-rtd-preview}"
shift $(( $# < 2 ? $# : 2 ))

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
echo "readthedocs.org: $branch, ext-theme: $ext_theme_ref, readthedocs-ext: $ext_ref"

# Build from committed files only, so nothing local (settings, .env files,
# media) ends up in the image.
git archive --format=tar HEAD | docker build \
    -f dockerfiles/Dockerfile.preview \
    --build-arg EXT_THEME_REF="$ext_theme_ref" \
    --build-arg EXT_REF="$ext_ref" \
    --secret id=github_token,env=GITHUB_TOKEN \
    -t "$tag" \
    "$@" -
