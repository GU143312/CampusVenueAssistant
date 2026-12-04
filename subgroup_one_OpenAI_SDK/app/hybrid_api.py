"""Agents SDK orchestrates extraction; its MCP client invokes the shared workflow."""
import asyncio
from fastapi import FastAPI
from storage.repository import database_path
from app.mcp_client import call_tool
from hybrid_api import install, page
from hybrid_contract import Extraction
from hybrid_model import ENABLED, PAIRED_EVAL, EXTRACTION_INSTRUCTIONS, model_settings, extraction_prompt
from hybrid_parser import intent


async def extract_model(snapshot, message):
    from agents import Agent, Runner, RunConfig, ModelSettings, OpenAIChatCompletionsModel
    from openai import AsyncOpenAI
    config = model_settings()
    model_name = config.pop("model")
    async with AsyncOpenAI(**config, timeout=25, max_retries=0) as client:
        agent = Agent(name="RequirementExtractor", output_type=Extraction,
            model=OpenAIChatCompletionsModel(model_name, openai_client=client),
            instructions=EXTRACTION_INSTRUCTIONS)
        if PAIRED_EVAL:
            agent.model_settings = ModelSettings(temperature=0, max_tokens=2048)
        result = await Runner.run(agent, extraction_prompt(snapshot,message), max_turns=1,
            run_config=RunConfig(tracing_disabled=True))
        return result.final_output.model_dump()


async def execute(operation, arguments):
    arguments = dict(arguments)
    if operation == "turn" and ENABLED:
        snapshot = await execute("snapshot", {k:arguments[k] for k in ("session_id","user_id")})
        if not snapshot.get("pending_info") and intent(arguments["message"], {}) == "booking" and arguments["message"].strip() not in ("好的","好","确认","确认预约","是的"):
            snapshot = await execute("begin_extraction", arguments)
            if snapshot.get("already_processed"): return snapshot
            arguments["version"] = snapshot["version"]
            try:
                async with asyncio.timeout(30):
                    arguments["proposal"] = await extract_model(snapshot, arguments["message"])
            except Exception:
                arguments["extraction_error"] = True
    result = await call_tool("hybrid_workflow", {"operation":operation,"arguments":arguments})
    if not result["ok"]:
        if result["code"] == "FORBIDDEN": raise PermissionError(result["error"]["message"])
        raise ValueError(result["error"]["message"])
    return result["data"]


app = FastAPI(title="校园预约 · OpenAI Agents SDK")
install(app, execute, "sdk", ENABLED)
app.get("/",include_in_schema=False)(page)
