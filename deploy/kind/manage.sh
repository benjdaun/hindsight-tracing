#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/../.."
export KUBECONFIG="$PWD/.local/kind-config"
export KIND_EXPERIMENTAL_PROVIDER=docker
name=hindsight
node=kindest/node:v1.35.0@sha256:452d707d4862f52530247495d180205e029056831160e22870e37e3f6c1ac31f
tls=.local/kind-tls
mkdir -p .local
k() { kubectl --context "kind-$name" -n hindsight "$@"; }
check_owner() {
  [[ -f .local/kind-owner && -s "$KUBECONFIG" ]] || {
    echo "Cluster ownership unknown. This checkout only manages its own hindsight cluster." >&2
    exit 1
  }
  [[ "$(docker inspect --format '{{.Id}}' hindsight-control-plane)" == "$(cat .local/kind-owner)" ]] ||
    { echo "This is a different cluster. Refusing to modify it." >&2; exit 1; }
}
case "${1:-up}" in
  down)
    check_owner
    kind delete cluster --name "$name" --kubeconfig "$KUBECONFIG"
    exit ;;
  status)
    check_owner
    k get pod,service -o wide
    exit ;;
  up) ;;
  *) echo "usage: $0 {up|down|status}" >&2; exit 2 ;;
esac
if kind get clusters | grep -Fxq "$name"; then
  check_owner
else
  kind create cluster --name "$name" --kubeconfig "$KUBECONFIG" --config deploy/kind/cluster.yaml --image "$node" --wait 120s
  docker inspect --format '{{.Id}}' hindsight-control-plane > .local/kind-owner
fi
k wait --for=condition=Ready nodes --all --timeout=120s
deploy/kind/certs.sh "$tls"
for img in jaegertracing/all-in-one:1.76.0 otel/opentelemetry-collector:0.123.0; do
  docker image inspect "$img" >/dev/null 2>&1 || docker pull "$img"
done
images=(hindsight-control:dev hindsight-app:dev jaegertracing/all-in-one:1.76.0 otel/opentelemetry-collector:0.123.0)
# Docker Desktop may cache only one platform of a manifest list.
# Import the native platform, avoiding kind's --all-platforms import.
platform=$(docker image inspect --format '{{.Os}}/{{.Architecture}}' hindsight-app:dev)
for target in $(kind get nodes --name "$name"); do
  docker image save --platform "$platform" "${images[@]}" |
    docker exec -i "$target" ctr --namespace=k8s.io images import --platform "$platform" -
done
k create namespace hindsight --dry-run=client -o yaml | k apply -f -
for role in agent coordinator; do
  k create secret generic "$role-tls" --dry-run=client -o yaml \
    --from-file=ca.crt="$tls/ca.crt" --from-file=tls.key="$tls/$role.key" \
    --from-file=tls.crt="$tls/$role.crt" | k apply -f -
done
k create configmap collector-config --from-file=config.yaml=deploy/collector.yaml --dry-run=client -o yaml | k apply -f -
deploy/kind/render.sh | k apply -f -
# Reload the dev tags and TLS/config only when their underlying content changes.
rev=$({ docker image inspect --format '{{.Id}}' "${images[@]}"; cat "$tls"/*.crt deploy/collector.yaml; } | shasum -a 256 | cut -c1-16)
if [[ -s .local/kind-revision && "$(cat .local/kind-revision)" != "$rev" ]]; then
  k rollout restart deployment/coordinator deployment/collector deployment/orders deployment/inventory deployment/gateway
fi
for role in coordinator collector jaeger orders inventory gateway; do
  k rollout status "deployment/$role" --timeout=120s
done
# A Deployment can report success while previous replicas still serve
# existing HTTP connections. Their trace history disappears at exit.
# Only gate the demo checks, never business traffic, on their retirement.
deadline=$((SECONDS + 120))
while true; do
  retiring=$(k get pods -l hindsight=sidecar -o go-template='{{range .items}}{{if .metadata.deletionTimestamp}}{{.metadata.name}} {{end}}{{end}}')
  [[ -z "$retiring" ]] && break
  if (( SECONDS >= deadline )); then
    echo "Still retiring sidecars: $retiring" >&2
    exit 1
  fi
  sleep 1
done
echo "$rev" >.local/kind-revision
k get pod -o wide
