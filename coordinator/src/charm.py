#!/usr/bin/env python3
# Copyright 2024 Canonical
# See LICENSE file for licensing details.

"""Charm the service.

Refer to the following post for a quick-start guide that will help you
develop a new k8s charm using the Operator Framework:

https://discourse.charmhub.io/t/4208
"""

import hashlib
import logging
import socket
from typing import Any, Dict, List, Optional, Union, cast
from urllib.parse import urlparse

import ops
import yaml
from canonical_service_mesh.k8s.resource_manager import (
    PolicyResourceManager,
)
from charmlibs.interfaces.service_mesh import (
    AppPolicy,
    Endpoint,
    MeshPolicy,
    Method,
    PolicyTargetType,
    UnitPolicy,
)
from charmlibs.nginx_k8s import NginxConfig
from charms.alertmanager_k8s.v1.alertmanager_dispatch import AlertmanagerConsumer
from charms.catalogue_k8s.v1.catalogue import CatalogueItem
from charms.grafana_k8s.v1.grafana_source import GrafanaSourceProvider
from charms.loki_k8s.v1.loki_push_api import LokiPushApiProvider
from charms.prometheus_k8s.v1.prometheus_remote_write import PrometheusRemoteWriteConsumer
from charms.traefik_k8s.v2.ingress import IngressPerAppReadyEvent, IngressPerAppRequirer
from coordinated_workers.coordinator import Coordinator
from coordinated_workers.helpers import (
    NON_RECONCILABLE_EVENTS,
    VALID_CLIENT_MAX_BODY_SIZE_REGEX,
)
from coordinated_workers.telemetry_correlation import TelemetryCorrelation
from coordinated_workers.worker_telemetry import WorkerTelemetryProxyConfig
from cosl import (
    AlertRulesCustomization,
    AlertRulesCustomizationError,
    AlertRulesCustomizationValidationError,
)
from cosl.interfaces.datasource_exchange import DatasourceDict
from cosl.reconciler import all_events, observe_events
from cosl.time_validation import is_valid_timespec
from lightkube import Client
from ops.model import ActiveStatus, BlockedStatus, ModelError
from ops.pebble import Error as PebbleError

from loki_config import GRPC_LISTEN_PORT, HTTP_LISTEN_PORT, LOKI_ROLES_CONFIG, LokiConfig
from nginx_config import NginxHelper

# Log messages can be retrieved using juju debug-log
logger = logging.getLogger(__name__)

RULES_DIR = "/etc/loki-alerts/rules"
ALERTS_HASH_PATH = "/etc/loki-alerts/alerts.sha256"
NGINX_PORT = NginxHelper.port

# Alertmanager's HTTP API port (alertmanager-k8s _ports.api = 9093). Alerts are POSTed here.
ALERTMANAGER_API_PORT = 9093


def _truncate_label_value(value: str, max_length: int = 63) -> str:
    """Truncate a Kubernetes label value to fit within the max length."""
    if len(value) <= max_length:
        return value
    digest = hashlib.sha256(value.encode()).hexdigest()[:8]
    # Leave room for a dash + 8-char hash suffix.
    return f"{value[: max_length - 9]}-{digest}"


class LokiCoordinatorK8SOperatorCharm(ops.CharmBase):
    """Charm the service."""

    _stored = ops.StoredState()

    def __init__(self, *args: Any):
        super().__init__(*args)
        self._stored.set_default(alert_rules_customization_invalid=False)

        self._nginx_container = self.unit.get_container("nginx")
        self._nginx_prometheus_exporter_container = self.unit.get_container(
            "nginx-prometheus-exporter"
        )
        self._nginx_helper = NginxHelper(self._nginx_container)
        self.ingress = IngressPerAppRequirer(
            charm=self,
            strip_prefix=True,
            scheme=lambda: urlparse(self.internal_url).scheme,
        )
        self.alertmanager_consumer = AlertmanagerConsumer(self, relation_name="alertmanager")
        self.remote_write_consumer = PrometheusRemoteWriteConsumer(
            self,
            relation_name="send-remote-write",
            peer_relation_name="loki-peers",
            forward_alert_rules=False,
        )
        self._max_chunk_age: str = str(self.model.config.get("max-chunk-age", "2h"))
        self.coordinator = Coordinator(
            charm=self,
            roles_config=LOKI_ROLES_CONFIG,
            external_url=self.external_url,
            worker_metrics_port=3100,
            endpoints={
                "certificates": "certificates",
                "cluster": "loki-cluster",
                "grafana-dashboards": "grafana-dashboards-provider",
                "logging": "logging-consumer",
                "metrics": "self-metrics-endpoint",
                "charm-tracing": "charm-tracing",
                "workload-tracing": "workload-tracing",
                "s3": "s3",
                "send-datasource": "send-datasource",
                "receive-datasource": None,
                "catalogue": "catalogue",
                "service-mesh": "service-mesh",
                "service-mesh-provide-cmr-mesh": "provide-cmr-mesh",
                "service-mesh-require-cmr-mesh": "require-cmr-mesh",
            },
            nginx_config=NginxConfig(
                server_name=self.hostname,
                upstream_configs=self._nginx_helper.upstreams(),
                server_ports_to_locations=self._nginx_helper.server_ports_to_locations(),
                enable_health_check=True,
                enable_status_page=True,
                client_max_body_size=self._client_max_body_size,
            ),
            workers_config=LokiConfig(
                alertmanager_urls=self.alertmanager_consumer.get_cluster_info(),
                remote_write_url=self._remote_write_url(),
                max_chunk_age=self._max_chunk_age,
            ).config,
            worker_ports=lambda _: (HTTP_LISTEN_PORT, GRPC_LISTEN_PORT),
            workload_tracing_protocols=["jaeger_thrift_http"],
            catalogue_item=self._catalogue_item,
            worker_telemetry_proxy_config=self._worker_telemetry_proxy_config,
            charm_mesh_policies=self._charm_mesh_policies,
            peer_relation="loki-peers",
        )

        # The nginx-prometheus-exporter must scrape nginx on the single API port
        # regardless of TLS state.
        self.coordinator.nginx_exporter._nginx_port = NGINX_PORT
        self.coordinator.nginx_exporter._nginx_tls_port = NGINX_PORT

        # needs to be after the Coordinator definition in order to push certificates before checking
        # if they exist
        if port := urlparse(self.internal_url).port:
            self.ingress.provide_ingress_requirements(port=port)
        self._telemetry_correlation = TelemetryCorrelation(
            app_name=self.app.name,
            grafana_source_relations=self.model.relations["grafana-source"],
            datasource_exchange_relations=self.model.relations["send-datasource"]
        )
        self.grafana_source = GrafanaSourceProvider(
            self,
            source_type="loki",
            extra_fields=self._build_grafana_source_extra_fields(),
            secure_extra_fields={"httpHeaderValue1": "anonymous"},
            app_datasource_url=self.ingress.url or self._service_url,
        )

        # Publish the app-level URL rather than this unit's FQDN, so that senders see a
        # single endpoint and kube-proxy load balances the pushes across all units.
        app_url = urlparse(self._app_url)
        self.loki_provider = LokiPushApiProvider(
            self,
            address=app_url.hostname or self.hostname,
            port=app_url.port or NGINX_PORT,
            scheme=app_url.scheme,
            path=f"{app_url.path}/loki/api/v1/push",
        )
        self.framework.observe(self.on.logging_relation_changed, self._on_logging_relation_changed)
        self.framework.observe(self.on.collect_unit_status, self._on_collect_unit_status)
        self.framework.observe(self.ingress.on.ready, self._on_ingress_ready)
        self.framework.observe(self.ingress.on.revoked, self._on_ingress_revoked)
        self.framework.observe(
            self.on.certificates_relation_broken, self._on_certificates_changed
        )
        self.loki_provider.update_endpoint(url=self._app_url)

        # Register (rather than directly call) our own reconcile. Observers run in
        # registration order, and Coordinator's reconcile was registered first (it publishes
        # the worker config and reconciles nginx), so it always runs before our alert-rule
        # sync. This prevents a slow alert-rule sync from delaying the worker config
        # publication and causing an avoidable worker outage.
        observe_events(self, all_events.difference(NON_RECONCILABLE_EVENTS), self._reconcile)

    def _on_ingress_ready(self, event: IngressPerAppReadyEvent):
        """Log the obtained ingress address.

        This event refreshes the LokiPushApiProvider address.
        """
        logger.info("Ingress for app ready on '%s'", event.url)
        if self.coordinator.can_handle_events:
            self._reconcile()

    def _on_ingress_revoked(self, _) -> None:
        """Ingress address revoked: reconcile all downstream relation URLs."""
        logger.info("Ingress for app revoked")
        if self.coordinator.can_handle_events:
            self._reconcile()

    def _on_certificates_changed(self, _) -> None:
        """Certificates relation changed: reconcile ingress scheme/port."""
        if self.coordinator.can_handle_events:
            self._reconcile()

    ######################
    # === PROPERTIES === #
    ######################

    @property
    def hostname(self) -> str:
        """Unit's hostname."""
        return socket.getfqdn()

    @property
    def _client_max_body_size(self) -> str:
        """Return the configured client_max_body_size, falling back to nginx's default if invalid."""
        client_max_body_size = cast(str, self.config.get("client_max_body_size", "1m"))
        if VALID_CLIENT_MAX_BODY_SIZE_REGEX.match(client_max_body_size):
            return client_max_body_size
        return "1m"

    @property
    def internal_url(self) -> str:
        """Returns workload's FQDN. Used for ingress."""
        scheme = "http"
        if hasattr(self, "coordinator") and self.coordinator.nginx.are_certificates_on_disk:
            scheme = "https"
        return f"{scheme}://{self.hostname}:{NGINX_PORT}"

    @property
    def external_url(self) -> str:
        """Return the external hostname to be passed to ingress via the relation."""
        try:
            if ingress_url := self.ingress.url:
                return ingress_url
        except ModelError as e:
            logger.error("Failed obtaining external url: %s.", e)
        return self.internal_url

    @property
    def _app_url(self) -> str:
        """Return the URL senders should be pointed at.

        This is the ingress URL if one is available, and the ClusterIP Service URL
        otherwise. Unlike `external_url`, it never falls back to this unit's FQDN: a
        scaled coordinator must advertise a single endpoint so that senders deduplicate
        it and kube-proxy load balances the traffic across all units.
        """
        try:
            if ingress_url := self.ingress.url:
                return ingress_url
        except ModelError as e:
            logger.error("Failed obtaining external url: %s.", e)
        return self._service_url

    @property
    def _service_url(self) -> str:
        """Return the K8s service URL (without unit prefix) for app-level datasources."""
        scheme = "http"
        if hasattr(self, "coordinator") and self.coordinator.nginx.are_certificates_on_disk:
            scheme = "https"
        # We use the ClusterIP service, not the headless service to avoid https://github.com/canonical/loki-operators/issues/228.
        service_hostname = self.coordinator.app_hostname(
            self.hostname, self.app.name, self.model.name
        )
        return f"{scheme}://{service_hostname}:{NGINX_PORT}"

    @property
    def _catalogue_item(self) -> CatalogueItem:
        api_endpoints = {
            "Instant query": "/loki/api/v1/query",
            "Query range": "/loki/api/v1/query_range",
            "Labels": "/loki/api/v1/labels",
            "Label values": "/loki/api/v1/label/<name>/values",
            "Alerts": "/prometheus/api/v1/alerts",
            "Format query": "/loki/api/v1/format_query"
        }
        """A catalogue application entry for this Loki instance."""
        return CatalogueItem(
            name="Loki",
            icon="text",
            url="",
            description=(
                "Loki provides a horizontally scalable, highly available, "
                "multi-tenant, log aggregation system. "
                "(no user interface available)"
            ),
            api_docs="https://grafana.com/docs/loki/latest/reference/loki-http-api/",
            api_endpoints={key: f"{self.external_url}{path}" for key, path in api_endpoints.items()},
        )

    @property
    def _charm_mesh_policies(self) -> List[Union[AppPolicy, UnitPolicy]]:
        """Return the mesh policies specific to Loki."""
        return [
            # Allow access to the Loki logging API port for charms related over the logging relation.
            # This is a unit policy as loki's unit address is published for receiving logs.
            UnitPolicy(
                relation="logging",
                ports=[NGINX_PORT],
            ),
            # Senders push to loki via the ClusterIP Service (see _service_url).
            AppPolicy(
                relation="logging",
                endpoints=[
                    Endpoint(
                        ports=[NGINX_PORT],
                        methods=[Method.post],
                        paths=["*"],  # allow all paths for now; tighten later
                    )
                ],
            ),
            # Allow access to the Loki logging API port for charms related over the grafana_source relation.
            # This is a unit policy as loki's unit address is published. Incase of ingress url, this is handled by the service_mesh ingress.
            # Kept for unit-addressed access; note that Grafana queries the coordinator via the
            # ClusterIP Service (see _service_url), which requires the L7 AppPolicy below.
            UnitPolicy(
                relation="grafana-source",
                ports=[NGINX_PORT],
            ),
            # Grafana queries Loki via the ClusterIP Service (see _service_url), so an
            # L7 AppPolicy (targetRefs: Service) is required in addition to the UnitPolicy above.
            AppPolicy(
                relation="grafana-source",
                endpoints=[
                    Endpoint(
                        ports=[NGINX_PORT],
                        methods=[Method.get, Method.post],
                        paths=["*"],  # allow all paths for now; tighten later
                    )
                ],
            ),

        ]

    @property
    def _worker_telemetry_proxy_config(self) -> WorkerTelemetryProxyConfig:
        """Get the http and https ports for proxying worker telemetry."""
        return WorkerTelemetryProxyConfig(
            http_port=NGINX_PORT,
            https_port=NGINX_PORT,
        )

    ###################################
    # === WORKER EGRESS MESH POLICY === #
    ###################################
    # Alerts (Alertmanager) and recording rules (remote-write) are sent by the ruler, which runs in
    # the worker pods. Cross-app egress from the workers needs explicit authorization in the mesh.

    def _worker_apps(self) -> List[str]:
        """Return the worker app names allowed to reach the ruler's egress targets.

        Notes:
         - For simplicity we authorize *all* cluster worker apps. This can be tightened in the future.
         - `gather_topology()` is unit-derived, so a worker app with no reporting units will not appear.
        """
        return sorted(
            {unit["application"] for unit in self.coordinator.cluster.gather_topology()}
        )

    def _related_app_names(self, relation_name: str) -> List[str]:
        """Return the remote app names related over `relation_name`."""
        return sorted(
            {rel.app.name for rel in self.model.relations.get(relation_name, []) if rel.app}
        )

    def _worker_egress_policies(self, target_apps: List[str], port: int) -> List[MeshPolicy]:
        """Build L4 policies allowing every cluster worker to reach each of `target_apps` on `port`."""
        return [
            MeshPolicy(
                source_namespace=self.model.name,
                source_app_name=source_app,
                target_namespace=self.model.name,
                target_app_name=target_app,
                target_type=PolicyTargetType.unit,
                endpoints=[Endpoint(ports=[port])],
            )
            for target_app in target_apps
            for source_app in self._worker_apps()
        ]

    def _alerting_mesh_policies(self) -> List[MeshPolicy]:
        """Build policies allowing cluster workers to reach Alertmanager."""
        return self._worker_egress_policies(
            self._related_app_names("alertmanager"), ALERTMANAGER_API_PORT
        )

    def _remote_write_mesh_policies(self) -> List[MeshPolicy]:
        """Build policies allowing cluster workers to reach the remote-write endpoint."""
        url = self._remote_write_url()
        if not url:
            return []
        parsed = urlparse(url)
        port = parsed.port or (443 if parsed.scheme == "https" else 80)
        return self._worker_egress_policies(self._related_app_names("send-remote-write"), port)

    def _worker_egress_policy_resource_manager(self, scope_suffix: str) -> PolicyResourceManager:
        """PolicyResourceManager scoped to one kind of worker egress policies."""
        instance = _truncate_label_value(f"{self.app.name}-{self.model.name}")
        scope = _truncate_label_value(f"{self.app.name}-{self.model.name}-{scope_suffix}")
        return PolicyResourceManager(
            charm=self,
            lightkube_client=Client(  # type: ignore
                namespace=self.model.name, field_manager=f"{self.app.name}-{self.model.name}"
            ),
            labels={
                "app.kubernetes.io/instance": instance,
                "kubernetes-resource-handler-scope": scope,
            },
            logger=logger,
        )

    def _reconcile_worker_egress_mesh_policies(self) -> None:
        """Reconcile the worker -> Alertmanager and worker -> remote-write auth policies.

        Mirroring the cluster-internal policy pattern in coordinated_workers.service_mesh.
        Each kind has its own scope so that reconciling one never prunes the other.
        """
        mesh = self.coordinator._mesh
        if not mesh:
            return
        mesh_type = mesh.mesh_type()
        for scope_suffix, build_policies in (
            ("alerting", self._alerting_mesh_policies),
            ("remote-write", self._remote_write_mesh_policies),
        ):
            prm = self._worker_egress_policy_resource_manager(scope_suffix)
            if mesh_type:
                policies = build_policies()
                logger.info(
                    "Reconciling %d worker->%s mesh policies (mesh_type=%s).",
                    len(policies),
                    scope_suffix,
                    mesh_type,
                )
                prm.reconcile(policies, mesh_type)
            else:
                # No active service-mesh relation: clean up any policies we previously created.
                prm.delete()

    ###########################
    # === UTILITY METHODS === #
    ###########################

    def _pull(self, path: str) -> Optional[str]:
        """Pull file from container (without raising pebble errors).

        Returns:
            File contents if exists; None otherwise.
        """
        try:
            return cast(str, self._nginx_container.pull(path, encoding="utf-8").read())
        except (FileNotFoundError, PebbleError):
            # Drop FileNotFoundError https://github.com/canonical/operator/issues/896
            return None

    def _push(self, path: str, contents: Any):
        """Push file to container, creating subdirs as necessary."""
        self._nginx_container.push(path, contents, make_dirs=True, encoding="utf-8")

    def _push_alert_rules(self, alerts: Dict[str, Any]) -> List[str]:
        """Pushes alert rules from a rules file to the nginx container.

        Args:
            alerts: a dictionary of alert rule files, fetched from
                either a metrics consumer or a remote write provider.
        """
        paths = []
        for topology_identifier, rules_file in alerts.items():
            filename = f"juju_{topology_identifier}.rules"
            path = f"{RULES_DIR}/{filename}"

            rules = yaml.safe_dump(rules_file)

            self._push(path, rules)
            paths.append(path)
            logger.debug("Updated alert rules file %s", filename)

        return paths

    def _ensure_lokitool(self):
        """Copy the `lokitool` binary to the `nginx` container if it's not there already.

        Assumes the nginx container can connect.
        """
        if self._nginx_container.exists("/usr/bin/lokitool"):
            return
        with open("lokitool", "rb") as f:
            self._nginx_container.push("/usr/bin/lokitool", source=f, permissions=0o744)

    def _set_alerts(self):
        """Create alert rule files for all Loki consumers.

        Assumes the nginx container can connect.
        """
        # obtain lokitool if this is the first execution
        self._ensure_lokitool()

        def sha256(hashable: Any) -> str:
            """Use instead of the builtin hash() for repeatable values."""
            if isinstance(hashable, str):
                hashable = hashable.encode("utf-8")
            return hashlib.sha256(hashable).hexdigest()

        # Parse and apply alert rule customizations
        loki_alerts = self.loki_provider.alerts
        try:
            customization = AlertRulesCustomization.from_yaml(
                cast(str, self.model.config.get("alert_rule_customizations") or ""),
                query_type="logql",
            )
        except AlertRulesCustomizationError as e:
            logger.error("An error occurred while parsing alert rule customizations: %s", e)
            customization = AlertRulesCustomization(query_type="logql")

        try:
            loki_alerts = customization.apply(loki_alerts)
            self._stored.alert_rules_customization_invalid = False
        except AlertRulesCustomizationValidationError:
            logger.info(
                "Some alerts became invalid after applying the provided customizations. "
                "ALL customizations are now dropped."
            )
            self._stored.alert_rules_customization_invalid = True
            loki_alerts = self.loki_provider.alerts
        alerts_hash = sha256(str(loki_alerts))
        alert_rules_changed = alerts_hash != self._pull(ALERTS_HASH_PATH)

        if alert_rules_changed:
            # Update the alert rules files on disk
            self._nginx_container.remove_path(RULES_DIR, recursive=True)
            rules_file_paths: List[str] = self._push_alert_rules(loki_alerts)
            # Push the alert rules to the Loki cluster (persisted in s3)
            logger.info(
                f"lokitool rules sync {' '.join(rules_file_paths)} --address={self.external_url}/loki --id=fake"
            )
            lokitool_output = self._nginx_container.pebble.exec(
                [
                    "lokitool",
                    "rules",
                    "sync",
                    *rules_file_paths,
                    f"--address={self.external_url}",
                    "--id=fake",  # multitenancy is disabled, the default tenant is 'fake'
                ],
                encoding="utf-8",
            )
            stdout = lokitool_output.stdout.read().strip() if lokitool_output.stdout else ""
            stderr = lokitool_output.stderr.read().strip() if lokitool_output.stderr else ""
            if stdout:
                logger.info(f"lokitool: {stdout}")
            if stderr:
                logger.error(f"lokitool (err): {stderr}")
                return
            # Only persist the hash once lokitool has successfully synced the rules
            self._push(ALERTS_HASH_PATH, alerts_hash)

    def _update_datasource_exchange(self) -> None:
        """Update the grafana-datasource-exchange relations."""
        if not self.unit.is_leader():
            return

        # we might have multiple grafana-source relations, this method collects them all and returns a mapping from
        # the `grafana_uid` to the contents of the `datasource_uids` field
        # for simplicity, we assume that we're sending the same data to different grafanas.
        # read more in https://discourse.charmhub.io/t/tempo-ha-docs-correlating-traces-metrics-logs/16116
        grafana_uids_to_units_to_uids = self.grafana_source.get_source_uids()
        raw_datasources: List[DatasourceDict] = []

        for grafana_uid, ds_uids in grafana_uids_to_units_to_uids.items():
            for _, ds_uid in ds_uids.items():
                raw_datasources.append({"type": "loki", "uid": ds_uid, "grafana_uid": grafana_uid})
        self.coordinator.datasource_exchange.publish(datasources=raw_datasources)

    def _remote_write_url(self) -> Optional[str]:
        """Return the remote-write endpoint URL for the ruler, if any.

        Returns:
            The URL of the remote-write endpoint. Returns None if not related, or if no
            endpoint is available.
        """
        endpoints = sorted(
            self.remote_write_consumer.endpoints, key=lambda e: e.get("url", "")
        )
        if not endpoints:
            logger.debug("No remote-write endpoints available")
            return None
        url = endpoints[0].get("url", "")
        logger.debug("Remote-write endpoint selected: %s", url)
        return url or None

    def _on_logging_relation_changed(self, event: ops.RelationChangedEvent):
        """Update the Loki push API endpoint whenever a logging relation changes.

        This ensures that the correct endpoint (including the external/ingress URL)
        is always published in the relation data, even when the logging relation is
        established before ingress is available or when Loki scales down and back up.
        """
        self.loki_provider.update_endpoint(url=self._app_url, relation=event.relation)

    def _on_collect_unit_status(self, event: ops.CollectStatusEvent):
        """Include alert-rule validation status in the unit status."""
        event.add_status(ActiveStatus())
        if not is_valid_timespec(self._max_chunk_age):
            logger.error("Invalid max-chunk-age: %s", self._max_chunk_age)
            event.add_status(BlockedStatus("Invalid max-chunk-age. See debug-log"))
        if not VALID_CLIENT_MAX_BODY_SIZE_REGEX.match(
            client_max_body_size := cast(str, self.config.get("client_max_body_size", "1m"))
        ):
            logger.error("Invalid client_max_body_size: %s", client_max_body_size)
            event.add_status(
                BlockedStatus(
                    f"Invalid client_max_body_size={client_max_body_size}. See debug-log"
                )
            )
        try:
            AlertRulesCustomization.from_yaml(
                cast(str, self.model.config.get("alert_rule_customizations") or ""),
                query_type="logql",
            )
        except AlertRulesCustomizationError as e:
            logger.error("Invalid alert rule customizations: %s", e)
            event.add_status(BlockedStatus("Invalid alert rule customizations. See debug-log"))
        if self._stored.alert_rules_customization_invalid:
            event.add_status(BlockedStatus("Unable to validate alert rule customizations. See debug-log"))
        if self.loki_provider.has_invalid_alert_rules():
            event.add_status(BlockedStatus("Invalid alert rules. See debug-log"))

    def _reconcile(self):
        # This method contains unconditional update logic, i.e. logic that should be executed
        # regardless of the event we are processing.
        if self._nginx_container.can_connect() and self.coordinator.can_handle_events:
            self._set_alerts()

        self._update_datasource_exchange()
        self.grafana_source.update_app_source(
            app_datasource_url=self.ingress.url or self._service_url
        )
        self.loki_provider.update_endpoint(url=self._app_url)
        # Open necessary service ports. Needed for telemetry proxying.
        self.unit.set_ports(NGINX_PORT)

        # Reconcile the worker -> Alertmanager / remote-write auth policies.
        self._reconcile_worker_egress_mesh_policies()

        # Re-publish ingress requirements so scheme/port reflect current TLS state.
        # The scheme lambda is evaluated at publish time, so after the Coordinator's reconcile
        # has synced certificates, this will correctly publish http or https.
        if port := urlparse(self.internal_url).port:
            self.ingress.provide_ingress_requirements(port=port)

    def _build_grafana_source_extra_fields(self) -> Dict[str, Any]:
        """Extra fields needed for the grafana-source relation, like data correlation config."""
        logs_to_traces_config = self._build_logs_to_traces_config()

        return {
            "httpHeaderName1": "X-Scope-OrgID",
            **logs_to_traces_config,
        }


    def _build_logs_to_traces_config(self) -> Dict[str, Any]:
        # TODO: move this into the grafana_source library
        # reference: https://grafana.com/docs/grafana/latest/datasources/loki/#configure-derived-fields
        if datasource := self._telemetry_correlation.find_correlated_datasource(
            datasource_type="tempo",
            correlation_feature="logs-to-traces",
        ):
            return {
                "derivedFields": [{
                        "datasourceUid": datasource.uid,
                        "matcherRegex": r'\b(?:traceID|traceId|trace_id|tid)(?:=|"\s*:\s*")(\w+)',
                        "name": "traceID",
                        # url will be interpreted as query for the datasource
                        "url": "$${__value.raw}",
                        "urlDisplayLabel": "View trace",
                    }
                ]
            }
        return {}

if __name__ == "__main__":  # pragma: nocover
    ops.main(LokiCoordinatorK8SOperatorCharm)
