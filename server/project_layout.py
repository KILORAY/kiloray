"""Paths shared by a source checkout and the flat Linux release bundle."""
from pathlib import Path

SERVER = Path(__file__).resolve().parent
PROJECT = SERVER.parent if SERVER.name == 'server' and not (SERVER / 'KILORAY-RELEASE').is_file() else SERVER
TOOLS = PROJECT / 'tools' if PROJECT != SERVER else PROJECT


def source_path(name, root=PROJECT):
    """Resolve a logical release filename, keeping runtime fingerprints independent of layout."""
    root = Path(root)
    relative = Path(name)
    if len(relative.parts) != 1 or not (root / 'server/project_layout.py').is_file():
        return root / relative
    if relative.suffix == '.py' and (relative.name.startswith(('build-', 'verify-')) or relative.name == 'prepare-native-image.py'):
        return root / 'tools' / relative
    if relative.suffix in {'.py', '.cjs'} or relative.name == 'dashboard.html':
        return root / 'server' / relative
    if relative.suffix == '.Dockerfile':
        return root / 'deploy/images' / relative
    return root / relative
