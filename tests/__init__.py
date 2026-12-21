"""Resolve the flat service, tool and fixture imports during unittest discovery."""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
# Reproduce service entry points without installing the project or changing cwd.
sys.path[:0] = [str(path) for path in (ROOT / 'server', ROOT / 'tools', ROOT / 'tests')
                if str(path) not in sys.path]
