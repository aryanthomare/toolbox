"""Used by the container: `python -m toolbox.health` fails if Toolbox isn't answering, or with `idle`, if a job is running."""

import json
import os
import sys
from urllib.request import urlopen

with urlopen(f"http://127.0.0.1:{os.environ.get('TOOLBOX_PORT') or 8765}/api/status", timeout=8) as reply:
    status = json.load(reply)
if sys.argv[1:] == ["idle"] and status["agent_busy"]:
    sys.exit("The agent is working")
