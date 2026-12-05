import world_pulse


def test_world_trend_without_snapshots_returns_empty_items(monkeypatch):
    def empty_trend(days):
        assert days == 7
        return []

    monkeypatch.setattr(world_pulse, "get_pulse_trend", empty_trend)

    result = world_pulse.execute_world_pulse("world_trend", {})

    assert result["items"] == result["trend"] == []
    assert result["count"] == result["days_available"] == 0
    assert result["days_requested"] == 7
    assert result["message"]
