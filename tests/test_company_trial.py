"""The company trial runs the real service mode and spends nothing unless asked."""

from signalops.accounts import AccountsConfig
from tools import company_trial


def test_the_trial_is_the_company_service_and_free(monkeypatch):
    values = company_trial.settings(8790, with_keys=False)
    for key, value in values.items():
        monkeypatch.setenv(key, value)
    config = AccountsConfig.from_env()
    assert config.companies and config.mailer.console and config.owner_email == company_trial.OPERATOR
    assert all(values[key] == "" for key in company_trial.PAID)


def test_keys_are_left_alone_only_when_asked():
    assert not set(company_trial.PAID) & set(company_trial.settings(8790, with_keys=True))
