'''Stage the minimal Windows Tesseract runtime used by the Crod executable.

The UB-Mannheim installer ships training tools, documentation, GUI helpers, and
extra OCR data that Crod never uses. Copying the whole installation would add
roughly 120 MB of dead weight to the release executable, so this script copies
only the runtime dependency closure plus English OCR data.
'''
from __future__ import annotations

import argparse
import shutil
import subprocess
import sys
from pathlib import Path

RUNTIME_FILES = (
    'tesseract.exe',
    'libarchive-13.dll',
    'libb2-1.dll',
    'libbz2-1.dll',
    'libcrypto-3-x64.dll',
    'libdeflate.dll',
    'libexpat-1.dll',
    'libgcc_s_seh-1.dll',
    'libgif-7.dll',
    'libiconv-2.dll',
    'libjbig-0.dll',
    'libjpeg-8.dll',
    'libleptonica-6.dll',
    'liblerc.dll',
    'liblz4.dll',
    'liblzma-5.dll',
    'libopenjp2-7.dll',
    'libpng16-16.dll',
    'libsharpyuv-0.dll',
    'libstdc++-6.dll',
    'libtesseract-5.dll',
    'libtiff-6.dll',
    'libwebp-7.dll',
    'libwebpmux-3.dll',
    'libwinpthread-1.dll',
    'libzstd.dll',
    'zlib1.dll',
)


def stage_tesseract(source: Path, destination: Path) -> int:
    if not source.is_dir():
        raise FileNotFoundError(f'Tesseract installation not found: {source}')
    missing = [name for name in RUNTIME_FILES if not (source / name).is_file()]
    eng = source / 'tessdata' / 'eng.traineddata'
    if not eng.is_file():
        missing.append('tessdata/eng.traineddata')
    if missing:
        raise FileNotFoundError('Tesseract installation is incomplete: ' + ', '.join(missing))

    # The destination is a staging output, not a user-editable install: rebuild it
    # exactly so obsolete installer payloads cannot linger and enter the exe.
    if destination.exists():
        shutil.rmtree(destination)
    destination.mkdir(parents = True, exist_ok = True)
    (destination / 'tessdata').mkdir(parents = True, exist_ok = True)
    for name in RUNTIME_FILES:
        shutil.copy2(source / name, destination / name)
    shutil.copy2(eng, destination / 'tessdata' / 'eng.traineddata')

    license_src = source / 'doc' / 'LICENSE'
    if license_src.is_file():
        shutil.copy2(license_src, destination / 'LICENSE.tesseract.txt')

    version = subprocess.run(
        [str(destination / 'tesseract.exe'), '--version'],
        capture_output = True,
        text = True,
        timeout = 20,
    )
    if version.returncode != 0:
        raise RuntimeError('Staged tesseract.exe failed to start: ' + (version.stderr or version.stdout).strip())

    size_mb = sum(f.stat().st_size for f in destination.rglob('*') if f.is_file()) / (1024 * 1024)
    first_line = (version.stdout or version.stderr).splitlines()[0]
    print(f'Staged {first_line} at {destination} ({size_mb:.1f} MB)')
    return 0


def main(argv: list[str]) -> int:
    repo_root = Path(__file__).resolve().parents[1]
    parser = argparse.ArgumentParser(description = 'Stage the minimal Tesseract runtime for Crod.')
    parser.add_argument('--source', type = Path, default = Path(r'C:\Program Files\Tesseract-OCR'))
    parser.add_argument('--destination', type = Path, default = repo_root / 'tesseract_bundle')
    args = parser.parse_args(argv)
    return stage_tesseract(args.source, args.destination)


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
