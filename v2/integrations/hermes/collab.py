"""Compatibility entry for the existing PATH launcher."""
import os
import sys
from pathlib import Path

shim = Path.home() / ".local/bin/call-cli-v2"
try:
    os.execv(shim, [str(shim), *sys.argv[1:]])
except OSError:
    sys.exit("call-cli v2 launcher is unavailable")
