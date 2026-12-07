# PairBin_Share - LAN temporary file relay
# Copyright (C) 2025 ShiXiang_Ring
# SPDX-License-Identifier: AGPL-3.0-or-later

from __future__ import annotations

from datetime import datetime, timedelta, timezone
import ipaddress
import logging
import os
from pathlib import Path
import shutil
import socket
import ssl
import subprocess
import tempfile

logger = logging.getLogger(__name__)

_MIN_REMAINING_DAYS = 7


def _normalize_ip(raw_ip: str) -> str | None:
    """规范化 IP 字符串并过滤作用域后缀，非法输入返回 None。"""
    cleaned = raw_ip.split("%", 1)[0].strip()
    if not cleaned:
        return None
    try:
        addr = ipaddress.ip_address(cleaned)
    except ValueError:
        return None
    if addr.is_unspecified:
        return None
    return str(addr)


def get_local_lan_ips() -> list[str]:
    """获取本机回环地址与局域网 IP 列表（去重保序）。"""
    ips: list[str] = []
    seen: set[str] = set()

    def _add(candidate: str | None) -> None:
        if not candidate:
            return
        normalized = _normalize_ip(candidate)
        if normalized and normalized not in seen:
            seen.add(normalized)
            ips.append(normalized)

    _add("127.0.0.1")
    _add("::1")

    # 通过 UDP 探测默认路由出口的本地局域网 IPv4（不会真实发包）
    for probe_target in (("10.255.255.255", 1), ("8.8.8.8", 80)):
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            sock.connect(probe_target)
            _add(sock.getsockname()[0])
        except OSError:
            pass
        finally:
            sock.close()

    # 补充主机名解析到的其他本机非回环地址
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None):
            sockaddr = info[4]
            if sockaddr:
                _add(sockaddr[0])
    except OSError:
        pass

    return ips


def _cert_is_usable(
    cert_path: Path,
    key_path: Path,
    expected_ips: list[str],
) -> bool:
    """检查已有证书和私钥是否存在、未临期，且 SAN 覆盖当前局域网 IP。"""
    if not cert_path.is_file() or not key_path.is_file():
        return False
    if cert_path.stat().st_size == 0 or key_path.stat().st_size == 0:
        return False

    try:
        from cryptography import x509
    except ImportError:
        # 未安装 cryptography 时无法解析证书详情，非空即复用
        return True

    try:
        cert = x509.load_pem_x509_certificate(cert_path.read_bytes())
    except Exception as exc:
        logger.warning("现有证书解析失败，将重新生成: %s", exc)
        return False

    # 兼容 cryptography 不同版本的有效期属性
    not_after = getattr(cert, "not_valid_after_utc", None)
    if not_after is None:
        not_after = cert.not_valid_after.replace(tzinfo=timezone.utc)

    if not_after <= datetime.now(timezone.utc) + timedelta(days=_MIN_REMAINING_DAYS):
        logger.info("现有本地证书即将过期或已过期，将重新生成。")
        return False

    try:
        san_ext = cert.extensions.get_extension_for_class(x509.SubjectAlternativeName)
        cert_ips = {
            str(ip_obj)
            for ip_obj in san_ext.value.get_values_for_type(x509.IPAddress)
        }
    except x509.ExtensionNotFound:
        return False

    for raw_ip in expected_ips:
        normalized = _normalize_ip(raw_ip)
        if normalized and normalized not in cert_ips:
            logger.info("检测到局域网 IP 变化（缺少 %s），将更新本地证书。", normalized)
            return False

    return True


def _generate_with_cryptography(
    cert_path: Path,
    key_path: Path,
    ips: list[str],
    validity_days: int,
) -> None:
    """使用 cryptography 库生成含 SAN 的本地自签名证书。"""
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import rsa
    from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID

    private_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)

    subject = issuer = x509.Name([
        x509.NameAttribute(NameOID.COMMON_NAME, "PairBin_Share Local LAN"),
    ])

    now = datetime.now(timezone.utc)
    san_entries: list[x509.GeneralName] = [x509.DNSName("localhost")]
    for raw_ip in ips:
        normalized = _normalize_ip(raw_ip)
        if normalized:
            san_entries.append(x509.IPAddress(ipaddress.ip_address(normalized)))

    cert = (
        x509.CertificateBuilder()
        .subject_name(subject)
        .issuer_name(issuer)
        .public_key(private_key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - timedelta(minutes=5))
        .not_valid_after(now + timedelta(days=validity_days))
        .add_extension(
            x509.BasicConstraints(ca=False, path_length=None),
            critical=True,
        )
        .add_extension(
            x509.KeyUsage(
                digital_signature=True,
                content_commitment=False,
                key_encipherment=True,
                data_encipherment=False,
                key_agreement=False,
                key_cert_sign=False,
                crl_sign=False,
                encipher_only=False,
                decipher_only=False,
            ),
            critical=True,
        )
        .add_extension(
            x509.ExtendedKeyUsage([ExtendedKeyUsageOID.SERVER_AUTH]),
            critical=False,
        )
        .add_extension(
            x509.SubjectAlternativeName(san_entries),
            critical=False,
        )
        .sign(private_key, hashes.SHA256())
    )

    key_bytes = private_key.private_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PrivateFormat.PKCS8,
        encryption_algorithm=serialization.NoEncryption(),
    )
    cert_bytes = cert.public_bytes(serialization.Encoding.PEM)

    key_path.write_bytes(key_bytes)
    if os.name != "nt":
        os.chmod(key_path, 0o600)
    cert_path.write_bytes(cert_bytes)


def _generate_with_openssl(
    cert_path: Path,
    key_path: Path,
    ips: list[str],
    validity_days: int,
) -> None:
    """未安装 cryptography 时使用系统 openssl 命令兜底生成自签名证书。"""
    openssl_bin = shutil.which("openssl")
    if not openssl_bin:
        raise RuntimeError(
            "无法生成本地 HTTPS 证书：未安装 cryptography 库，且系统 PATH 中未找到 openssl 命令。"
            "请运行 `pip install cryptography` 或安装 OpenSSL 后重试。"
        )

    san_parts = ["DNS:localhost"]
    for raw_ip in ips:
        normalized = _normalize_ip(raw_ip)
        if normalized:
            san_parts.append(f"IP:{normalized}")

    cnf_content = (
        "[req]\n"
        "prompt = no\n"
        "distinguished_name = dn\n"
        "x509_extensions = v3_ext\n"
        "[dn]\n"
        "CN = PairBin_Share Local LAN\n"
        "[v3_ext]\n"
        "basicConstraints = critical,CA:FALSE\n"
        "keyUsage = critical,digitalSignature,keyEncipherment\n"
        "extendedKeyUsage = serverAuth\n"
        f"subjectAltName = {','.join(san_parts)}\n"
    )

    with tempfile.NamedTemporaryFile(
        mode="w",
        encoding="ascii",
        suffix=".cnf",
        delete=False,
    ) as tmp_cnf:
        tmp_cnf.write(cnf_content)
        tmp_cnf_path = Path(tmp_cnf.name)

    cmd = [
        openssl_bin,
        "req",
        "-x509",
        "-newkey",
        "rsa:2048",
        "-nodes",
        "-keyout",
        str(key_path),
        "-out",
        str(cert_path),
        "-days",
        str(validity_days),
        "-config",
        str(tmp_cnf_path),
    ]
    try:
        result = subprocess.run(cmd, capture_output=True, text=True)
    finally:
        tmp_cnf_path.unlink(missing_ok=True)
    if result.returncode != 0:
        raise RuntimeError(
            f"使用 openssl 生成自签名证书失败（退出码 {result.returncode}）：{result.stderr.strip()}"
        )

    if os.name != "nt" and key_path.exists():
        os.chmod(key_path, 0o600)


def ensure_self_signed_cert(
    cert_path: Path,
    key_path: Path,
    extra_ips: list[str] | None = None,
    validity_days: int = 365,
) -> tuple[Path, Path]:
    """确保本地 HTTPS 自签名证书可用；若缺失、临期或局域网 IP 变化则自动生成。"""
    cert_path = Path(cert_path).resolve()
    key_path = Path(key_path).resolve()
    cert_path.parent.mkdir(parents=True, exist_ok=True)
    key_path.parent.mkdir(parents=True, exist_ok=True)

    ips = get_local_lan_ips()
    if extra_ips:
        seen = set(ips)
        for raw_ip in extra_ips:
            normalized = _normalize_ip(raw_ip)
            if normalized and normalized not in seen:
                seen.add(normalized)
                ips.append(normalized)

    if _cert_is_usable(cert_path, key_path, ips):
        return cert_path, key_path

    try:
        import cryptography  # noqa: F401
        has_cryptography = True
    except ImportError:
        has_cryptography = False

    if has_cryptography:
        _generate_with_cryptography(cert_path, key_path, ips, validity_days)
    else:
        _generate_with_openssl(cert_path, key_path, ips, validity_days)

    logger.info("已生成本地 HTTPS 自签名证书: %s (SAN IPs: %s)", cert_path, ", ".join(ips))
    return cert_path, key_path


def build_ssl_context(cert_path: Path, key_path: Path) -> ssl.SSLContext:
    """构建仅允许 TLS 1.2 及以上版本的服务端 SSLContext。"""
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.minimum_version = ssl.TLSVersion.TLSv1_2
    context.load_cert_chain(certfile=str(cert_path), keyfile=str(key_path))
    return context
