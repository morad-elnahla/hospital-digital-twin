from pathlib import Path
import tempfile
import shutil

from app import App, ROOT


def app_and_snapshot():
    temp = tempfile.TemporaryDirectory()
    runtime = Path(temp.name) / "runtime"
    runtime.mkdir()
    isolated_db = runtime / "hdt.sqlite"
    shutil.copy2(ROOT / "runtime" / "hdt.sqlite", isolated_db)
    app = App(ROOT / "data", runtime, Path(temp.name) / "policies")
    as_of = app.twin.default_as_of
    return temp, app, as_of, app.twin.snapshot(as_of)
