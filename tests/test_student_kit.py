"""Distribution boundaries. The tests never use the operator's local configuration."""

import ssl

import pytest

from tools.build_student import launcher, public_config


@pytest.mark.parametrize(
    "endpoint",
    [
        "http://10.0.0.4:8443",
        "https://10.0.0.4:8443/?token=invalid",
        "https://10.0.0.4:22",
        "https://127.0.0.1:8443",
        "https://public.invalid:8443",
        "https://10.0.0.4:8443\nother",
    ],
)
def test_reject_other_destinations(tmp_path, endpoint):
    (tmp_path / "server.txt").write_text(endpoint)
    with pytest.raises(ValueError):
        public_config(tmp_path)


def test_single_public_certificate_only(tmp_path):
    (tmp_path / "server.txt").write_text("https://10.0.0.4:8443/")
    (tmp_path / "admin.json").write_text("not for distribution")
    path = tmp_path / "pilot.pem"
    pem = ssl.DER_cert_to_PEM_cert(b"dummy")
    for extra in (pem, "-----BEGIN PRIVATE KEY-----\n", "unexpected"):
        path.write_text(pem + extra)
        with pytest.raises(ValueError, match="单张公开证书"):
            public_config(tmp_path)
    path.write_text(pem)
    with pytest.raises(ssl.SSLError):
        public_config(tmp_path)


@pytest.mark.parametrize("mode", ["panel", "dsh"])
def test_entry_point_uses_only_private_runtime(mode):
    cmd = launcher(mode).decode("ascii")
    assert 'pushd "%~dp0"' in cmd
    assert (
        f'"app\\runtime\\python.exe" -I -B -S -X utf8 "app\\tools\\student_start.py" {mode}\r\n' in cmd
    )
    assert "%*" not in cmd and "powershell" not in cmd.lower()
