from langchain_core.exceptions import OutputParserException
from langchain_core.messages import HumanMessage, SystemMessage
from langchain_core.language_models.chat_models import BaseChatModel

from worker.agent.schemas import Decomposition
from worker.agent.state import State
from worker.errors import JobFailed


def decompose(state: State, model: BaseChatModel):
    requirement = state["requirement"]
    requirement_text = (
        f"Reference: {requirement['ref']}\n"
        f"Topic: {requirement['topic']}\n"
        f"Requirement: {requirement['text']}"
    )
    messages = [
        SystemMessage(
            content="You are an expert regulatory compliance analyst. "
            "Break the regulatory requirement into independent, "
            "checkable obligations."
        ),
        HumanMessage(content=requirement_text),
    ]
    structured_model = model.with_structured_output(
        Decomposition,
        method="json_schema",
    )
    try:
        result = structured_model.invoke(messages)

    except OutputParserException as exc:
        messages.append(
            HumanMessage(content=f"Your previous output was invalid. Correct it.\n{exc}")
        )
        try:
            result = structured_model.invoke(messages)
        except OutputParserException as repair_exc:
            raise JobFailed(
                "Decomposition failed after one repair attempt",
                "invalid_model_output",
            ) from repair_exc

    return {"obligations": result.obligations}


def agent(state: State): ...


def finalize(): ...
