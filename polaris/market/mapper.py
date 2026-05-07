from polaris.infra.db.mapper import Mapper
from polaris.infra.db.models.market_rate import MarketRateModel
from polaris.market.domain.market_rate import MarketRate


class MarketRateMapper(Mapper[MarketRateModel, MarketRate]):
    model = MarketRateModel
    entity = MarketRate
