"""LangChain runnable extraction/dispatch pipeline, using the common domain contract."""
import asyncio
from langchain_core.runnables import RunnableLambda
from app.config import Settings
from hybrid_service import HybridService
from hybrid_contract import Extraction
from hybrid_model import ENABLED, PAIRED_EVAL, EXTRACTION_INSTRUCTIONS, model_settings, extraction_prompt
from hybrid_parser import intent


async def extract_model(snapshot, message):
    from langchain_openai import ChatOpenAI
    settings = model_settings()
    if PAIRED_EVAL:
        # Preserve the same DeepSeek wire parameter as the SDK adapter.
        settings["extra_body"] = {"max_tokens": 2048}
    model = ChatOpenAI(**settings, timeout=25, max_retries=0, temperature=0)
    structured = model.with_structured_output(Extraction, method="function_calling")
    prompt = extraction_prompt(snapshot, message)
    messages = [("system", EXTRACTION_INSTRUCTIONS), ("human", prompt)] if PAIRED_EVAL else prompt
    result = await structured.ainvoke(messages)
    return result.model_dump()


async def prepare(payload):
    operation, arguments = payload
    arguments = dict(arguments)
    if operation == "turn" and ENABLED and intent(arguments["message"],{}) == "booking":
        snapshot = await asyncio.to_thread(HybridService(Settings.from_env().db_path,"langchain").snapshot,
            arguments["session_id"],arguments["user_id"])
        if snapshot.get("pending_info") or arguments["message"].strip() in ("好的","好","确认","确认预约","是的"):
            return operation,arguments
        snapshot = await asyncio.to_thread(HybridService(Settings.from_env().db_path,"langchain").begin_extraction,**arguments)
        if snapshot.get("already_processed"):
            return "replay",snapshot
        arguments["version"] = snapshot["version"]
        try:
            async with asyncio.timeout(30):
                arguments["proposal"] = await extract_model(snapshot,arguments["message"])
        except Exception:
            arguments["extraction_error"] = True
    return operation,arguments


def dispatch(payload):
    operation, arguments = payload
    if operation == "replay": return arguments
    return getattr(HybridService(Settings.from_env().db_path,"langchain"),operation)(**arguments)


pipeline = RunnableLambda(prepare) | RunnableLambda(dispatch)


async def execute(operation, arguments):
    return await pipeline.ainvoke((operation,arguments))
