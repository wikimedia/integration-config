set -euo pipefail +x

# When Zuul sets CACHE_PROXY_NPM_URL and integration-cache-proxy passes its
# health check, write an npm userconfig that makes the proxy npm's registry.
# Otherwise write none, so npm uses registry.npmjs.org and the job loads Castor.
# T444894

if [ -z "${CACHE_PROXY_NPM_URL:-}" ]; then
    exit 0
fi

# Only /cache is shared with the build container.  npm ignores a userconfig
# that does not exist, so a path elsewhere would quietly skip the proxy.
case "${npm_config_userconfig:-}" in
    /cache/*) ;;
    *)
        echo "npm_config_userconfig must be under /cache, got '${npm_config_userconfig:-}'"
        exit 1
        ;;
esac

# npm_config_registry overrides the userconfig and would defeat the fallback.
if [ -n "${npm_config_registry:-}" ]; then
    echo "CACHE_PROXY_NPM_URL requires npm_config_registry to be unset"
    exit 1
fi

# The Castor load deletes anything in /cache that the central cache lacks, so
# it would delete the userconfig.  The load is skipped only with
# CASTOR_DISABLED=1.
if [ "${CASTOR_DISABLED:-}" != 1 ]; then
    echo "CACHE_PROXY_NPM_URL requires CASTOR_DISABLED=1"
    exit 1
fi

# Builds run as nobody, which owns the cache directory.
in_cache() {
    docker run --rm -i \
        --user=nobody \
        --volume "$WORKSPACE/cache:/cache" \
        --env npm_config_userconfig \
        --label "jenkins.job=$JOB_NAME" \
        --label "jenkins.build=$BUILD_NUMBER" \
        docker-registry.wikimedia.org/bookworm:latest \
        sh -c "$1"
}

# The proxy serves /health next to /npm/.
health_url="${CACHE_PROXY_NPM_URL%/}"
health_url="${health_url%/npm}/health"

if ! curl --fail --silent --show-error --max-time 5 --output /dev/null "$health_url"; then
    echo "integration-cache-proxy failed its health check, so npm uses registry.npmjs.org and the job loads Castor"
    # A userconfig left by an earlier build would make the job skip Castor.
    # shellcheck disable=SC2016
    in_cache 'rm -f "$npm_config_userconfig"'
    exit 0
fi

echo "Pointing npm at ${CACHE_PROXY_NPM_URL}"

# shellcheck disable=SC2016
printf 'registry=%s\n' "$CACHE_PROXY_NPM_URL" | in_cache 'mkdir -p "$(dirname "$npm_config_userconfig")" && cat > "$npm_config_userconfig"'
