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
