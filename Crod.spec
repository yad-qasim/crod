# -*- mode: python ; coding: utf-8 -*-
import os
from PyInstaller.utils.hooks import collect_submodules

hiddenimports = []
hiddenimports += collect_submodules('app')


a = Analysis(
    ['main.py'],
    pathex=[],
    binaries=[],
    datas=[('templates', 'templates'), ('assets', 'assets'), ('tesseract_bundle', 'tesseract')],
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    # Keep optional packages that happen to exist in a developer environment out
    # of the release. None of these are imported by Crod; without the exclusion,
    # NumPy/OpenCV optional-import scanning can make local builds environment-
    # dependent and hundreds of megabytes larger than CI builds.
    excludes=['pandas', 'scipy', 'matplotlib', 'pytest', 'pyarrow', 'jinja2', 'psutil', 'yaml', 'pyreadline3'],
    noarchive=False,
    optimize=0,
)


def _normal_path(value):
    return str(value).replace('/', '\\').lower()


_tesseract_root = _normal_path(os.path.abspath('tesseract_bundle'))
_unused_binary_names = {
    # Crod only uses OpenCV image operations. These large optional video-io
    # backends are never loaded for still-frame capture/template matching.
    'opencv_videoio_ffmpeg500_64.dll',
    'opencv_videoio_ffmpeg4100_64.dll',
}


def _release_binary(entry):
    '''Drop environment-dependent/unused native payloads from ``a.binaries``.'''
    (dest, src, _typecode) = entry
    dest_n = _normal_path(dest)
    src_n = _normal_path(src)
    base = os.path.basename(dest_n)
    if base in _unused_binary_names:
        return False
    # Qt's optional OpenSSL TLS backend makes the build depend on whichever
    # libssl/libcrypto happen to be on PATH (on this machine, Git for Windows'
    # MinGW copies). Crod does not use Qt networking, and the native Windows
    # Schannel backend remains bundled for Qt itself.
    if base == 'qopensslbackend.dll':
        return False
    if not dest_n.startswith('tesseract\\') and base in {'libssl-3-x64.dll', 'libcrypto-3-x64.dll'}:
        return False
    # Binary dependency analysis copies the OCR child-process DLLs a second
    # time at the archive root. Keep the copies already under tesseract/;
    # tesseract.exe correctly resolves its sibling DLLs from that directory.
    if _tesseract_root in src_n and not dest_n.startswith('tesseract\\'):
        return False
    return True


a.binaries = [entry for entry in a.binaries if _release_binary(entry)]

pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    [],
    name='Crod',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    upx_exclude=[],
    runtime_tmpdir=None,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon=['assets\\crod_logo.ico'],
)
