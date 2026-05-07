from polaris.infra.db.mapper import Mapper
from polaris.infra.db.models.llm_config import LLMConfigModel
from polaris.infra.db.models.llm_usage import LLMUsageModel
from polaris.infra.llm.domain.llm_config import LLMConfig
from polaris.infra.llm.domain.llm_usage import LLMUsageRecord


class LLMConfigMapper(Mapper[LLMConfigModel, LLMConfig]):
    model = LLMConfigModel
    entity = LLMConfig


class LLMUsageMapper(Mapper[LLMUsageModel, LLMUsageRecord]):
    model = LLMUsageModel
    entity = LLMUsageRecord
