"""共享 fixtures：会话与临时 CSV。"""

from __future__ import annotations

import pytest

from datasage.kernel_capture import Session

GMV_CODE = """
total_gmv = 1250000
q1 = 300000
q2 = 350000
users = 8000
conv_rate = 0.034
"""

TRUSTED = {
    "total_gmv": 1_250_000.0,
    "q1": 300_000.0,
    "q2": 350_000.0,
    "users": 8_000.0,
    "conv_rate": 0.034,
}


@pytest.fixture()
def session() -> Session:
    s = Session()
    s.run(GMV_CODE)
    return s


@pytest.fixture()
def trusted(session) -> dict[str, float]:
    return session.trusted.values()


CSV_CONTENT = """order_id,city,gmv,pay_type
1001,上海,299.5,wx
1002,,159.0,alipay
1003,北京,1200,wx
1004,上海,89.9,bank
1005,深圳,430.0,wx
"""


@pytest.fixture()
def csv_content() -> str:
    return CSV_CONTENT
