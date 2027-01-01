"""Local-only release rehearsal. Reuse the current Compose volumes, never reset credentials."""
import argparse
import os
from pathlib import Path
import ssl
import subprocess
from urllib.request import urlopen
from backup import backup, rehearse, ROOT


def cmd(*args):
    subprocess.run(args,check=True,cwd=ROOT)


def certificate():
    folder=ROOT/".local"/"tls"
    folder.mkdir(mode=0o700,parents=True,exist_ok=True)
    cert,key=folder/"fullchain.pem",folder/"privkey.pem"
    if not cert.exists() and not key.exists():
        config=folder/"request.cnf"
        config.write_text("[req]\ndistinguished_name=dn\n[dn]\n",encoding="ascii")
        cmd("openssl","req","-config",str(config),"-x509","-newkey","rsa:2048","-nodes","-days","7","-subj","/CN=localhost",
            "-addext","subjectAltName=DNS:localhost,IP:127.0.0.1","-keyout",str(key),"-out",str(cert))
    if not cert.is_file() or not key.is_file():
        raise RuntimeError("Incomplete TLS certificate pair")
    return cert


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--tls",action="store_true")
    parser.add_argument("--build",action="store_true")
    parser.add_argument("--backup-first",action="store_true")
    parser.add_argument("--check-only",action="store_true")
    args=parser.parse_args()
    from stack import first_run
    first_run()
    compose=["docker","compose","-f","compose.yaml"]
    origin="http://127.0.0.1:"+os.getenv("DATAAGENT_PORT","8080")
    context=None
    if args.tls:
        cert=certificate()
        port=os.getenv("TLS_PORT","8443")
        origin="https://127.0.0.1:"+port
        os.environ.setdefault("TLS_ORIGIN","https://localhost:"+port)
        context=ssl.create_default_context(cafile=str(cert))
        compose.extend(["-f","compose.tls.yaml"])
    cmd(*compose,"config","--quiet")
    if not args.check_only:
        if args.backup_first:
            rehearse(backup())
        cmd(*compose,"up","-d","--wait","--wait-timeout","300","--build" if args.build else "--no-build")
        cmd(*compose,"exec","-T","worker","python","-m","app.verify_readers")
        for key in ("demo_a","demo_b"):
            cmd(*compose,"exec","-T","worker","python","-m","app.sources",key)
        for route in ("/","/api/v1/health/ready"):
            with urlopen(origin+route,context=context,timeout=10) as page:
                if page.status!=200:
                    raise RuntimeError("Unexpected readiness response")
        print("Release ready",origin)
