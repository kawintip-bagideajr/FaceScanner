"""ใบรับรอง https ของโรงเรียน (ไม่ต้องซื้อ ไม่ต้องมีอินเทอร์เน็ต)

สร้าง 2 ชั้น:
- ca.crt / ca.key   "ผู้ออกใบรับรองของโรงเรียน" อายุ 10 ปี ติดตั้ง ca.crt ในเครื่องครูครั้งเดียว
- server.crt / .key ใบรับรองของเครื่องเซิร์ฟเวอร์ อายุ 2 ปี ระบุชื่อเครื่องและ IP ที่ใช้เข้าเว็บ
  ถ้า IP เครื่องเซิร์ฟเวอร์เปลี่ยน สั่ง make-cert ใหม่ (ใช้ CA เดิม เครื่องครูไม่ต้องติดตั้งใหม่)

ca.key คือกุญแจที่ใช้ออกใบรับรอง ใครได้ไปจะปลอมเว็บที่เครื่องครูเชื่อได้ -> เก็บไว้ในเครื่องเซิร์ฟเวอร์เท่านั้น
"""
from __future__ import annotations

import ipaddress
import socket
from datetime import datetime, timedelta, timezone
from pathlib import Path

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID

CA_NAME = "FaceScanner School CA"


def tls_dir(data_dir: Path) -> Path:
    return data_dir / "tls"


def cert_paths(data_dir: Path) -> tuple[Path, Path] | None:
    d = tls_dir(data_dir)
    crt, key = d / "server.crt", d / "server.key"
    return (crt, key) if crt.exists() and key.exists() else None


def local_names() -> list[str]:
    """ชื่อเครื่องและ IP ทุกตัวของเครื่องนี้ (ที่ครูอาจพิมพ์เข้าเว็บ)"""
    names = {"localhost", "127.0.0.1", "::1"}
    host = socket.gethostname()
    names.update({host, host.lower()})
    try:
        for info in socket.getaddrinfo(host, None):
            ip = info[4][0].split("%")[0]
            if not ip.startswith("169.254.") and not ip.lower().startswith("fe80"):
                names.add(ip)
    except OSError:
        pass
    # IP ที่ใช้ออกเน็ต (เผื่อ getaddrinfo ไม่คืน IP ของ LAN)
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("10.255.255.255", 1))
            names.add(s.getsockname()[0])
    except OSError:
        pass
    return sorted(names)


def lan_addresses() -> list[str]:
    """IPv4 ที่เครื่องอื่นใช้เข้าเว็บได้ (ไม่รวม 127.x) เรียงวง LAN ของโรงเรียนก่อน"""
    ips = []
    for n in local_names():
        try:
            ip = ipaddress.ip_address(n)
        except ValueError:
            continue
        if ip.version == 4 and not ip.is_loopback:
            ips.append(ip)
    return [str(i) for i in sorted(ips, key=lambda i: (not i.is_private, str(i)))]


def refresh_reason(data_dir: Path) -> str | None:
    """เหตุผลที่ควรออกใบรับรองเครื่องใหม่ (IP เปลี่ยน / ใกล้หมดอายุ) หรือ None ถ้ายังใช้ได้"""
    paths = cert_paths(data_dir)
    if not paths or not (tls_dir(data_dir) / "ca.key").exists():
        return None
    cert = x509.load_pem_x509_certificate(paths[0].read_bytes())
    if cert.not_valid_after_utc - datetime.now(timezone.utc) < timedelta(days=30):
        return "ใกล้หมดอายุ"
    try:
        san = cert.extensions.get_extension_for_class(x509.SubjectAlternativeName).value
    except x509.ExtensionNotFound:
        return "ไม่มีรายชื่อเครื่อง"
    have = {str(v) for v in san.get_values_for_type(x509.IPAddress)} | set(san.get_values_for_type(x509.DNSName))
    missing = [h for h in lan_addresses() + [socket.gethostname()] if h not in have]
    return f"ที่อยู่ใหม่ {', '.join(missing)}" if missing else None


def _write_key(path: Path, key) -> None:
    path.write_bytes(key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                       serialization.NoEncryption()))


def _load_or_make_ca(d: Path) -> tuple[x509.Certificate, object, bool]:
    crt_p, key_p = d / "ca.crt", d / "ca.key"
    if crt_p.exists() and key_p.exists():
        return (x509.load_pem_x509_certificate(crt_p.read_bytes()),
                serialization.load_pem_private_key(key_p.read_bytes(), None), False)
    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, CA_NAME),
                      x509.NameAttribute(NameOID.ORGANIZATION_NAME, "FaceScanner")])
    now = datetime.now(timezone.utc)
    cert = (x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(key.public_key())
            .serial_number(x509.random_serial_number())
            .not_valid_before(now - timedelta(days=1)).not_valid_after(now + timedelta(days=3650))
            .add_extension(x509.BasicConstraints(ca=True, path_length=0), critical=True)
            .add_extension(x509.KeyUsage(digital_signature=True, key_cert_sign=True, crl_sign=True,
                                         content_commitment=False, key_encipherment=False, data_encipherment=False,
                                         key_agreement=False, encipher_only=False, decipher_only=False), critical=True)
            .add_extension(x509.SubjectKeyIdentifier.from_public_key(key.public_key()), critical=False)
            .sign(key, hashes.SHA256()))
    _write_key(key_p, key)
    crt_p.write_bytes(cert.public_bytes(serialization.Encoding.PEM))
    return cert, key, True


def make_certs(data_dir: Path, extra_hosts: list[str] | None = None) -> dict:
    """สร้าง CA (ถ้ายังไม่มี) แล้วออกใบรับรองเครื่องเซิร์ฟเวอร์ใหม่"""
    d = tls_dir(data_dir)
    d.mkdir(parents=True, exist_ok=True)
    ca_cert, ca_key, new_ca = _load_or_make_ca(d)
    hosts = sorted(set(local_names()) | set(extra_hosts or []))
    sans: list[x509.GeneralName] = []
    for h in hosts:
        try:
            sans.append(x509.IPAddress(ipaddress.ip_address(h)))
        except ValueError:
            sans.append(x509.DNSName(h))
    key = ec.generate_private_key(ec.SECP256R1())
    now = datetime.now(timezone.utc)
    cert = (x509.CertificateBuilder()
            .subject_name(x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, socket.gethostname())]))
            .issuer_name(ca_cert.subject).public_key(key.public_key()).serial_number(x509.random_serial_number())
            .not_valid_before(now - timedelta(days=1)).not_valid_after(now + timedelta(days=730))
            .add_extension(x509.SubjectAlternativeName(sans), critical=False)
            .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
            .add_extension(x509.ExtendedKeyUsage([ExtendedKeyUsageOID.SERVER_AUTH]), critical=False)
            .add_extension(x509.AuthorityKeyIdentifier.from_issuer_public_key(ca_key.public_key()), critical=False)
            .sign(ca_key, hashes.SHA256()))
    _write_key(d / "server.key", key)
    (d / "server.crt").write_bytes(cert.public_bytes(serialization.Encoding.PEM))
    return {"dir": d, "hosts": hosts, "new_ca": new_ca, "expires": cert.not_valid_after_utc.date()}
