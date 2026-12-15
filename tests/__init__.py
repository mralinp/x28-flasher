"""Import the legacy command directories until they become installable packages."""
import sys
from pathlib import Path

TOOLS = Path(__file__).resolve().parent.parent / "tools"
sys.path[:0] = [str(TOOLS / name) for name in ("x28-flasher", "recovery", "build")]
