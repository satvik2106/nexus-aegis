#!/usr/bin/env bash
# Scans this repository with Trivy (dependencies, misconfiguration, secrets) and Semgrep (static analysis),
# and writes a CycloneDX SBOM. Results land in security-reports/ and can be imported on the Cyber Defense page.
# Source code is never uploaded: both tools run locally in containers (they download rules and CVE data).
set -euo pipefail
cd "$(dirname "$0")/.."
export MSYS_NO_PATHCONV=1
ROOT="$(pwd -W 2>/dev/null || pwd)"
OUT=security-reports
mkdir -p "$OUT"
TRIVY_IMAGE="${TRIVY_IMAGE:-aquasec/trivy:0.66.0}"
SEMGREP_IMAGE="${SEMGREP_IMAGE:-semgrep/semgrep:1.140.0}"
SKIP="--skip-dirs **/node_modules --skip-dirs **/.next --skip-dirs security-reports --skip-files .env"

trivy() {
  docker run --rm -v "$ROOT:/src:ro" -v "$ROOT/$OUT:/out" -v nexus-trivy-cache:/root/.cache "$TRIVY_IMAGE" "$@"
}

echo "Trivy: vulnerabilities, misconfiguration, secrets"
trivy fs --quiet --scanners vuln,misconfig,secret $SKIP --format json --output /out/trivy.json /src
echo "Trivy: CycloneDX SBOM"
trivy fs --quiet $SKIP --format cyclonedx --output /out/sbom.cdx.json /src
echo "Semgrep: static analysis"
docker run --rm -v "$ROOT:/src:ro" -v "$ROOT/$OUT:/out" "$SEMGREP_IMAGE" semgrep scan --metrics=off --quiet \
  --config p/python --config p/typescript --config p/secrets --config p/dockerfile \
  --exclude node_modules --exclude .next --exclude security-reports --exclude .env --json --output /out/semgrep.json /src

echo "Wrote $OUT/trivy.json, $OUT/semgrep.json and $OUT/sbom.cdx.json"
