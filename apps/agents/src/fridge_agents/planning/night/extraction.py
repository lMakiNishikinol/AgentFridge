"""⑤自由文本提取：独立结构化调用，只接受本批文本中可核对的逐字证据。"""

import json
from collections.abc import Iterable
from itertools import islice
from pathlib import Path

from fridge_bridge.business import Text
from pydantic import Field, ValidationError

from fridge_agents.errors import AgentFailure
from fridge_agents.planning.night.preferences import (
    ExtractedPreference,
    NightDTO,
    TextEvidence,
)


class QuotedPreference(ExtractedPreference):
    quote: Text


class TextExtraction(NightDTO):
    items: list[QuotedPreference] = Field(default_factory=list, max_length=3000)


class NightTextExtractor:
    """chat_model 由调用方配置，不在此层读取密钥或猜测模型端点。"""

    def __init__(self, chat_model):
        if not callable(getattr(chat_model, "with_structured_output", None)):
            raise TypeError("需要支持 with_structured_output 的 LangChain ChatModel")
        self.chat_model = chat_model
        self.instruction = (
            Path(__file__).parent / "instructions" / "preference-evidence" / "SKILL.md"
        ).read_text(encoding="utf-8")

    def __call__(
        self, evidence: Iterable[TextEvidence]
    ) -> tuple[ExtractedPreference, ...]:
        evidence = tuple(islice(evidence, 101))
        if len(evidence) > 100:
            raise AgentFailure("NIGHT_MODEL_EVIDENCE_INVALID", "本批文本证据超过上限")
        try:
            evidence = tuple(TextEvidence.model_validate(item) for item in evidence)
        except (TypeError, ValueError) as exc:
            raise AgentFailure(
                "NIGHT_MODEL_EVIDENCE_INVALID", "本批文本证据结构无效"
            ) from exc
        texts = {item.evidence_id: item.text for item in evidence}
        if len(texts) != len(evidence):
            raise AgentFailure("NIGHT_MODEL_EVIDENCE_INVALID", "本批文本引用不唯一")
        if not texts:
            return ()
        messages = [
            {"role": "system", "content": self.instruction},
            {
                "role": "user",
                "content": json.dumps(
                    [
                        {
                            "evidence_id": item.evidence_id,
                            "kind": item.kind,
                            "text": item.text,
                        }
                        for item in evidence
                    ],
                    ensure_ascii=False,
                ),
            },
        ]
        try:
            result = TextExtraction.model_validate(
                self.chat_model.with_structured_output(TextExtraction).invoke(messages)
            )
        except (ValidationError, ValueError, TypeError) as exc:
            raise AgentFailure(
                "NIGHT_MODEL_OUTPUT_INVALID", "夜间文本提取结构不合法"
            ) from exc
        except Exception as exc:
            raise AgentFailure(
                "NIGHT_MODEL_PROVIDER_FAILED", "夜间文本模型调用失败"
            ) from exc
        signals, seen = [], set()
        for item in result.items:
            original = texts.get(item.evidence_id)
            if (
                original is None
                or item.quote not in original
                or item.value not in item.quote
            ):
                raise AgentFailure(
                    "NIGHT_MODEL_EVIDENCE_INVALID", "夜间偏好缺少当前文本中的逐字证据"
                )
            identity = (
                item.evidence_id,
                item.key,
                " ".join(item.value.split()).casefold(),
                item.stance,
            )
            if identity not in seen:
                signals.append(
                    ExtractedPreference.model_validate(
                        item.model_dump(exclude={"quote"})
                    )
                )
                seen.add(identity)
        return tuple(signals)
