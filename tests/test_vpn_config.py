"""Synthetic adapter data only. No live connections."""

import socket
from types import SimpleNamespace

import pytest

from tools import field_outage


def test_adapter_requires_explicit_interface_and_prefix(monkeypatch):
    def row(address):
        return SimpleNamespace(family=socket.AF_INET, address=address)

    interfaces = {
        "other": [row("192.0.2.1")],
        "lab": [row("192.0.20.8"), row("192.0.2.42")],
    }
    monkeypatch.setattr(field_outage.psutil, "net_if_addrs", lambda: interfaces)
    monkeypatch.delenv("EMBER_VPN_ADAPTER", raising=False)
    monkeypatch.delenv("EMBER_VPN_PREFIX", raising=False)
    assert field_outage.adapter() is None
    monkeypatch.setenv("EMBER_VPN_ADAPTER", "lab")
    assert field_outage.adapter() is None
    monkeypatch.setenv("EMBER_VPN_PREFIX", "192.0.2")
    assert field_outage.adapter() == "192.0.2.42"
    monkeypatch.setenv("EMBER_VPN_ADAPTER", "absent")
    assert field_outage.adapter() is None


@pytest.mark.parametrize("bad", ["192.0", "192.0.2.", "192.0.*", "192.0.256", "192.00.2", "192.0.2.0/24"])
def test_malformed_prefix_cannot_select_an_adapter(monkeypatch, bad):
    monkeypatch.setenv("EMBER_VPN_ADAPTER", "lab")
    monkeypatch.setenv("EMBER_VPN_PREFIX", bad)
    with pytest.raises(ValueError, match="EMBER_VPN_PREFIX"):
        field_outage.adapter()
