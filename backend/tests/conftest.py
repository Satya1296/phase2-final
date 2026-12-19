import pytest

from app.security.rate_limit import limiter


@pytest.fixture(autouse=True)
def _reset_rate_limiter():
    """
    Reset SlowAPI's in-memory counters before each test function so independent tests
    never pollute one another's rate-limit buckets, while keeping real limits active
    within every test (including R4's explicit HTTP 429 tests).
    """
    try:
        limiter.reset()
    except Exception:
        pass
    yield
    try:
        limiter.reset()
    except Exception:
        pass
