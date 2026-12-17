"""AWS ECS Fargate deployment adapter with allowlist, digest pinning, and circuit-breaker reconciliation."""
from dataclasses import dataclass
from typing import Any, Protocol

from platform.adapters.base import AdapterError, DeploymentAdapter, FencingError, TargetAllowlistError
from platform.artifacts import is_valid_sha256_digest


class EcsClientProtocol(Protocol):
    """Minimal ECS/STS interface satisfied by boto3 wrappers or contract test doubles."""

    def get_caller_identity(self) -> dict[str, str]: ...
    def describe_services(self, cluster: str, services: list[str]) -> dict[str, Any]: ...
    def describe_task_definition(self, task_definition: str) -> dict[str, Any]: ...
    def register_task_definition(self, **kwargs: Any) -> dict[str, Any]: ...
    def update_service(self, **kwargs: Any) -> dict[str, Any]: ...


@dataclass(frozen=True)
class EcsTargetConfig:
    account_id: str
    region: str
    cluster: str
    service: str
    ecr_repository: str
    task_family: str
    execution_role_arn: str
    task_role_arn: str
    alb_url: str
    container_name: str = "app"
    container_port: int = 8080

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "EcsTargetConfig":
        required = (
            "account_id",
            "region",
            "cluster",
            "service",
            "ecr_repository",
            "task_family",
            "execution_role_arn",
            "task_role_arn",
            "alb_url",
        )
        missing = [k for k in required if not data.get(k)]
        if missing:
            raise TargetAllowlistError(f"Missing ECS target config fields: {', '.join(missing)}")
        return cls(
            account_id=str(data["account_id"]),
            region=str(data["region"]),
            cluster=str(data["cluster"]),
            service=str(data["service"]),
            ecr_repository=str(data["ecr_repository"]),
            task_family=str(data["task_family"]),
            execution_role_arn=str(data["execution_role_arn"]),
            task_role_arn=str(data["task_role_arn"]),
            alb_url=str(data["alb_url"]).rstrip("/"),
            container_name=str(data.get("container_name", "app")),
            container_port=int(data.get("container_port", 8080)),
        )


def _extract_revision(task_def_arn: str) -> int | None:
    if ":" not in task_def_arn:
        return None
    tail = task_def_arn.rsplit(":", 1)[-1]
    return int(tail) if tail.isdigit() else None


class EcsFargateAdapter(DeploymentAdapter):
    """Controlled AWS ECS Fargate adapter separating Terraform infra from revision updates."""

    def __init__(self, store, client: EcsClientProtocol | None = None):
        self.store = store
        self.client = client

    def _require_client(self) -> EcsClientProtocol:
        if self.client is None:
            raise AdapterError(
                "AWS ECS client is not configured or AWS credentials are unavailable in this environment"
            )
        return self.client

    def _verify_allowlist_and_identity(self, env_rec, target_cfg: EcsTargetConfig):
        client = self._require_client()
        ident = client.get_caller_identity()
        actual_account = str(ident.get("Account", ""))
        actual_region = str(ident.get("Region") or target_cfg.region)
        if actual_account != target_cfg.account_id:
            raise TargetAllowlistError(
                f"Caller AWS account {actual_account!r} does not match allowlisted account {target_cfg.account_id!r}"
            )
        if actual_region != target_cfg.region:
            raise TargetAllowlistError(
                f"Target AWS region {actual_region!r} does not match allowlisted region {target_cfg.region!r}"
            )
        expected_prefix = f"{target_cfg.account_id}.dkr.ecr.{target_cfg.region}.amazonaws.com/"
        if not target_cfg.ecr_repository.startswith(expected_prefix):
            raise TargetAllowlistError(
                f"ECR repository {target_cfg.ecr_repository!r} must belong to {expected_prefix}"
            )

    def _describe_active_service(self, target_cfg: EcsTargetConfig):
        client = self._require_client()
        resp = client.describe_services(cluster=target_cfg.cluster, services=[target_cfg.service])
        services = resp.get("services") or []
        if not services:
            raise AdapterError(f"ECS service {target_cfg.service!r} not found in cluster {target_cfg.cluster!r}")
        svc = services[0]
        if svc.get("status") != "ACTIVE":
            raise AdapterError(f"ECS service {target_cfg.service!r} is {svc.get('status')}, expected ACTIVE")
        return svc

    def deploy_candidate(
        self,
        environment,
        artifact,
        lease_token,
        lease_generation,
        expected_task_revision: int | None = None,
        fault_override=None,
    ):
        env_rec = self.store.get_environment(environment)
        if not env_rec:
            raise TargetAllowlistError(f"Unknown environment {environment!r}")
        if not self.store.verify_lease(environment, lease_token, lease_generation):
            raise FencingError("Stale or invalid lease before ECS task definition registration")
        if not is_valid_sha256_digest(artifact["image_digest"]):
            raise TargetAllowlistError("ECS deployment requires an immutable sha256 image digest")

        target_cfg = EcsTargetConfig.from_dict(env_rec.get("target_config") or {})
        self._verify_allowlist_and_identity(env_rec, target_cfg)
        svc = self._describe_active_service(target_cfg)

        current_task_arn = svc.get("taskDefinition", "")
        current_rev = _extract_revision(current_task_arn)
        if expected_task_revision is not None and current_rev != expected_task_revision:
            raise FencingError(
                f"Superseded task revision: expected {expected_task_revision}, active service is at {current_rev}"
            )

        pinned_image = f"{target_cfg.ecr_repository}@{artifact['image_digest']}"
        client = self._require_client()
        reg = client.register_task_definition(
            family=target_cfg.task_family,
            networkMode="awsvpc",
            requiresCompatibilities=["FARGATE"],
            cpu="256",
            memory="512",
            executionRoleArn=target_cfg.execution_role_arn,
            taskRoleArn=target_cfg.task_role_arn,
            containerDefinitions=[
                {
                    "name": target_cfg.container_name,
                    "image": pinned_image,
                    "essential": True,
                    "portMappings": [{"containerPort": target_cfg.container_port, "protocol": "tcp"}],
                    "environment": [
                        {"name": "IMAGE_DIGEST", "value": artifact["image_digest"]},
                        {"name": "CONFIGURATION_VERSION", "value": artifact["configuration_version"]},
                        {"name": "APP_ENV", "value": environment},
                    ],
                }
            ],
        )
        new_td_arn = reg["taskDefinition"]["taskDefinitionArn"]
        return {
            "slot": f"ecs-rev-{_extract_revision(new_td_arn) or 'new'}",
            "task_definition_arn": new_td_arn,
            "planned_digest": artifact["image_digest"],
            "pinned_image": pinned_image,
            "previous_task_definition_arn": current_task_arn,
            "candidate_url": target_cfg.alb_url,
            "external_url": target_cfg.alb_url,
        }

    def switch_route(self, environment, candidate_handle, lease_token, lease_generation):
        env_rec = self.store.get_environment(environment)
        if not self.store.verify_lease(environment, lease_token, lease_generation):
            raise FencingError("Stale or invalid lease at ECS update_service boundary")
        target_cfg = EcsTargetConfig.from_dict(env_rec.get("target_config") or {})
        client = self._require_client()
        res = client.update_service(
            cluster=target_cfg.cluster,
            service=target_cfg.service,
            taskDefinition=candidate_handle["task_definition_arn"],
            deploymentConfiguration={
                "maximumPercent": 200,
                "minimumHealthyPercent": 100,
                "deploymentCircuitBreaker": {"enable": True, "rollback": True},
            },
        )
        svc = res.get("service", {})
        deployments = svc.get("deployments") or []
        primary = next((d for d in deployments if d.get("status") == "PRIMARY"), {})
        rollout_state = primary.get("rolloutState", "IN_PROGRESS")
        if rollout_state == "FAILED":
            raise AdapterError(f"ECS circuit breaker reported deployment failure: {primary.get('rolloutStateReason')}")
        routed = self.read_routed_state(environment)
        planned = candidate_handle.get("planned_digest")
        observed = routed.get("routed_digest")
        if planned and observed and observed != planned:
            raise AdapterError(
                f"ECS convergence identity mismatch: planned {planned}, observed {observed}"
            )
        return {
            "routed_slot": candidate_handle["slot"],
            "task_definition_arn": candidate_handle["task_definition_arn"],
            "planned_digest": planned,
            "observed_digest": observed,
            "rollout_state": rollout_state,
            "external_url": target_cfg.alb_url,
        }

    def rollback_to_previous(self, environment, previous_artifact, lease_token, lease_generation, fault_override=None):
        env_rec = self.store.get_environment(environment)
        if not self.store.verify_lease(environment, lease_token, lease_generation):
            raise FencingError("Stale lease during ECS rollback")
        target_cfg = EcsTargetConfig.from_dict(env_rec.get("target_config") or {})
        svc = self._describe_active_service(target_cfg)
        deployments = svc.get("deployments") or []
        primary = next((d for d in deployments if d.get("status") == "PRIMARY"), {})
        routed = self.read_routed_state(environment)
        # Reconcile with ECS circuit breaker if ECS already reverted the active task definition to previous_artifact.
        if (
            routed.get("routed_digest") == previous_artifact["image_digest"]
            and primary.get("rolloutState") in {"COMPLETED", "FAILED"}
        ):
            return {
                "routed_slot": routed.get("routed_slot"),
                "task_definition_arn": routed.get("task_definition_arn"),
                "planned_digest": previous_artifact["image_digest"],
                "observed_digest": routed.get("routed_digest"),
                "reconciled_circuit_breaker": True,
                "external_url": target_cfg.alb_url,
            }
        handle = self.deploy_candidate(environment, previous_artifact, lease_token, lease_generation)
        return self.switch_route(environment, handle, lease_token, lease_generation)

    def read_routed_state(self, environment):
        env_rec = self.store.get_environment(environment)
        if not env_rec:
            return {"routed": False, "routed_slot": None, "routed_digest": None}
        target_cfg = env_rec.get("target_config") or {}
        if self.client is None or not target_cfg.get("cluster"):
            return {
                "routed": False,
                "routed_slot": env_rec.get("routed_slot"),
                "routed_digest": env_rec.get("current_digest"),
                "external_url": env_rec.get("external_url"),
                "aws_status": "credentials_unavailable",
            }
        cfg = EcsTargetConfig.from_dict(target_cfg)
        svc = self._describe_active_service(cfg)
        td_arn = svc.get("taskDefinition", "")
        td = self.client.describe_task_definition(td_arn).get("taskDefinition", {})
        containers = td.get("containerDefinitions") or []
        image = containers[0].get("image", "") if containers else ""
        digest = image.split("@", 1)[1] if "@" in image else None
        return {
            "routed": bool(digest),
            "routed_slot": f"ecs-rev-{_extract_revision(td_arn) or 'unknown'}",
            "routed_digest": digest,
            "task_definition_arn": td_arn,
            "external_url": cfg.alb_url,
            "aws_status": "verified_live",
        }
