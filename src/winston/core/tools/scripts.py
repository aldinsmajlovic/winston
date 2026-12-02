"""stop_running: "stop the rainbow", "stop that". Through winstond's runs (core/runs.py): the script is turned off and
the house put back. It passes lockdown (core/lockdown.PASS), since it only returns the house to how it was."""
from pipecat.adapters.schemas.function_schema import FunctionSchema
from pipecat.services.llm_service import FunctionCallParams

from winston.config.schema import WinstonConfig
from winston.core import runs

NAME = "stop_running"


def make_stop_tool(cfg: WinstonConfig, place: str):
    if cfg.providers.ha is None:
        return None

    async def stop_running(params: FunctionCallParams):
        args = params.arguments if isinstance(params.arguments, dict) else {}
        got = await runs.stop(cfg, (args.get("name") or "").strip() or None, place)
        await params.result_callback({"stopped": got["text"]} if got["ok"] else {"error": got["text"]})

    schema = FunctionSchema(
        name=NAME,
        description="Stops a Home Assistant script that is still running (a light show, a scene that plays on) and "
                    "puts back what it changed. The stamp on each message lists what runs now (\"running: ...\"); a "
                    "script not listed there is not running. Asked to turn off or change a light a running script "
                    "holds, that light's own tool stops the script first by itself.",
        properties={"name": {"type": "string", "description": "The script's name as the stamp says it. Leave out "
                                                              "for the newest (\"stop that\")."}},
        required=[])
    return schema, stop_running
