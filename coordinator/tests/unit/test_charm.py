import json
from unittest.mock import MagicMock, PropertyMock, patch

import pytest as pytest
from charms.traefik_k8s.v2.ingress import IngressPerAppRequirer
from coordinated_workers.coordinator import Coordinator
from helpers import get_worker_config
from ops.model import BlockedStatus
from scenario import Container, Exec, Model, Relation, State

from charm import NGINX_PORT
from loki_config import (
    LOKI_ROLES_CONFIG,
    MINIMAL_DEPLOYMENT,
)

# App name as derived by the `context` fixture from charmcraft.yaml, plus a pinned model
# name, so that expected Service URLs can be written out in full.
APP_NAME = "loki-coordinator-k8s"
MODEL_NAME = "test"


@patch("coordinated_workers.coordinator.Coordinator.__init__", return_value=None)
@pytest.mark.parametrize(
    "roles, expected",
    (
        ({"querier": 1}, False),
        ({"distributor": 1}, False),
        ({"distributor": 1, "ingester": 1}, False),
        (dict.fromkeys(MINIMAL_DEPLOYMENT, 1), True),
    ),
)
def test_coherent(mock_coordinator, roles, expected):
    mc = Coordinator(None, None, "", "", 0, None, None, None)  # type: ignore
    cluster_mock = MagicMock()
    cluster_mock.gather_roles = MagicMock(return_value=roles)
    mc.cluster = cluster_mock
    mc._override_coherency_checker = None
    mc._roles_config = LOKI_ROLES_CONFIG

    assert mc.is_coherent is expected

@pytest.mark.parametrize(
    "set_config",
    [
        True,
        False
    ]
)
def test_reporting_config(context, s3, all_worker, nginx_container, nginx_prometheus_exporter_container, set_config):
    """Ensure the coordinator sends the correct config for analytics and reporting to the worker."""
    # GIVEN the config for reporting in Loki Coordinator is set to a boolean
    config_value: str = set_config
    config = {"reporting_enabled": config_value}

    state_in = State(
        relations=[
            s3,
            all_worker,
        ],
        containers=[nginx_container, nginx_prometheus_exporter_container],
        leader=True,
        config=config
    )

    # WHEN a worker enters a relation to a coordinator
    with context(context.on.relation_joined(all_worker), state_in) as mgr:
        state_out = mgr.run()

        # THEN the worker should have the correct boolean value for reporting in analytics
        config = get_worker_config(state_out.relations, "loki-cluster", "analytics")
        assert config["reporting_enabled"] == set_config

@pytest.mark.parametrize(
    "retention_period, expected_config",
    [
        (0, {'retention_enabled': False, 'working_directory': '/loki/persisted/compactor'}),
        (10, {'retention_enabled': True, 'working_directory': '/loki/persisted/compactor', 'delete_request_store': 's3'}),
    ]
)
def test_retention(context, s3, all_worker, nginx_container, nginx_prometheus_exporter_container, retention_period, expected_config):
    """Ensure the coordinator sends the correct config for analytics and reporting to the worker."""
    # GIVEN the config for reporting in Loki Coordinator is set to a boolean
    config_value: str = retention_period
    config = {"retention-period": config_value}

    state_in = State(
        relations=[
            s3,
            all_worker,
        ],
        containers=[nginx_container, nginx_prometheus_exporter_container],
        leader=True,
        config=config
    )

    # WHEN a worker enters a relation to a coordinator
    with context(context.on.relation_joined(all_worker), state_in) as mgr:
        state_out = mgr.run()

        # THEN the worker should correctly enable/disable retention
        config = get_worker_config(state_out.relations, "loki-cluster", "compactor")
        assert config == expected_config


@patch("charm.LokiCoordinatorK8SOperatorCharm._set_alerts", MagicMock())
def test_logging_endpoint_uses_service_url_without_ingress(
    context,
    s3,
    all_worker,
    nginx_container,
    nginx_prometheus_exporter_container,
):
    """Test that the logging endpoint uses the ClusterIP Service URL when ingress is absent.

    `getfqdn()` is patched because a non-pod hostname makes `app_hostname()` fall through
    and return it unchanged, hiding any difference between the Service and unit URLs.
    """
    # GIVEN a logging consumer related to Loki without ingress, on a unit that resolves
    # to a pod FQDN as it would in a real deployment
    pod_fqdn = f"{APP_NAME}-0.{APP_NAME}-endpoints.{MODEL_NAME}.svc.cluster.local"
    logging_rel = Relation("logging")

    state_in = State(
        relations=[s3, all_worker, logging_rel],
        containers=[nginx_container, nginx_prometheus_exporter_container],
        leader=True,
        model=Model(name=MODEL_NAME),
    )

    # WHEN the logging relation changes
    with patch("socket.getfqdn", MagicMock(return_value=pod_fqdn)):
        state_out = context.run(context.on.relation_changed(logging_rel), state_in)

    # THEN the published endpoint points at the ClusterIP Service, not at this unit
    logging_out = state_out.get_relation(logging_rel.id)
    endpoint = json.loads(logging_out.local_unit_data["endpoint"])
    expected_url = (
        f"http://{APP_NAME}.{MODEL_NAME}.svc.cluster.local:{NGINX_PORT}/loki/api/v1/push"
    )
    assert endpoint["url"] == expected_url
    assert pod_fqdn not in endpoint["url"]


def test_logging_endpoint_uses_external_url_with_ingress(
    context,
    s3,
    all_worker,
    nginx_prometheus_exporter_container,
):
    """Test that the logging endpoint uses the ingress URL when ingress is available.

    This is the fix for the bug where the logging relation endpoint always rendered
    http with socket.getfqdn() instead of https and the external_url when ingress
    (e.g. Traefik) is configured.
    """
    # GIVEN a logging consumer is related to Loki with ingress (Traefik) available
    traefik_url = "http://10.0.0.1/test-model-loki"
    logging_rel = Relation("logging")

    nginx_with_traefik = Container(
        "nginx",
        can_connect=True,
        execs={
            Exec(
                ["lokitool", "rules", "sync", f"--address={traefik_url}", "--id=fake"],
                return_code=0,
            ),
            Exec(["update-ca-certificates", "--fresh"], return_code=0),
            Exec(["nginx", "-s", "reload"], return_code=0),
        },
    )

    state_in = State(
        relations=[s3, all_worker, logging_rel],
        containers=[nginx_with_traefik, nginx_prometheus_exporter_container],
        leader=True,
    )

    # WHEN the logging relation changes and ingress is available
    with patch.object(IngressPerAppRequirer, "url", new_callable=PropertyMock, return_value=traefik_url):
        state_out = context.run(context.on.relation_changed(logging_rel), state_in)

    # THEN the endpoint published in the logging relation data uses the external (ingress) URL
    logging_out = state_out.get_relation(logging_rel.id)
    endpoint = json.loads(logging_out.local_unit_data["endpoint"])
    assert endpoint["url"] == f"{traefik_url}/loki/api/v1/push"


def _remote_write_relation(*remote_writes):
    """Build a `send-remote-write` relation with one remote unit per entry in `remote_writes`."""
    return Relation(
        "send-remote-write",
        remote_units_data={
            i: {"remote_write": json.dumps({"url": url})} for i, url in enumerate(remote_writes)
        },
    )


def test_remote_write_not_configured_without_endpoints(
    context, s3, all_worker, nginx_container, nginx_prometheus_exporter_container
):
    """Test that the ruler has no remote_write block when no remote-write endpoint is related."""
    # GIVEN a coordinator with workers but no send-remote-write relation
    state_in = State(
        relations=[s3, all_worker],
        containers=[nginx_container, nginx_prometheus_exporter_container],
        leader=True,
    )

    # WHEN the worker config is rendered
    state_out = context.run(context.on.config_changed(), state_in)

    # THEN the ruler config does not enable remote_write
    config = get_worker_config(state_out.relations, "loki-cluster", "ruler")
    assert "remote_write" not in config


def test_remote_write_uses_first_sorted_endpoint(
    context, s3, all_worker, nginx_container, nginx_prometheus_exporter_container
):
    """Test that the ruler remote_writes to the lexicographically first endpoint URL."""
    # GIVEN a send-remote-write relation with two remote units
    later = "http://mimir-1.example/api/v1/push"
    earlier = "http://mimir-0.example/api/v1/push"
    remote_write = _remote_write_relation(later, earlier)
    state_in = State(
        relations=[s3, all_worker, remote_write],
        containers=[nginx_container, nginx_prometheus_exporter_container],
        leader=True,
    )

    # WHEN the worker config is rendered
    state_out = context.run(context.on.relation_changed(remote_write), state_in)

    # THEN the ruler remote_writes to the first sorted endpoint
    config = get_worker_config(state_out.relations, "loki-cluster", "ruler")
    assert config["remote_write"]["clients"]["prometheus"]["url"] == earlier


def test_remote_write_deduplicates_identical_endpoints(
    context, s3, all_worker, nginx_container, nginx_prometheus_exporter_container
):
    """Test that several units advertising the same URL yield that single URL."""
    # GIVEN two remote units advertising the same remote-write URL (e.g. behind one ingress)
    url = "http://mimir.example/api/v1/push"
    remote_write = _remote_write_relation(url, url)
    state_in = State(
        relations=[s3, all_worker, remote_write],
        containers=[nginx_container, nginx_prometheus_exporter_container],
        leader=True,
    )

    # WHEN the worker config is rendered
    state_out = context.run(context.on.relation_changed(remote_write), state_in)

    # THEN the ruler remote_writes to that URL
    config = get_worker_config(state_out.relations, "loki-cluster", "ruler")
    assert config["remote_write"]["clients"]["prometheus"]["url"] == url


def test_remote_write_removed_when_relation_broken(
    context, s3, all_worker, nginx_container, nginx_prometheus_exporter_container
):
    """Test that breaking the send-remote-write relation removes remote_write from the ruler."""
    # GIVEN a coordinator related over send-remote-write
    remote_write = _remote_write_relation("http://mimir.example/api/v1/push")
    state_in = State(
        relations=[s3, all_worker, remote_write],
        containers=[nginx_container, nginx_prometheus_exporter_container],
        leader=True,
    )

    # WHEN the relation is broken
    state_out = context.run(context.on.relation_broken(remote_write), state_in)

    # THEN the ruler config has neither remote_write nor a WAL
    config = get_worker_config(state_out.relations, "loki-cluster", "ruler")
    assert "remote_write" not in config
    assert "wal" not in config


@pytest.mark.parametrize(
    "url, expected_port",
    [
        ("http://mimir.example:8080/api/v1/push", 8080),
        ("https://mimir.example/api/v1/push", 443),
        ("http://mimir.example/api/v1/push", 80),
    ],
)
def test_remote_write_mesh_policies_target_endpoint_port(
    context, s3, all_worker, nginx_container, nginx_prometheus_exporter_container, url, expected_port
):
    """Test that workers get one policy per related remote-write app, on the endpoint's port."""
    # GIVEN a coordinator with a worker app related to a remote-write provider
    remote_write = Relation(
        "send-remote-write",
        remote_app_name="mimir",
        remote_units_data={0: {"remote_write": json.dumps({"url": url})}},
    )
    state_in = State(
        relations=[s3, all_worker, remote_write],
        containers=[nginx_container, nginx_prometheus_exporter_container],
        leader=True,
    )

    # WHEN the mesh policies are built
    with context(context.on.update_status(), state_in) as mgr:
        policies = mgr.charm._remote_write_mesh_policies()

    # THEN the worker app is allowed to reach the remote-write app on that port
    assert [
        (p.source_app_name, p.target_app_name, [e.ports for e in p.endpoints]) for p in policies
    ] == [("worker", "mimir", [[expected_port]])]


def test_remote_write_mesh_policies_empty_without_endpoint(
    context, s3, all_worker, nginx_container, nginx_prometheus_exporter_container
):
    """Test that no remote-write policy is built while the provider has published no URL."""
    # GIVEN a remote-write relation whose remote unit has not published an endpoint yet
    remote_write = Relation("send-remote-write", remote_app_name="mimir")
    state_in = State(
        relations=[s3, all_worker, remote_write],
        containers=[nginx_container, nginx_prometheus_exporter_container],
        leader=True,
    )

    # WHEN the mesh policies are built
    with context(context.on.update_status(), state_in) as mgr:
        policies = mgr.charm._remote_write_mesh_policies()

    # THEN no policy is created
    assert policies == []


@pytest.mark.parametrize(
    "max_chunk_age, expected_status",
    [
        ("2h", "active"),
        ("30m", "active"),
        ("1h", "active"),
        ("0s", "active"),
        ("2hours", "blocked"),
        ("banana", "blocked"),
        ("5min", "blocked"),
    ],
)
def test_config_max_chunk_age_validation(
    context, s3, all_worker, nginx_container, nginx_prometheus_exporter_container,
    max_chunk_age, expected_status,
):
    """Ensure valid/invalid max-chunk-age values result in correct status."""
    config = {"max-chunk-age": max_chunk_age}

    state_in = State(
        relations=[s3, all_worker],
        containers=[nginx_container, nginx_prometheus_exporter_container],
        leader=True,
        config=config,
    )

    with context(context.on.collect_unit_status(), state_in) as mgr:
        state_out = mgr.run()
        assert state_out.unit_status.name == expected_status


@pytest.mark.parametrize(
    "max_chunk_age, expected_value",
    [
        ("2h", "2h"),
        ("30m", "30m"),
        ("0m", "0m"),
        ("1d", "1d"),
        ("1w", "1w"),
    ],
)
def test_config_max_chunk_age_worker_config(
    context, s3, all_worker, nginx_container, nginx_prometheus_exporter_container,
    max_chunk_age, expected_value,
):
    """Ensure max_chunk_age flows through to the worker relation databag."""
    config = {"max-chunk-age": max_chunk_age}

    state_in = State(
        relations=[s3, all_worker],
        containers=[nginx_container, nginx_prometheus_exporter_container],
        leader=True,
        config=config,
    )

    with context(context.on.relation_joined(all_worker), state_in) as mgr:
        state_out = mgr.run()
        ingester = get_worker_config(state_out.relations, "loki-cluster", "ingester")
        assert ingester["max_chunk_age"] == expected_value


@pytest.mark.parametrize(
    "client_max_body_size",
    ["1m", "512k", "10m", "1g", "0"],
)
def test_client_max_body_size_config(
    context,
    s3,
    all_worker,
    nginx_container,
    nginx_prometheus_exporter_container,
    client_max_body_size,
):
    """Ensure a valid client_max_body_size is forwarded to the nginx configuration."""
    # GIVEN a coordinator charm related to s3 and a worker, with client_max_body_size set
    state_in = State(
        relations=[s3, all_worker],
        containers=[nginx_container, nginx_prometheus_exporter_container],
        leader=True,
        config={"client_max_body_size": client_max_body_size},
    )

    # WHEN the charm is deployed and reconciles
    with context(context.on.relation_joined(all_worker), state_in) as mgr:
        mgr.run()
        # THEN the charm's nginx config carries the configured value
        assert (
            mgr.charm.coordinator._charm_nginx_config._client_max_body_size == client_max_body_size
        )
        # AND the coordinator's nginx config rebuild preserves it
        assert (
            mgr.charm.coordinator._build_nginx_config()._client_max_body_size
            == client_max_body_size
        )


@pytest.mark.parametrize(
    "client_max_body_size",
    ["100", "10MB", "m", "1 m"],
)
def test_invalid_client_max_body_size_blocks_unit(
    context,
    s3,
    all_worker,
    nginx_container,
    nginx_prometheus_exporter_container,
    client_max_body_size,
):
    """Ensure an invalid client_max_body_size blocks the unit and falls back to nginx's default."""
    # GIVEN a coordinator charm related to s3 and a worker, with an invalid client_max_body_size
    state_in = State(
        relations=[s3, all_worker],
        containers=[nginx_container, nginx_prometheus_exporter_container],
        leader=True,
        config={"client_max_body_size": client_max_body_size},
    )

    # WHEN the charm is deployed and reconciles
    with context(context.on.relation_joined(all_worker), state_in) as mgr:
        state_out = mgr.run()
        # THEN the nginx config falls back to nginx's default
        assert mgr.charm.coordinator._charm_nginx_config._client_max_body_size == "1m"

    # AND the unit is blocked with an actionable message
    status = state_out.unit_status
    assert isinstance(status, BlockedStatus)
    assert "client_max_body_size" in status.message
