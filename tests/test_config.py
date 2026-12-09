from webpage_agent import config


def test_raised_limits():
    assert config.MAX_STEPS == 150
    assert config.RUN_LIMIT_USD == 3.00
