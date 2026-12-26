import json
import os
import sys
import tempfile
from pathlib import Path

def get_resource_path(relative_path):
    '''Get absolute path to resource, works for dev and for PyInstaller.'''

    try:
        base_path = Path(sys._MEIPASS)
        return base_path / relative_path
    except Exception:
        base_path = Path(__file__).resolve().parent.parent.parent
        return base_path / relative_path



APP_NAME = 'Crod'


def get_user_app_data_dir():
    '''Per-user writable data (Windows: LOCALAPPDATA\\Crod).'''
    if sys.platform == 'win32':
        local = os.environ.get('LOCALAPPDATA')
        if local:
            path = Path(local) / APP_NAME
        else:
            path = Path.home() / '.local' / 'share' / APP_NAME
    else:
        path = Path.home() / '.local' / 'share' / APP_NAME
    return path


def get_log_path():
    '''Path to the rotating ``crod.log`` in the per-user data dir.'''
    ensure_dir(get_user_app_data_dir())
    return get_user_app_data_dir() / 'crod.log'



def get_template_path(template_name):
    '''
Return ``templates/<16_10|16_9>/…`` for the active aspect (see :class:`app.config.Config`).
``template_name`` should be a filename like ``attack.png`` (not a subpath with ``..``).
'''
    from app.config import Config
    sub = Config().aspect_key
    return get_resource_path(f'''templates/{sub}/{template_name}''')


def ensure_dir(path):
    '''Ensure a directory exists.'''
    path.mkdir(parents = True, exist_ok = True)


def write_json_atomic(path, payload):
    '''Write JSON without leaving a truncated file behind on crash/power loss.'''
    ensure_dir(path.parent)
    tmp_name = None
    try:
        with tempfile.NamedTemporaryFile('w', encoding='utf-8', dir=path.parent,
                                         prefix=path.name + '.', suffix='.tmp', delete=False) as fh:
            tmp_name = fh.name
            json.dump(payload, fh, indent=2)
            fh.write('\n')
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp_name, path)
    finally:
        if tmp_name:
            try:
                os.unlink(tmp_name)
            except FileNotFoundError:
                pass


def prune_debug_frames(directory, keep=100):
    '''Bound the diagnostic frame folder so long-running production use cannot fill the disk.'''
    try:
        files = [p for p in directory.iterdir()
                 if p.is_file() and p.suffix.lower() in ('.jpg', '.jpeg', '.png')]
        files.sort(key=lambda p: p.stat().st_mtime, reverse=True)
        for old in files[max(0, int(keep)):]:
            try:
                old.unlink()
            except OSError:
                pass
    except OSError:
        pass
