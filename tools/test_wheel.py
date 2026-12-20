"""GitHub Actions wheel checks. Run in an isolated, disposable Python environment."""

from hashlib import sha256
from pathlib import Path
import os
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
DIST = ROOT / "dist"


def verify_distributions():
    """Verify that exactly the two packages produced by the build job are present."""
    (wheel,) = DIST.glob("*.whl")
    (source,) = DIST.glob("*.tar.gz")
    expected = {
        line.split()[1]: line.split()[0]
        for line in (DIST / "SHA256SUMS").read_text(encoding="ascii").splitlines()
    }
    for artifact in (wheel, source):
        if sha256(artifact.read_bytes()).hexdigest() != expected[artifact.name]:
            raise ValueError(f"Invalid checksum for {artifact.name}")
    return wheel


def main():
    wheel = verify_distributions()
    with tempfile.TemporaryDirectory() as folder:
        work = Path(folder)

        def run(*args):
            subprocess.run(args, check=True, cwd=work)

        # Run outside the source tree. Isolated mode also excludes PYTHONPATH.
        python = (sys.executable, "-I")
        install = [
            *python,
            "-m",
            "pip",
            "install",
            wheel,
            "-r",
            ROOT / "requirements-dev.txt",
        ]
        if os.environ.get("MINIMUM") == "true":
            constraints = work / "minimum.txt"
            requirements = (ROOT / "requirements.txt").read_text(encoding="utf-8")
            constraints.write_text(requirements.replace(">=", "=="), encoding="utf-8")
            install.extend(["-c", constraints])
        run(*install)
        run(*python, "-m", "pip", "check")
        package = subprocess.check_output(
            [
                *python,
                "-c",
                'from importlib.util import find_spec; print(find_spec("pdf2docx").submodule_search_locations[0])',
            ],
            cwd=work,
            text=True,
        ).strip()
        if Path(package).resolve() == (ROOT / "pdf2docx").resolve():
            raise RuntimeError("Expected the installed wheel, found the checkout")

        display = ["xvfb-run", "-a"] if os.environ.get("PDF2DOCX_TEST_TK") == "1" else []
        run(
            *display,
            *python,
            "-m",
            "pytest",
            ROOT / "test",
            "--import-mode=importlib",
            f"--cov={package}",
            "--cov-report=term",
            "--cov-precision=2",
            "--cov-fail-under=96" if display else "--cov-fail-under=93",
        )
        expected_version = "transmute-pdf2docx " + wheel.name.split("-")[1]
        for command in (["pdf2docx"], [*python, "-m", "pdf2docx"]):
            version = subprocess.check_output([*command, "--version"], cwd=work, text=True)
            if version.strip() != expected_version:
                raise RuntimeError(f"Wrong installed version for {command}: {version}")
        output = work / "CLI smoke test.docx"
        run("pdf2docx", "convert", ROOT / "test/samples/demo-text.pdf", output)
        run(
            *python,
            "-c",
            "from docx import Document; import sys; assert Document(sys.argv[1]).paragraphs",
            output,
        )


if __name__ == "__main__":
    main()
