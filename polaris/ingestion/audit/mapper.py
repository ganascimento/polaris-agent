from polaris.infra.db.mapper import Mapper
from polaris.infra.db.models.ingestion_log import IngestionLogModel
from polaris.ingestion.audit.domain import IngestionLog


class IngestionLogMapper(Mapper[IngestionLogModel, IngestionLog]):
    model = IngestionLogModel
    entity = IngestionLog
