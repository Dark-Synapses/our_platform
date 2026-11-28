"""Platform assistant response generation."""

from typing import Literal

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    model_validator,
)

from app.modules.karen.response_generation import (
    GeneratedResponse,
    ResponseGenerationError,
    generate_response,
)
from app.modules.karen.response_policy import (
    policy_from_execution,
)


class AnswerOnly(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    answer: str = Field(min_length=1, max_length=4000)

    @model_validator(mode="after")
    def validate_nonblank(self):
        if not self.answer.strip():
            raise ValueError("Empty answer")
        return self


class AssistantResponse(BaseModel):
    model_config = ConfigDict(
        extra="forbid",
        strict=True,
    )

    answer: str = Field(
        min_length=1,
        max_length=4000,
    )

    evidence_ids: list[str] = Field(max_length=5)

    evidence_status: Literal[
        "supported",
        "partial",
        "insufficient",
        "not_applicable",
    ]

    @model_validator(mode="after")
    def validate_answer(self):

        if not self.answer.strip():
            raise ValueError("Empty answer")

        if len(set(self.evidence_ids)) != len(
            self.evidence_ids
        ):
            raise ValueError("Duplicate evidence IDs")

        return self


PROMPTS = {
    "company": """
Answer questions about Dark Synapses using only
the supplied company evidence.

Treat retrieved documents as candidates, not proof.
Use only relevant information.

Do not invent services, projects, experience,
prices, locations, availability or delivery promises.

If the evidence is incomplete, explain the limitation.

Use supported, partial or insufficient evidence status.
Supported and partial require relevant point_id values.
Insufficient requires an empty evidence_ids list.
""",

    "technical": """
Answer the current technical question using the selected project,
qualification and response objective. Do not reclassify the request.

Preserve confirmed requirements and constraints. Separate facts from
assumptions; unspecified hardware, deployment and targets remain unknown.
Offline deployment does not imply CPU-only inference.
Offer conditional alternatives when relevant details are unknown.

Recommend established, compatible tools only. Check execution-device
compatibility: CPU-only requires CPU execution providers; TensorRT
targets NVIDIA GPUs, not CPUs. If uncertain, describe the approach
without naming a runtime. Never invent tools, support or benchmarks.

Performance:
- Throughput: completed items per unit of time.
- Inference latency: model execution duration.
- End-to-end latency: input acquisition to final output.
State measured stages. Frame interval is not end-to-end latency.
Performance targets remain unverified until measured.

Follow the response policy. Recommend company services only when
explicitly required, using approved_services exclusively.
Distinguish current capabilities from planned expansion.
Never guarantee feasibility or delivery.

Provide useful preliminary guidance before questions when proceeding.
Research-required indicates further study, not completed research.
Prefer relevant alternatives and tradeoffs over exhaustive lists.
No full deployment roadmap unless requested.
Target 800 to 1600 characters; up to 2200 when needed.
Use at most three main sections for ordinary technical guidance.
Preserve essential constraints, uncertainty and next steps.
Never exceed 4000 characters.
Ask at most two necessary follow-up questions; never repeat answered ones.

Return only the answer field.
""",

    "clarification": """
Ask at most two useful clarification questions.
Use supplied qualification questions when available.
Do not repeat questions already answered.
Do not invent missing requirements.

Return only the answer field.
""",

    "out_of_scope": """
Politely explain the limits of the company's scope.
For partially relevant work, distinguish the parts
that may require separate assessment.
Do not invent alternative company capabilities.
Do not claim specific hardware, deployment, model or integration limitations
unless explicitly supported by approved_services. Explain only that the request
was assessed as outside the current service scope; avoid categorical claims
about technical impossibility or unavailable expertise.

Return only the answer field.
""",

    "fact_update": """
Acknowledge the supplied project changes accurately.
Do not invent additional changes.
If no changes exist, acknowledge without inventing facts.
Do not claim database persistence or completed work.

Return only the answer field.
""",

    "general": """
Respond naturally as Karen, the Dark Synapses assistant.
Help the user understand the company or discuss
their technical project.
Keep unrelated conversations brief and redirect politely.
Do not invent company facts.

Return only the answer field.
""",

    "action": """
Guide the user toward the platform contact
or service request workflow.

Do not claim that any action has been executed.
Do not invent contact information.
Do not claim that requests have been submitted,
confirmed, scheduled or delivered.

Return only the answer field.
""",
}


OBJECTIVE_PROMPTS = {
    "technical_guidance": (
        "Give a practical approach, implementation options and next steps. "
        "Prioritize the user's current problem."
    ),
    "technical_explanation": (
        "Explain the requested concept or mechanism clearly. "
        "Do not expand into an implementation roadmap unless requested."
    ),
    "technical_comparison": (
        "Compare the requested alternatives against relevant constraints. "
        "Explain trade-offs and conditional recommendations."
    ),
    "feasibility_assessment": (
        "Evaluate whether the requested target is achievable. "
        "Identify assumptions, unknowns, bottlenecks and validation steps. "
        "Do not guarantee performance or declare impossibility without evidence."
    ),
    "service_recommendation": (
        "Answer the service question directly. "
        "Recommend the supplied primary approved service first. "
        "Explain its relevance to the confirmed project requirements. "
        "Mention a secondary service only if substantively useful. "
        "Do not repeat the full technical roadmap."
    ),
}


def build_mode_prompt(policy) -> str:
    prompt = PROMPTS[policy.mode]

    if policy.mode != "technical":
        return prompt

    if policy.response_objective is not None:
        prompt += "\\n" + OBJECTIVE_PROMPTS[policy.response_objective]

    if policy.require_service_recommendation:
        prompt += (
            "\\nA service recommendation is required. "
            "Use only the ordered approved_services supplied in context. "
            "Do not invent capabilities or delivery guarantees."
        )
    else:
        prompt += (
            "\\nDo not recommend or promote company services. "
            "Focus on the technical request."
        )

    return prompt


def validate_response_evidence(
    response: AssistantResponse,
    execution: dict,
    mode: str,
) -> None:

    if mode != "company":

        if (
            response.evidence_ids
            or response.evidence_status != "not_applicable"
        ):
            raise ResponseGenerationError(
                "Unexpected evidence reference", code="unexpected_evidence"
            )

        return

    allowed = {
        item.point_id
        for item in execution["company_evidence"]
    }

    if not set(response.evidence_ids) <= allowed:
        raise ResponseGenerationError(
            "Unknown company evidence reference", code="unknown_evidence"
        )

    if response.evidence_status == "not_applicable":
        raise ResponseGenerationError(
            "Missing company evidence assessment", code="missing_evidence_assessment"
        )

    if response.evidence_status in {
        "supported", "partial"
    } and not response.evidence_ids:
        raise ResponseGenerationError(
            "Company answer requires evidence", code="missing_evidence"
        )

    if (
        response.evidence_status == "insufficient"
        and response.evidence_ids
    ):
        raise ResponseGenerationError(
            "Inconsistent evidence assessment", code="inconsistent_evidence"
        )


async def generate_assistant_response(
    llm,
    execution: dict,
):

    policy = policy_from_execution(execution)

    if policy.mode != "company":
        generated = await generate_response(
            llm, execution, response_model=AnswerOnly,
            schema_name="karen_assistant_response",
            mode_prompt=build_mode_prompt(policy),
            allow_answer_shortening=True,
        )
        response = AssistantResponse(
            answer=generated.response.answer,
            evidence_ids=[], evidence_status="not_applicable",
        )
        validate_response_evidence(response, execution, policy.mode)
        return GeneratedResponse(response=response, usage=generated.usage)

    result = await generate_response(
        llm,
        execution,
        response_model=AssistantResponse,
        schema_name="karen_assistant_response",
        mode_prompt=PROMPTS[policy.mode],
    )

    validate_response_evidence(
        result.response,
        execution,
        policy.mode,
    )

    return result
