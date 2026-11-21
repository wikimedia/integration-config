set -euo pipefail +x

# Composer reads its repositories only from a config file.  When Zuul sets
# CACHE_PROXY_COMPOSER_URL and integration-cache-proxy passes its health check,
# write a config into COMPOSER_HOME that sends every package through the proxy.
# Otherwise write none, so Composer uses packagist.org and the job loads Castor.
# With CACHE_PROXY_NO_FALLBACK=1 the build fails instead.  T444738

if [ -z "${CACHE_PROXY_COMPOSER_URL:-}" ]; then
    exit 0
fi

# Only /cache is shared with the build container, so a COMPOSER_HOME elsewhere
# would never be read and Composer would quietly fall back to packagist.org.
case "${COMPOSER_HOME:-}" in
    /cache/*) ;;
    *)
        echo "COMPOSER_HOME must be under /cache, got '${COMPOSER_HOME:-}'"
        exit 1
        ;;
esac

# The Castor load deletes anything in /cache that the central cache lacks, so
# it would delete the config.  The load is skipped only with CASTOR_DISABLED=1.
if [ "${CASTOR_DISABLED:-}" != 1 ]; then
    echo "CACHE_PROXY_COMPOSER_URL requires CASTOR_DISABLED=1"
    exit 1
fi

# Builds run as nobody, which owns the cache directory.
in_cache() {
    docker run --rm -i \
        --user=nobody \
        --volume "$WORKSPACE/cache:/cache" \
        --env COMPOSER_HOME \
        --label "jenkins.job=$JOB_NAME" \
        --label "jenkins.build=$BUILD_NUMBER" \
        docker-registry.wikimedia.org/bookworm:latest \
        sh -c "$1"
}

# The proxy serves /health next to /composer.
health_url="${CACHE_PROXY_COMPOSER_URL%/composer}/health"

proxy_healthy() {
    curl --fail --silent --show-error --max-time 5 --output /dev/null "$health_url"
}

if ! proxy_healthy; then
    if [ "${CACHE_PROXY_NO_FALLBACK:-}" != 1 ]; then
        echo "integration-cache-proxy failed its health check, so Composer uses packagist.org and the job loads Castor"
        # A config left by an earlier build would make the job skip Castor.
        # shellcheck disable=SC2016
        in_cache 'rm -f "$COMPOSER_HOME/config.json"'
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

# The proxy is plain http.  Turning off notify-on-install stops Composer from
# reporting each install to packagist.org.
config=$(cat <<JSON
{
    "config": {
        "secure-http": false,
        "notify-on-install": false
    },
    "repositories": [
        {
            "name": "cache-proxy",
            "type": "composer",
            "url": "${CACHE_PROXY_COMPOSER_URL}"
        },
        {
            "packagist": false
        }
    ]
}
JSON
)

echo "Pointing Composer at ${CACHE_PROXY_COMPOSER_URL}"

# shellcheck disable=SC2016
printf '%s\n' "$config" | in_cache 'mkdir -p "$COMPOSER_HOME" && cat > "$COMPOSER_HOME/config.json"'
