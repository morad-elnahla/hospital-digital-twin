"""Run the release gates in a separate QA working tree and generate a team archive."""
import argparse
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

from package_release import ROOT, files


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--directory", type=Path, help="New directory for QA evidence and the ZIP")
    args = parser.parse_args()
    if args.directory:
        qa = args.directory.resolve()
        if qa.is_relative_to(ROOT):
            parser.error("Choose a new QA directory outside the source tree")
        qa.mkdir(parents=True, exist_ok=False)
    else:
        qa = Path(tempfile.mkdtemp(prefix="hdt-release-"))
    print(f"QA directory: {qa}", flush=True)
    for file in files():
        (qa/file).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(ROOT/file, qa/file)
    frontend = qa/"lovable_src/hdt-ui"
    env = {k:v for k,v in os.environ.items() if not k.startswith(("HDT_","GROQ_")) and k not in ("RENDER","DATABASE_URL")}
    env["HDT_REQUIRE_CHROMIUM"] = "1"
    npm = shutil.which("npm.cmd" if os.name == "nt" else "npm")
    if not npm:
        parser.error("Install Node and npm first")

    def run(args, cwd=qa):
        subprocess.run(args, cwd=cwd, env=env, check=True)

    for args in (["ci"], ["run","lint"], ["exec","--","tsc","--noEmit"], ["test"], ["run","build"]):
        run([npm,*args],frontend)
    run(["node","scripts/package_app_py.mjs","../../ui"],frontend)
    for module in ("db.build_db","db.evaluate_forecasts","db.validate_data"):
        run([sys.executable,"-m",module])
    run([sys.executable,"-m","pytest","tests","--ignore=tests/test_browser.py","-q"])
    run([sys.executable,"-m","pytest","tests/test_browser.py","-q"])
    run([sys.executable,"scripts/package_release.py"])

if __name__ == "__main__":
    main()
