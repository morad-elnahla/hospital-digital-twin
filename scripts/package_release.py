"""Package source, synthetic data and the served UI. Run after generating the QA report."""
import hashlib
import json
import os
import re
import sys
import tempfile
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from db.compatibility import dataset_id

NAME = "hospital-digital-twin-phase2-neon-v1"
FOLDERS = {".github","data","data_contracts","db","docs","hospital_agents","lovable_src","static","ui","hdt_new_ui","tests","scripts","policies"}
FILES = {".dockerignore",".env.example",".gitignore",".gitattributes","Caddyfile","Dockerfile","Makefile","README.md","START_HERE.md","app.py","dashboard.html","docker-compose.yml","render.yaml","requirements.txt","requirements.lock","requirements-dev.txt","run.bat","run.sh","run_r4.py","validation_report.json"}
EXCLUDE = {"node_modules","__pycache__",".pytest_cache",".wrangler",".output",".git","dist","coverage","test-results",".venv"}

def files():
    for base, dirs, names in os.walk(ROOT):
        parent = Path(base).relative_to(ROOT)
        dirs[:] = sorted(d for d in dirs if d not in EXCLUDE and (parent.parts or d in FOLDERS))
        for name in sorted(names):
            path = parent/name
            if not parent.parts and name not in FILES:
                continue
            if path.parts[0]=="policies" and path.parts[1:2] != ("templates",):
                continue
            if (name.startswith(".env") and name != ".env.example") or name.endswith((".pyc",".log",".pem",".key",".sqlite",".tmp",".zip",".tsbuildinfo")):
                continue
            yield path

def main():
    report = json.loads((ROOT/"validation_report.json").read_text(encoding="utf-8"))
    validator = hashlib.sha256((ROOT/"db/validate_data.py").read_bytes() + (ROOT/"hospital_agents/insights.py").read_bytes()).hexdigest()
    if report.get("dataset_sha256") != dataset_id(ROOT/"data") or report.get("validator_sha256") != validator:
        raise ValueError("Generate a matching QA validation report before packaging")
    with tempfile.NamedTemporaryFile(dir=ROOT, suffix=".tmp", delete=False) as stream:
        archive = Path(stream.name)
    try:
        with zipfile.ZipFile(archive,"w",zipfile.ZIP_DEFLATED,compresslevel=6) as out:
            for path in files():
                raw = (ROOT/path).read_bytes()
                if re.search(rb"gsk_[a-zA-Z0-9]{32,}|npg_[a-zA-Z0-9]{10,}|postgres(?:ql)?://[^\s/@]+:[^\s/@]+@[^\s/]+\.neon\.tech",raw):
                    raise ValueError(f"Unexpected provider key pattern in {path}")
                out.writestr(f"{NAME}/{path.as_posix()}",raw)
        with zipfile.ZipFile(archive) as out:
            if out.testzip():
                raise ValueError("Archive integrity failure")
        archive.replace(ROOT/(NAME+".zip"))
    finally:
        archive.unlink(missing_ok=True)

if __name__=="__main__":
    main()
