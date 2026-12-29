#!/bin/bash
# Run once in the release directory, after the fresh three-account HTTPS test.
set -euo pipefail
umask 027
[[ $EUID == 0 && $# == 1 && "$1" == "$(hostname)" ]] || exit 2
[[ -f /run/ember-demo-init/accounts.json && ! -e /etc/ember-demo/synthetic ]]
app=/opt/ember-demo/app
install -m 0644 pilot_password.py "$app/tools/"
install -d -m 0755 "$app/examples/rainfall-clean"
install -m 0644 rainfall-clean/{SKILL.md,clean.py,sample.csv} "$app/examples/rainfall-clean/"
install -m 0644 seed.py "$app/examples/"
cd "$app"
sed -i -e 's/<title>课题组/<title>校内模拟课题组/' \
    -e '/^<body>/a\  <div role="note" style="padding:5px 12px;text-align:center;color:#813814;background:#fff0dd;font-size:13px">校内模拟环境 · 仅使用合成数据，请勿上传真实资料</div>' ember/static/index.html
systemctl restart ember-demo-vault.service ember-demo.service ember-demo-tls.service
curl -fsS --retry 12 --retry-connrefused --retry-delay 1 --noproxy '*' http://127.0.0.1:8766/health
runuser -u demo-api -g demo-seal -- .venv/bin/python -B examples/seed.py < /run/ember-demo-init/accounts.json
runuser -u demo-api -g demo-seal -- .venv/bin/python -B -c '
import sqlite3
db=sqlite3.connect("file:/srv/ember-demo/ember.sqlite3?mode=ro", uri=True)
assert db.execute("pragma integrity_check").fetchall()==[("ok",)]
assert db.execute("pragma foreign_key_check").fetchall()==[]
assert db.execute("select count(*) from sessions").fetchone()==(0,)
assert db.execute("select count(*) from mcp_tokens").fetchone()==(0,)
print(db.execute("select id from instance").fetchone()[0])
' >/run/ember-demo-init/instance
chmod 0751 /etc/ember-demo
install -m 0640 -g demo-seal /run/ember-demo-init/instance /etc/ember-demo/synthetic
runuser -u demo-api -g demo-seal -- .venv/bin/python -B -m tools.pilot_password --help
runuser -u demo-api -- test ! -r /etc/ember-demo/pilot.key
runuser -u demo-gateway -- test ! -r /srv/ember-demo/ember.sqlite3
systemctl is-active ember-demo{,-vault,-tls}.service
# Only the temporary files created for this new pilot. Real users choose fresh passwords.
unlink /run/ember-demo-init/accounts.json
unlink /run/ember-demo-init/instance
rmdir /run/ember-demo-init
