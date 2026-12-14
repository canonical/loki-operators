# Copyright 2026 Canonical Ltd.
# See LICENSE file for licensing details.

"""Tests that logging consumers get a single, load-balanced push endpoint.

Same class of bug as https://github.com/canonical/mimir-operators/issues/510: publishing
the per-unit FQDN makes a scaled-up coordinator look like N distinct Loki push endpoints,
so senders fan out their logs instead of letting kube-proxy load balance them.
"""

import json
from unittest.mock import MagicMock, PropertyMock, patch

from scenario import Context, Model, Relation, State

from charm import NGINX_PORT

APP_NAME = "loki"
MODEL_NAME = "test"
SERVICE_FQDN = f"{APP_NAME}.{MODEL_NAME}.svc.cluster.local"


def _unit_fqdn(unit_id: int) -> str:
    """The per-unit (headless service) FQDN, as resolved inside a Loki pod."""
    return f"{APP_NAME}-{unit_id}.{APP_NAME}-endpoints.{MODEL_NAME}.svc.cluster.local"


def _published_push_url(
    loki_charm,
    unit_id: int,
    s3,
    all_worker,
    nginx_container,
    nginx_prometheus_exporter_container,
) -> str:
    """Run a logging hook on the given unit and return the push URL it published."""
    logging = Relation("logging")
    state = State(
        relations=[s3, all_worker, logging],
        leader=(unit_id == 0),
        containers=[nginx_container, nginx_prometheus_exporter_container],
        model=Model(name=MODEL_NAME),
    )

    context = Context(charm_type=loki_charm, app_name=APP_NAME, unit_id=unit_id)
    with patch(
        "charm.LokiCoordinatorK8SOperatorCharm.hostname",
        PropertyMock(return_value=_unit_fqdn(unit_id)),
    ):
        with patch("socket.getfqdn", MagicMock(return_value=_unit_fqdn(unit_id))):
            state_out = context.run(context.on.relation_changed(logging), state)

    return json.loads(state_out.get_relation(logging.id).local_unit_data["endpoint"])["url"]


@patch("charm.LokiCoordinatorK8SOperatorCharm._set_alerts", MagicMock())
def test_scaled_coordinator_publishes_one_load_balanced_push_url(
    loki_charm, s3, all_worker, nginx_container, nginx_prometheus_exporter_container,
):
    """A scaled-up coordinator must look like a single Loki push endpoint to senders."""
    # GIVEN a coordinator scaled to three units, with no ingress in front of it
    unit_ids = (0, 1, 2)

    # WHEN each unit publishes its Loki push endpoint
    published_urls = [
        _published_push_url(
            loki_charm,
            unit_id,
            s3,
            all_worker,
            nginx_container,
            nginx_prometheus_exporter_container,
        )
        for unit_id in unit_ids
    ]

    # THEN every unit advertises the very same URL, so the consumer library deduplicates
    # them into a single client instead of one client per unit
    assert len(set(published_urls)) == 1, (
        "Each unit advertises a different push URL, so senders will fan out their logs "
        f"across {len(unit_ids)} endpoints: {published_urls}"
    )

    # AND that URL points at the ClusterIP Service, letting kube-proxy load balance the
    # pushes across all coordinator units
    assert published_urls[0] == f"http://{SERVICE_FQDN}:{NGINX_PORT}/loki/api/v1/push"

    # AND no unit leaks its own pod FQDN, which would pin a sender to a single unit
    for unit_id, url in zip(unit_ids, published_urls):
        assert _unit_fqdn(unit_id) not in url
