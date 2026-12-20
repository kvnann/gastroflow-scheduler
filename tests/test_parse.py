import pytest

from gastroflow_scheduler.worker import _parse


def test_unreadable_ids_error_does_not_repeat_the_payload() -> None:
    payload = {"runId": "x", "availability": [{"date": "2027-01-04", "note": "PRIVATE" * 5}]}
    with pytest.raises(ValueError, match="unreadable ids") as info:
        _parse(payload)
    assert "PRIVATE" not in str(info.value)
