"""Build a local, tagged source archive with a checksum. Never contact a remote."""
import argparse
import hashlib
from pathlib import Path, PurePosixPath
import re
import subprocess
import tempfile
import zipfile

ROOT=Path(__file__).resolve().parents[1]
REQUIRED={"README.md",".env.example","compose.yaml","scripts/release.py","scripts/backup.py",
          "docs/STAGES-9-12.md","backend/requirements-local.txt","backend/app/main.py",
          "analytics/schema/schema.sql","frontend/package-lock.json"}


def git(*args):
    return subprocess.check_output(["git",*args],cwd=ROOT,text=True,encoding="utf-8").strip()


def check_member(name):
    path=PurePosixPath(name.lower())
    if (path.is_absolute() or {"..",".git",".local",".venv","node_modules","__pycache__","test-results"} & set(path.parts)
            or path.suffix in {".pem",".key",".db",".log",".dump",".pfx",".sqlite",".sqlite3"}
            or (path.name.startswith(".env") and path.name!=".env.example")):
        raise RuntimeError("Unexpected archive member: "+name)


def package(tag):
    if not re.fullmatch(r"v[0-9]+\.[0-9]+\.[0-9]+",tag):
        raise SystemExit("Expected a version tag, e.g. v1.1.0")
    commit=git("rev-parse","--verify","refs/tags/"+tag+"^{commit}")
    if git("rev-parse","HEAD")!=commit or git("status","--porcelain"):
        raise SystemExit("Use a clean checkout at the requested tag.")
    folder=ROOT/".local"/"release"
    folder.mkdir(mode=0o700,parents=True,exist_ok=True)
    target=folder/("DataAgent-"+tag+".zip")
    prefix=target.stem+"/"
    with tempfile.TemporaryDirectory(dir=folder) as temp:
        archive=Path(temp)/target.name
        git("archive","--format=zip","--prefix="+prefix,"--output="+str(archive),commit)
        with zipfile.ZipFile(archive) as bundle:
            for name in bundle.namelist():
                check_member(name)
            members={n.removeprefix(prefix) for n in bundle.namelist() if not n.endswith("/")}
            if not REQUIRED<=members or bundle.testzip() or bundle.comment.decode("ascii")!=commit:
                raise RuntimeError("Archive verification failed")
        with archive.open("rb") as stream:
            digest=hashlib.file_digest(stream,"sha256").hexdigest()
        archive.replace(target)
        target.with_suffix(".zip.sha256").write_text(digest+"  "+target.name+"\n",encoding="ascii")
    print(commit, len(members), "files",target)
    print("SHA256",digest)


if __name__=="__main__":
    cli=argparse.ArgumentParser(description=__doc__)
    cli.add_argument("tag")
    package(cli.parse_args().tag)
