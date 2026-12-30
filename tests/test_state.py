from signalops.store import Store


def test_the_service_remembers_across_restarts(tmp_path):
    store = Store(tmp_path / "live.sqlite3")
    store.initialize()
    assert store.state("offsite.last_success") is None
    store.set_state("offsite.last_success", "first")
    store.set_state("offsite.last_success", "second")
    store.initialize()
    assert Store(store.path).state("offsite.last_success") == "second"
