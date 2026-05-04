class UnknownMarketRateError(Exception):
    def __init__(self, key: str) -> None:
        super().__init__(f"unknown market rate key: {key!r}")
        self.key = key


class InvalidMarketRateValueError(Exception):
    pass
