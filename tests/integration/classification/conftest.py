from uuid import uuid4

import pytest
from sqlalchemy.orm import Session

from polaris.infra.db.enums import CreditCardBrand
from polaris.infra.db.models.credit_card import CreditCardModel


@pytest.fixture()
def card_id(integration_db_session: Session) -> str:
    cid = str(uuid4())
    integration_db_session.add(
        CreditCardModel(
            id=cid,
            nickname=f"Card-{cid[:6]}",
            brand=CreditCardBrand.other,
            active=True,
        )
    )
    integration_db_session.flush()
    return cid
