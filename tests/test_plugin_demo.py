"""The desktop demo reuses only engines, never campus users or tool preferences."""

import csv
from contextlib import closing
from statistics import mean

from tools.paper_check import ENGINE, PAPER_CHECK
from tools.plugin_demo import demo
from tools.plugin_host import PluginHost


def test_demo_is_private_and_contains_a_reproducible_discrepancy(tmp_path):
    member = ("alice", "lab", "only-for-this-test")
    home = tmp_path / "local"
    # Only the discovery check needs a directory. This test never starts an executable.
    (home / "plugins" / PAPER_CHECK.id / ENGINE.version).mkdir(parents=True)
    with closing(PluginHost(home)) as campus:
        campus.request(
            *member,
            {"action": "enable", "plugin": PAPER_CHECK.id, "version": ENGINE.version, "enabled": True},
            None,
        )
        with demo(tmp_path) as (bridge, passwords, samples):
            assert bridge.server_address[0] == "127.0.0.1"
            assert bridge.plugins.root.is_relative_to(tmp_path / ".tmp")
            assert bridge.plugins.engine_root == home / "plugins"
            assert len(set(passwords.values())) == 3
            assert all(len(password) >= 12 for password in passwords.values())
            catalog = bridge.plugins.request(*member, {"action": "list"}, bridge.upstream)
            tool = next(p for p in catalog["plugins"] if p["id"] == PAPER_CHECK.id)
            assert tool["installed"] and not tool["enabled"]
            with (samples / "核对清单.csv").open(encoding="utf-8-sig") as stream:
                (claim,) = csv.DictReader(stream)
            with (samples / claim["文件"]).open(encoding="utf-8-sig") as stream:
                values = [float(row["response"]) for row in csv.DictReader(stream)]
            assert claim["区域"] == "B2:B5" and claim["均值"] == "3.50" and mean(values) == 2.5
        catalog = campus.request(*member, {"action": "list"}, None)
        assert any(p["id"] == PAPER_CHECK.id and p["enabled"] for p in catalog["plugins"])
