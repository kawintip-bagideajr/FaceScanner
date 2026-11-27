from __future__ import annotations

import ssl

from cryptography import x509

from app.tls import cert_paths, make_certs


def test_make_certs_chain_verifies(tmp_path):
    r = make_certs(tmp_path, ["gate-server.local"])
    assert r["new_ca"] and "localhost" in r["hosts"] and "gate-server.local" in r["hosts"]
    crt, key = cert_paths(tmp_path)
    server = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    server.load_cert_chain(str(crt), str(key))  # คู่กุญแจตรงกัน
    leaf = x509.load_pem_x509_certificate(crt.read_bytes())
    san = leaf.extensions.get_extension_for_class(x509.SubjectAlternativeName).value
    assert "gate-server.local" in san.get_values_for_type(x509.DNSName)
    ca = x509.load_pem_x509_certificate((tmp_path / "tls" / "ca.crt").read_bytes())
    leaf.verify_directly_issued_by(ca)
    # สั่งซ้ำ: ใช้ CA เดิม (เครื่องครูไม่ต้องติดตั้งใหม่)
    again = make_certs(tmp_path)
    assert not again["new_ca"]
    assert (tmp_path / "tls" / "ca.crt").read_bytes() == ca.public_bytes(__import__("cryptography").hazmat.primitives.serialization.Encoding.PEM)


def test_security_headers(env):
    c, _ = env
    r = c.get("/")
    assert r.headers["x-frame-options"] == "DENY" and "frame-ancestors 'none'" in r.headers["content-security-policy"]
    assert c.get("/api/v1/setup/status").headers["cache-control"] == "no-store"
    assert c.get("/ca.crt").status_code == 404  # ยังไม่ได้สร้างใบรับรองใน data ของการทดสอบ


def test_refresh_when_ip_changes(tmp_path, monkeypatch):
    import app.tls as tls
    monkeypatch.setattr(tls, "local_names", lambda: ["localhost", "127.0.0.1", __import__("socket").gethostname(), "192.168.1.108"])
    make_certs(tmp_path)
    assert tls.refresh_reason(tmp_path) is None
    ca_before = (tmp_path / "tls" / "ca.crt").read_bytes()
    # DHCP ให้ IP ใหม่ -> ต้องออกใบรับรองเครื่องใหม่ แต่ CA เดิม (เครื่องครูไม่ต้องติดตั้งใหม่)
    monkeypatch.setattr(tls, "local_names", lambda: ["localhost", "127.0.0.1", __import__("socket").gethostname(), "192.168.1.120"])
    assert "192.168.1.120" in tls.refresh_reason(tmp_path)
    make_certs(tmp_path)
    assert tls.refresh_reason(tmp_path) is None
    assert (tmp_path / "tls" / "ca.crt").read_bytes() == ca_before


def test_server_address_for_teachers(env):
    from tests.conftest import login
    c, _ = env
    r = c.get("/api/v1/admin/server-address", headers=login(c, "admin"))
    assert r.status_code == 200 and r.json()["urls"][0].startswith("http")
    assert c.get("/api/v1/admin/server-address", headers=login(c, "t41")).status_code == 403
