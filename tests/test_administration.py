from contextlib import closing

import pytest
from fastapi.testclient import TestClient

from ember.administration import administer, bootstrap, owner
from ember.app import create_app
from ember.core import connect
from ember.demo import authenticate
from ember.identity import register


def test_non_demo_provisioning(tmp_path):
    app = create_app(tmp_path)
    password = "local_example_only"
    bootstrap(tmp_path, "operator", "运维", password)
    with pytest.raises(ValueError):
        bootstrap(tmp_path, "again", "二次初始化", password)
    for member, kind in (("owner1", "research"), ("owner2", "research"), ("admin", "admin")):
        administer(
            tmp_path, "operator", password, register, member, member, kind, password, "user-" + member
        )
    for actor, member in (("owner1", "owner1"), ("operator", "admin")):
        with pytest.raises(ValueError):
            administer(tmp_path, actor, password, owner, "new", "人工课题", member)
    for member, login in (("second", "OWNER1"), ("User-Owner1", "second"), ("ADMIN", "another")):
        with pytest.raises(ValueError, match="绑定冲突"):
            administer(
                tmp_path, "operator", password, register, member, "同名", "research", password, login
            )
    administer(tmp_path, "operator", password, owner, "new", "人工课题", "owner1", True, True)
    with TestClient(app) as client:
        one = authenticate(client, "user-owner1", password)
        me = client.get("/api/me", headers=one).json()
        assert me["id"] == "owner1"
        assert set(me["projects"][0]["roles"]) == {"member", "owner", "mentor", "reviewer"}
        administer(tmp_path, "operator", password, owner, "new", "人工课题", "owner2")
        assert client.get("/api/projects/new/grants", headers=one).status_code == 403
    with closing(connect(tmp_path)) as db:
        assert db.execute("SELECT COUNT(*) FROM memberships WHERE role='owner'").fetchone()[0] == 1
        assert db.execute("SELECT COUNT(*) FROM audit WHERE action='project.owner'").fetchone()[0] == 2
