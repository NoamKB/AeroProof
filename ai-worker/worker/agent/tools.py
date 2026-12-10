from langchain_core.tools import tool

from worker import api
from worker.errors import ApiRejected


@tool
def search(query: str) -> list[dict] | dict | str:
    """Search all ready operator manuals for relevant evidence.

    Use English search queries and terminology likely to appear
    in the manuals.

    Results include chunk_id, section_path, context and text.
    Use chunk_id to cite evidence or call read_section.
    """
    try:
        results = api.search(query)

        if not results:
            return "No matching evidence found. Try rephrasing the query."

        return results

    except ApiRejected as exc:
        return {
            "error": exc.code,
            "message": "Search request rejected. Check and revise your query.",
        }


@tool
def read_section(chunk_id: int) -> dict:
    """Read the surrounding section of a retrieved manual chunk.

    Use this to understand context, exceptions, and qualifications.
    Provide a chunk_id obtained from previous tool results.
    """
    try:
        return api.read_section(chunk_id)

    except ApiRejected as exc:
        return {
            "error": exc.code,
            "message": "Section request rejected. Check the chunk_id.",
        }


@tool
def follow_reference(ref: str, from_chunk: int | None = None) -> dict:
    """Resolve a cross-reference to another section of an operator's manual.

    Copy the reference as written, for example 'Part A 8.4.b'.
    Provide from_chunk, the ID of the chunk containing the reference,
    to help resolve references without an explicit manual name.
    """
    try:
        return api.resolve_reference(ref, from_chunk=from_chunk)

    except ApiRejected as exc:
        return {
            "error": exc.code,
            "message": "Reference request rejected. Check the reference and source chunk.",
        }


tools = [search, read_section, follow_reference]
