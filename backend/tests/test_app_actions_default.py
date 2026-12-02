"""Tests never reach the real Docker for the container actions or Vegapunk's own id."""

from tests.helpers import RecordingActions


def test_the_app_gets_fake_container_actions_by_default(client):
    actions = client.app.state.executor._actions
    assert isinstance(actions, RecordingActions)
    assert client.app.state.executor.own_id is None
    assert actions.run("c1", "restart", stop_timeout=30) == "Restarted."
    assert actions.calls == [("c1", "restart")]


def test_a_test_can_pass_its_own_actions(settings):
    from fastapi.testclient import TestClient

    from vegapunk.app import create_app

    class Mine(RecordingActions):
        def own_id(self):
            return "mine"

    with TestClient(create_app(settings, make_actions=lambda s: Mine())) as c:
        assert c.app.state.executor.own_id == "mine"
