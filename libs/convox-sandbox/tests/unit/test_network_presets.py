from __future__ import annotations

import re

import pytest
from convox_sandbox import CreateSandboxFromSnapshotParams, network

PRESETS = {
    name: value
    for name, value in vars(network).items()
    if name.isupper() and name != "MAX_DOMAINS" and isinstance(value, tuple)
}
HOST = re.compile(r"^(?=.{1,253}$)([a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z][a-z0-9-]*[a-z0-9]$")


def test_every_preset_is_a_list_of_plain_hosts() -> None:
    assert len(PRESETS) >= 15
    for name, hosts in PRESETS.items():
        assert hosts, name
        assert len(set(hosts)) == len(hosts), name
        for host in hosts:
            assert HOST.match(host), f"{name}: {host}"


def test_all_presets_fit_in_one_allow_list() -> None:
    combined = network.combine(*PRESETS.values())
    assert len(combined) <= network.MAX_DOMAINS


def test_combine_keeps_order_and_drops_duplicates() -> None:
    assert network.combine(network.PYPI, ["PyPI.org ", "api.openai.com"]) == [
        "pypi.org",
        "files.pythonhosted.org",
        "api.openai.com",
    ]


def test_combine_refuses_too_many_hosts() -> None:
    with pytest.raises(ValueError, match="at most 50"):
        network.combine([f"h{i}.example.com" for i in range(51)])


def test_presets_go_straight_into_create_params() -> None:
    params = CreateSandboxFromSnapshotParams(domain_allow_list=network.combine(network.NPM, network.GITHUB))
    assert params.domain_allow_list is not None
    assert "registry.npmjs.org" in params.domain_allow_list
