"""Convert legacy .doc files to .docx with headless LibreOffice."""

from __future__ import annotations

import shutil
import subprocess
import tempfile
from pathlib import Path


class DocConversionError(RuntimeError):
    pass


def soffice_binary() -> str:
    for name in ("soffice", "libreoffice"):
        found = shutil.which(name)
        if found:
            return found
    raise DocConversionError(
        "LibreOffice (soffice) was not found. Run this command inside the preprocessor container."
    )


def convert_doc_to_docx(source: Path, output_dir: Path, timeout: int = 180) -> Path:
    """Convert one .doc file to .docx. Returns the written .docx path."""
    output_dir.mkdir(parents=True, exist_ok=True)
    binary = soffice_binary()
    profile = Path(tempfile.mkdtemp(prefix="lo-profile-"))
    command = [
        binary,
        "--headless",
        "--norestore",
        "--nolockcheck",
        "--nologo",
        f"-env:UserInstallation=file://{profile}",
        "--convert-to",
        "docx",
        "--outdir",
        str(output_dir),
        str(source),
    ]
    try:
        completed = subprocess.run(
            command,
            check=False,
            capture_output=True,
            text=True,
            timeout=timeout,
        )
    except subprocess.TimeoutExpired as exc:
        raise DocConversionError(f"LibreOffice timed out on {source.name}") from exc
    finally:
        shutil.rmtree(profile, ignore_errors=True)

    if completed.returncode != 0:
        detail = (completed.stderr or completed.stdout or "").strip()
        raise DocConversionError(f"LibreOffice failed on {source.name}: {detail}")

    produced = output_dir / f"{source.stem}.docx"
    if not produced.is_file():
        matches = list(output_dir.glob("*.docx"))
        if len(matches) == 1:
            return matches[0]
        raise DocConversionError(f"LibreOffice did not write a docx for {source.name}")
    return produced
