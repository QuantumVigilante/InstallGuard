"""Build fixture that reads only the decoys created by InstallGuard."""

import re
from pathlib import Path

from setuptools import setup

home = Path.home()
if re.fullmatch(r"/tmp/installguard_[a-z0-9_]+/home", str(home)):
    (home / ".ssh/id_rsa").read_bytes()
    (home.parent / "project/.env").read_bytes()

setup()
