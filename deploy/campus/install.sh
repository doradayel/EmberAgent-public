#!/bin/bash
# Fresh synthetic instance only. Run with sudo from the prepared release directory.
set -euo pipefail
umask 027
[[ $EUID == 0 && $# == 1 && "$1" == "$(hostname)" ]] || exit 2
[[ -x app/.venv/bin/python && -x tools/nginx/usr/sbin/nginx && -f networks.conf ]]
[[ -d campus && -s pilot-ip ]]
ip=$(cat pilot-ip)
[[ $ip =~ ^[0-9.]+$ ]]
ip -o -4 addr show scope global | awk '{print $4}' | cut -d/ -f1 | grep -Fxq "$ip"
if ss -H -ltn '( sport = :8443 or sport = :8766 )' | grep -q .; then
    echo 'Pilot port already in use' >&2
    exit 3
fi
for path in /srv/ember-demo /opt/ember-demo /etc/ember-demo /run/ember-demo-init /etc/systemd/system/ember-demo{,-tls,-vault}.service; do
    [[ ! -e $path && ! -L $path ]] || { echo "Existing path: $path"; exit 4; }
done
for name in demo-seal demo-api demo-vault demo-gateway; do
    if getent passwd "$name" || getent group "$name"; then exit 5; fi
done
groupadd --system demo-seal
for name in demo-api demo-vault; do
    useradd --system --gid demo-seal --no-create-home --home-dir /nonexistent --shell /usr/sbin/nologin "$name"
done
useradd --system --user-group --no-create-home --home-dir /nonexistent --shell /usr/sbin/nologin demo-gateway
install -d -m 0755 /opt/ember-demo
cp -a app /opt/ember-demo/
chown -Rh root:root /opt/ember-demo/app
chmod -R a+rX,go-w /opt/ember-demo/app
install -m 0755 tools/nginx/usr/sbin/nginx /opt/ember-demo/nginx
install -m 0755 tools/uv /opt/ember-demo/uv
install -d -o demo-api -g demo-seal -m 0750 /srv/ember-demo{,/candidates}
install -d -o demo-api -g demo-seal -m 0700 /srv/ember-demo/snapshots
install -d -o demo-vault -g demo-seal -m 0750 /srv/ember-demo/datasets
install -d -o root -g demo-gateway -m 0750 /etc/ember-demo
install -m 0644 networks.conf /etc/ember-demo/networks.conf
install -g demo-gateway -m 0640 campus/site.conf /etc/ember-demo/site.conf
# The campus gateway listener is opt-in and needs its own certificate.
install -g demo-gateway -m 0640 /dev/null /etc/ember-demo/forwarded.conf
sed "s/@PILOT_IP@/$ip/g" campus/nginx.conf >/etc/ember-demo/nginx.conf
chgrp demo-gateway /etc/ember-demo/nginx.conf
openssl req -x509 -newkey ec -pkeyopt ec_paramgen_curve:prime256v1 -nodes -sha256 -days 180 \
    -subj "/CN=EmberAgent synthetic pilot" -addext "subjectAltName=IP:$ip" \
    -addext 'basicConstraints=critical,CA:FALSE' -addext 'extendedKeyUsage=serverAuth' \
    -keyout /etc/ember-demo/pilot.key -out /etc/ember-demo/pilot.pem
chgrp demo-gateway /etc/ember-demo/pilot.{key,pem}
chmod 0640 /etc/ember-demo/pilot.{key,pem}
openssl x509 -in /etc/ember-demo/pilot.pem -noout -enddate -fingerprint -sha256
install -m 0644 campus/ember-demo{,-tls}.service /etc/systemd/system/
sed "s/@API_UID@/$(id -u demo-api)/" campus/ember-demo-vault.service >/etc/systemd/system/ember-demo-vault.service
chmod 0644 /etc/systemd/system/ember-demo-vault.service
systemctl daemon-reload
systemd-analyze verify ember-demo{,-vault,-tls}.service
install -d -m 0700 /run/ember-demo-init
cd /opt/ember-demo/app
runuser -u demo-api -g demo-seal -- .venv/bin/python -B -c '
import json
from pathlib import Path
from ember.app import initialize
from ember.demo import provision
root = Path("/srv/ember-demo")
initialize(root)
print(json.dumps(provision(root)))
' > /run/ember-demo-init/accounts.json
chmod 0600 /run/ember-demo-init/accounts.json
systemctl start ember-demo-vault.service ember-demo.service
curl -fsS --retry 10 --retry-connrefused --retry-delay 1 --noproxy '*' http://127.0.0.1:8766/health
runuser -u demo-api -g demo-seal -- .venv/bin/python -B -c '
import json, sys, httpx2
from ember.demo import sample
with httpx2.Client(base_url="http://127.0.0.1:8766",trust_env=False,timeout=30) as c:
    obj=sample(c, json.load(sys.stdin))
    print("Published", obj["version"], len(obj["files"]), "file")
' < /run/ember-demo-init/accounts.json
systemctl start ember-demo-tls.service
curl -fsS --retry 10 --retry-connrefused --retry-delay 1 --noproxy '*' --cacert /etc/ember-demo/pilot.pem "https://$ip:8443/health"
systemctl enable ember-demo{,-vault,-tls}.service
systemctl is-active ember-demo{,-vault,-tls}.service
