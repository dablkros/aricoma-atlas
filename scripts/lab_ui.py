"""One-time, explicit HTTPS migration for installed Atlas LAB sites."""

from copy import deepcopy
from pathlib import Path
import tempfile

from cryptography import x509

from atlas.deployment import write_private, write_yaml
from atlas.proxy import load_config, validate_certificate
from scripts.configure_site import atlas_hostname, generate_lab_tls


def _check_lab_files(config, tls):
    expected = [tls / "ca.crt"]
    actual = [Path(config["tls"]["ca_certificate"])]
    for name, service in config["services"].items():
        expected.extend([tls / f"{name}.crt", tls / f"{name}.key"])
        actual.extend([Path(service["certificate"]), Path(service["private_key"])])
    if (expected != actual or set(tls.iterdir()) != set(expected)
            or any(p.is_symlink() or not p.is_file() for p in expected)):
        raise ValueError("Unexpected LAB TLS layout. No files replaced.")

    # Check provenance even when the previous LAB certificates have expired.
    bundle = x509.load_pem_x509_certificates(expected[0].read_bytes())
    if len(bundle) != 1 or bundle[0].subject.rfc4514_string() != "CN=Atlas Lab CA":
        raise ValueError("Refusing to replace a non-Atlas LAB CA")
    ca = bundle[0]
    ca.verify_directly_issued_by(ca)
    for path in expected[1::2]:
        leaf, = x509.load_pem_x509_certificates(path.read_bytes())
        leaf.verify_directly_issued_by(ca)


def enable_lab_ui(root):
    runtime = root / ".runtime"
    path, tls = runtime / "proxy.yaml", runtime / "tls"
    if any(p.is_symlink() for p in (runtime, path, tls)):
        raise ValueError("LAB migration does not follow symlinks")
    config = load_config(path, validate_tls=False)
    services = config["services"]
    if "atlas" in services:
        return None
    _check_lab_files(config, tls)
    hostname = atlas_hostname(services["netbox"]["hostname"])
    if any(s["hostname"] == hostname for s in services.values()):
        raise ValueError("Derived Atlas hostname conflicts with another service")
    services["atlas"] = {
        "hostname": hostname,
        "certificate": str(tls / "atlas.crt"),
        "private_key": str(tls / "atlas.key"),
    }

    with tempfile.TemporaryDirectory(dir=runtime) as work:
        staged = Path(work) / "tls"
        staged.mkdir(mode=0o700)
        generated = {"tls": {"validity_days": 90}, "services": deepcopy(services)}
        generate_lab_tls(generated, Path(work) / "issuance")
        ca = generated["tls"]["ca_certificate"]
        write_private(staged / "ca.crt", Path(ca).read_text(), 0o644)
        for name, service in generated["services"].items():
            validate_certificate(name, service, ca)
            write_private(staged / f"{name}.crt", Path(service["certificate"]).read_text(), 0o644)
            write_private(staged / f"{name}.key", Path(service["private_key"]).read_text())

        backup = Path(tempfile.mkdtemp(prefix="before-atlas-ui-", dir=runtime))
        write_private(backup / "proxy.yaml", path.read_text())
        tls.rename(backup / "tls")
        try:
            staged.rename(tls)
            write_yaml(path, config)
            load_config(path)
        except BaseException:
            if tls.exists():
                tls.rename(staged)
            (backup / "tls").rename(tls)
            (backup / "proxy.yaml").replace(path)
            raise
    return backup
