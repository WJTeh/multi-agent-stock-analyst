"""A chat model that returns fixed answers, so tests never call a real LLM."""

from langchain_core.language_models.fake_chat_models import FakeMessagesListChatModel
from langchain_core.messages import AIMessage
from langchain_core.output_parsers import PydanticOutputParser
from langchain_core.runnables import RunnableLambda


class FakeModel(FakeMessagesListChatModel):
    """Returns fixed answers and records the messages it was sent."""

    seen: list = []

    def with_structured_output(self, schema, *, method, include_raw):
        assert (method, include_raw) == ("json_schema", True)
        parser = PydanticOutputParser(pydantic_object=schema)

        def call(messages):
            self.seen.append(list(messages))
            raw = self.invoke(messages)
            try:
                return {"raw": raw, "parsed": parser.invoke(raw), "parsing_error": None}
            except Exception as error:
                return {"raw": raw, "parsed": None, "parsing_error": error}

        return RunnableLambda(call)


def fake(*answers: str) -> FakeModel:
    return FakeModel(responses=[AIMessage(answer) for answer in answers], seen=[])
