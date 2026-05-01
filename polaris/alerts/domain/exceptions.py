class UnknownAlertError(Exception):
    def __init__(self, alert_id: str) -> None:
        super().__init__(f"unknown alert_id: {alert_id!r}")
        self.alert_id = alert_id
