"""Minimal TraceHarbor example - no API keys or network access needed.

    tracenest start            # terminal 1
    python examples/basic-python/main.py   # terminal 2
"""

import asyncio

from tracenest import flush, init, observe, start_span, trace

init(project="default", environment="dev", pricing={"fake-llm": {"input_per_1k": 0.001, "output_per_1k": 0.002}})


@observe(name="retrieve_documents", span_type="retriever")
def retrieve_documents(query: str) -> list[str]:
    return [f"doc about {query} #1", f"doc about {query} #2"]


@observe(name="fake_llm", span_type="llm")
def call_llm(prompt: str) -> str:
    with start_span("llm_call", "llm") as span:
        span.set_model("fake-llm", provider="local", temperature=0.0)
        span.set_input({"prompt": prompt})
        answer = f"Summary of: {prompt[:40]}"
        span.set_output(answer)
        span.set_usage(prompt_tokens=len(prompt.split()), completion_tokens=len(answer.split()))
    return answer


@observe(name="research_agent", span_type="agent")
def research_agent(query: str) -> str:
    docs = retrieve_documents(query)
    return call_llm(" ".join(docs))


@observe(name="customer_lookup", span_type="tool")
async def customer_lookup(customer_id: str) -> dict:
    await asyncio.sleep(0.05)
    if customer_id == "missing":
        raise KeyError(customer_id)  # recorded as an error span, then re-raised unchanged
    return {"id": customer_id, "plan": "pro", "api_key": "sk-this-will-be-redacted-123456789"}


async def main() -> None:
    with trace("research_workflow"):
        print(research_agent("AI observability"))
        print(await customer_lookup("C102"))
    try:
        with trace("failing_workflow"):
            await customer_lookup("missing")
    except KeyError:
        print("failure recorded in TraceHarbor")


asyncio.run(main())
flush()
print("Open http://127.0.0.1:7331 to inspect the traces.")
