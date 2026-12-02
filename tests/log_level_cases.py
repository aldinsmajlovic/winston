"""What Winston's processes log by default (docs/running.md, Logs): INFO and up, not DEBUG, where pipecat
writes each brain request whole (what was said, memory, the persona). Each process is started fresh, as
winstond and its channels are, through `winston` or `python -m winston...`; LOGURU_LEVEL=DEBUG still
brings DEBUG back.

    uv run python tests/log_level_cases.py
"""
import os
import subprocess
import sys

from harness import check, finish_checks

LOG = ("import winston\nfrom loguru import logger\n"
       "logger.debug('context: what was said')\nlogger.info('tool call')\n")


def stderr(**env) -> str:
    clean = {k: v for k, v in os.environ.items() if k != "LOGURU_LEVEL"}
    return subprocess.run([sys.executable, "-c", LOG], env={**clean, **env}, capture_output=True, text=True,
                          timeout=60, check=True).stderr


default = stderr()
check("INFO is logged", "tool call" in default, True)
check("DEBUG is not", "what was said" in default, False)
check("LOGURU_LEVEL=DEBUG brings it back", "what was said" in stderr(LOGURU_LEVEL="DEBUG"), True)
finish_checks("log level: INFO by default, DEBUG on asking")
