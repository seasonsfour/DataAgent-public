"""Back up both Compose PostgreSQL databases and rehearse restoration in disposable databases."""
import argparse
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import subprocess
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[1]
DATABASES = {"app-postgres":"dataagent", "analytics-postgres":"analytics"}


def run(service, *args, stdin=None, stdout=subprocess.PIPE):
    return subprocess.run(["docker","compose","exec","-T",service,*args],cwd=ROOT,check=True,
                          stdin=stdin,stdout=stdout,timeout=300).stdout


def scalar(service, database, sql):
    return run(service,"psql","-X","-v","ON_ERROR_STOP=1","-U",DATABASES[service],"-d",database,
               "-Atc",sql).decode().strip()


def checksum(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f,"sha256").hexdigest()


def backup():
    stamp=datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")+"-"+uuid4().hex[:6]
    folder=ROOT/".local"/"backups"/stamp
    folder.mkdir(parents=True,mode=0o700)
    manifest={}
    for service,db in DATABASES.items():
        path=folder/(db+".dump")
        with path.open("xb") as out:
            run(service,"pg_dump","-U",db,"--format=custom",db,stdout=out)
        manifest[db]={"sha256":checksum(path),"bytes":path.stat().st_size}
    (folder/"manifest.json").write_text(json.dumps(manifest,indent=2),encoding="utf8")
    print("Backup directory",folder)
    return folder


def rehearse(folder):
    manifest=json.loads((folder/"manifest.json").read_text(encoding="utf8"))
    for service,db in DATABASES.items():
        path=folder/(db+".dump")
        if checksum(path)!=manifest[db]["sha256"]:
            raise RuntimeError("Archive checksum mismatch")
        # A fresh name, never the running database. Cleanup only after createdb succeeds.
        trial="restore_"+uuid4().hex
        run(service,"createdb","-U",db,"-T","template0",trial)
        try:
            with path.open("rb") as stream:
                run(service,"pg_restore","--exit-on-error","--single-transaction","-U",db,"-d",trial,stdin=stream)
            if db=="dataagent":
                check=scalar(service,trial,"""SELECT EXISTS(SELECT 1 FROM alembic_version)
                    AND NOT EXISTS(SELECT 1 FROM run_results x LEFT JOIN runs r ON r.id=x.run_id WHERE r.id IS NULL)
                    AND NOT EXISTS(SELECT 1 FROM datasets d LEFT JOIN semantic_versions v
                      ON d.id=v.dataset_id AND d.semantic_version=v.version WHERE v.version IS NULL)
                    AND EXISTS(SELECT 1 FROM workspaces)""")
            else:
                check=scalar(service,trial,"""SELECT (SELECT count(*) FROM demo_a.orders)=100000
                    AND (SELECT count(*) FROM demo_b.order_items)=300000
                    AND EXISTS(SELECT 1 FROM demo_a.v_paid_order_items)
                    AND has_table_privilege('demo_a_reader','demo_a.v_paid_order_items','SELECT')
                    AND NOT has_table_privilege('demo_b_reader','demo_a.v_paid_order_items','SELECT')""")
            if check!="t":
                raise RuntimeError("Restored database integrity check failed")
            print(db, "restore and integrity checks passed")
        finally:
            run(service,"dropdb","-U",db,trial)


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--rehearse",action="store_true")
    parser.add_argument("--existing",type=Path,help="Rehearse a previous trusted backup instead of creating a new one")
    args=parser.parse_args()
    if args.existing and not args.rehearse:
        parser.error("--existing requires --rehearse")
    folder=args.existing or backup()
    if args.rehearse:
        rehearse(folder)
