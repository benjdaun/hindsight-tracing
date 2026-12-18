#!/usr/bin/env bash
# Short-lived local demo CA, separate server and client certificates.
set -euo pipefail
umask 077
mkdir -p "$1"
cd "$1"
if [[ -s agent.crt && -s coordinator.crt && -s ca.crt && -s agent.key && -s coordinator.key ]] &&
    openssl x509 -in agent.crt -checkend 86400 -noout >/dev/null &&
    openssl x509 -in coordinator.crt -checkend 86400 -noout >/dev/null; then exit 0; fi
openssl req -new -newkey ec -pkeyopt ec_paramgen_curve:prime256v1 -nodes -x509 -sha256 \
  -days 30 -keyout ca.key -out ca.crt -subj /CN=Hindsight-local-CA \
  -addext 'basicConstraints=critical,CA:TRUE' -addext 'keyUsage=critical,keyCertSign,cRLSign'
for role in coordinator agent; do
  openssl req -new -newkey ec -pkeyopt ec_paramgen_curve:prime256v1 -nodes \
      -keyout "$role.key" -out "$role.csr" -subj "/CN=$role"
  echo 'basicConstraints=critical,CA:FALSE' > "$role.ext"
  if [[ $role == coordinator ]]; then
    echo 'extendedKeyUsage=serverAuth' >> "$role.ext"
    echo 'subjectAltName=DNS:coordinator,DNS:coordinator.hindsight,DNS:coordinator.hindsight.svc,DNS:coordinator.hindsight.svc.cluster.local' >> "$role.ext"
  else
    echo 'extendedKeyUsage=clientAuth' >> "$role.ext"
  fi
  openssl x509 -req -in "$role.csr" -CA ca.crt -CAkey ca.key -CAcreateserial \
    -days 29 -sha256 -out "$role.crt" -extfile "$role.ext"
done
