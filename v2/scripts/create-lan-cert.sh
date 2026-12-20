#!/bin/sh
set -eu

if [ "$#" -ne 1 ]; then
    echo "Usage: $0 <private-lan-ipv4>" >&2
    exit 2
fi

ip=$1
case "$ip" in
    *[!0-9.]*|'') echo "Expected a private IPv4 address" >&2; exit 2 ;;
esac
case "$ip" in
    10.*|192.168.*|172.16.*|172.17.*|172.18.*|172.19.*|172.2[0-9].*|172.3[01].*) ;;
    *) echo "Refusing to create a LAN certificate for a non-private address" >&2; exit 2 ;;
esac

docker compose exec -T -e "CERT_IP=$ip" ai-gateway sh -eu -c '
    umask 077
    mkdir -p /data/tls
    openssl req -x509 -newkey rsa:3072 -sha256 -nodes -days 825 \
        -keyout /data/tls/gateway-key.pem \
        -out /data/tls/gateway-cert.pem \
        -subj "/CN=$CERT_IP" \
        -addext "subjectAltName=IP:$CERT_IP,IP:127.0.0.1,DNS:localhost" \
        -addext "basicConstraints=critical,CA:TRUE" \
        -addext "keyUsage=critical,digitalSignature,keyEncipherment,keyCertSign"
    chmod 600 /data/tls/gateway-key.pem
    chmod 644 /data/tls/gateway-cert.pem
    openssl x509 -in /data/tls/gateway-cert.pem -noout -subject -ext subjectAltName -fingerprint -sha256
'
