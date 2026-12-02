"""Winston: a self-hosted, full-duplex voice assistant for Home Assistant."""
import os

# Loguru's default sink logs DEBUG, where pipecat writes each brain request whole (what was said, memory, the
# persona) and every MCP tool list: under systemd that is the journal, though recordings are off by default.
# Read when loguru is first imported, and inherited by every process winstond starts. LOGURU_LEVEL=DEBUG
# brings it back for debugging.
os.environ.setdefault("LOGURU_LEVEL", "INFO")

__version__ = "0.1.0"
