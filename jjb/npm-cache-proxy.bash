set -euo pipefail +x

# When Zuul sets CACHE_PROXY_NPM_URL and integration-cache-proxy passes its
# health check, write an npm userconfig that makes the proxy npm's registry.
# Otherwise write none, so npm uses registry.npmjs.org and the job loads Castor.
# With CACHE_PROXY_NO_FALLBACK=1 the build fails instead.  T444894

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

proxy_healthy() {
    curl --fail --silent --show-error --max-time 5 --output /dev/null "$health_url"
}

if ! proxy_healthy; then
    if [ "${CACHE_PROXY_NO_FALLBACK:-}" != 1 ]; then
        echo "integration-cache-proxy failed its health check, so npm uses registry.npmjs.org and the job loads Castor"
        # A userconfig left by an earlier build would make the job skip Castor.
        # shellcheck disable=SC2016
        in_cache 'rm -f "$npm_config_userconfig"'
        exit 0
    fi
    # CACHE_PROXY_NO_FALLBACK=1 is for jobs that measure the proxy, where a
    # build without the proxy is wasted.  Retry once so a blip does not fail
    # the build.  T445734
    sleep 5
    if ! proxy_healthy; then
        echo "integration-cache-proxy failed its health check twice, so this cache proxy trial build is stopping. This job only evaluates the proxy, so the failure doesn't affect your change. T445734"
        exit 1
    fi
fi

echo "Pointing npm at ${CACHE_PROXY_NPM_URL}"

# shellcheck disable=SC2016
printf 'registry=%s\n' "$CACHE_PROXY_NPM_URL" | in_cache 'mkdir -p "$(dirname "$npm_config_userconfig")" && cat > "$npm_config_userconfig"'
