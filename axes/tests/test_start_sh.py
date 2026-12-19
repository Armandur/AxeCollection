"""Prov för start.sh och för att persondata inte följer med repot eller imagen.

start.sh körs i en sandlåda: `/app` pekar på en tillfällig mapp, och `python`,
`chown`, `chmod` samt supervisord byts mot skal som bara loggar anropen.
Proven visar att containern startar utan CSV-filer, att befintlig data inte
rörs och att import bara sker när CSV_IMPORT_DIR pekar på en mapp med Yxa.csv.
"""

import os
import shutil
import stat
import subprocess
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
CSV_DIRS = ["axes/management/csv_data", "axes/management/csv_data_backup"]


def _write_shim(path, body):
    path.write_text("#!/bin/bash\n" + body)
    path.chmod(path.stat().st_mode | stat.S_IEXEC)


@pytest.fixture
def sandbox(tmp_path):
    """Bygger en `/app`-ersättare och en PATH med loggande skal."""
    app = tmp_path / "app"
    app.mkdir()
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    log = tmp_path / "anrop.log"

    # python loggar argumenten. `migrate --plan` svarar att inget är planerat.
    _write_shim(
        bin_dir / "python",
        f'echo "python $*" >> "{log}"\n'
        'if [ "$2" = "migrate" ] && [ "$3" = "--plan" ]; then\n'
        '    echo "No planned operations"\n'
        "fi\n",
    )
    for namn in ("chown", "chmod"):
        _write_shim(bin_dir / namn, "exit 0\n")
    _write_shim(bin_dir / "supervisord", f'echo "supervisord $*" >> "{log}"\n')

    script = (REPO / "start.sh").read_text()
    script = script.replace("/usr/bin/supervisord", str(bin_dir / "supervisord"))
    script = script.replace("/app", str(app))
    start = tmp_path / "start.sh"
    start.write_text(script)

    def kor(**env):
        miljo = {
            "PATH": f"{bin_dir}:{os.environ['PATH']}",
            "HOME": str(tmp_path),
        }
        miljo.update(env)
        result = subprocess.run(
            ["bash", str(start)], env=miljo, capture_output=True, text=True
        )
        anrop = log.read_text().splitlines() if log.exists() else []
        return result, anrop

    return app, tmp_path, kor


def _manage_anrop(anrop, kommando):
    return [rad for rad in anrop if f"manage.py {kommando}" in rad]


def test_ny_databas_utan_csv_startar_utan_import(sandbox):
    """Prod/demo efter ny image: inga CSV-filer, ingen CSV_IMPORT_DIR."""
    _app, _tmp, kor = sandbox
    result, anrop = kor()
    assert result.returncode == 0, result.stdout + result.stderr
    assert _manage_anrop(anrop, "import_csv") == []
    assert _manage_anrop(anrop, "migrate")
    assert anrop[-1].startswith("supervisord")


def test_befintlig_databas_rors_inte(sandbox):
    """Befintlig databas: ingen import och ingen radering av data."""
    app, _tmp, kor = sandbox
    (app / "data").mkdir()
    db = app / "data" / "db.sqlite3"
    db.write_bytes(b"befintlig data")
    result, anrop = kor()
    assert result.returncode == 0, result.stdout + result.stderr
    assert db.read_bytes() == b"befintlig data"
    assert _manage_anrop(anrop, "import_csv") == []
    assert _manage_anrop(anrop, "generate_test_data") == []
    assert not any("flush" in rad or "--clear" in rad for rad in anrop)


def test_demo_laget_genererar_testdata_och_importerar_inte(sandbox):
    app, _tmp, kor = sandbox
    result, anrop = kor(DEMO_MODE="true")
    assert result.returncode == 0, result.stdout + result.stderr
    assert _manage_anrop(anrop, "import_csv") == []
    assert _manage_anrop(anrop, "generate_test_data --clear")


def test_import_sker_bara_med_csv_import_dir_och_yxa_csv(sandbox):
    _app, tmp, kor = sandbox
    csv_dir = tmp / "importmapp"
    csv_dir.mkdir()

    # Variabeln satt men mappen saknar Yxa.csv: ingen import, inget fel.
    result, anrop = kor(CSV_IMPORT_DIR=str(csv_dir))
    assert result.returncode == 0, result.stdout + result.stderr
    assert _manage_anrop(anrop, "import_csv") == []

    # Med Yxa.csv importeras mappen, och sökvägen skickas som argument.
    (csv_dir / "Yxa.csv").write_text("id\n")
    result, anrop = kor(CSV_IMPORT_DIR=str(csv_dir))
    assert result.returncode == 0, result.stdout + result.stderr
    assert _manage_anrop(anrop, "import_csv") == [
        f"python manage.py import_csv {csv_dir}"
    ]


def test_persondata_finns_inte_i_git_eller_imagekontexten():
    """Mapparna är ignorerade och inga CSV-filer spåras under management/."""
    for fil in (".gitignore", ".dockerignore"):
        rader = (REPO / fil).read_text().splitlines()
        for mapp in CSV_DIRS:
            assert any(
                r.strip().strip("/") == mapp for r in rader
            ), f"{mapp} saknas i {fil}"

    if shutil.which("git") is None or not (REPO / ".git").exists():
        pytest.skip("git saknas eller katalogen är ingen git-klon")
    spårade = subprocess.run(
        ["git", "ls-files", "axes/management"],
        cwd=REPO,
        capture_output=True,
        text=True,
        check=True,
    ).stdout.splitlines()
    csv_filer = [f for f in spårade if f.lower().endswith(".csv")]
    assert csv_filer == []
