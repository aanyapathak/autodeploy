"""Abstract deployment adapter interface and shared errors."""
from abc import ABC, abstractmethod


class AdapterError(RuntimeError):
    """Base error raised by target adapters."""


class FencingError(AdapterError):
    """Raised when a stale worker/generation attempts to mutate a target route."""


class TargetAllowlistError(AdapterError):
    """Raised when a target account, region, template, or fault is not allowlisted."""


class DeploymentAdapter(ABC):
    """Target-neutral interface separating release orchestration from runtime targets."""

    @abstractmethod
    def deploy_candidate(self, environment, artifact, lease_token, lease_generation):
        """Start or update candidate revision without exposing it as the primary route yet."""

    @abstractmethod
    def switch_route(self, environment, candidate_handle, lease_token, lease_generation):
        """Atomically switch traffic to the validated candidate with generation fencing."""

    @abstractmethod
    def rollback_to_previous(self, environment, previous_artifact, lease_token, lease_generation):
        """Restore the previous compatible artifact on the external route with fencing."""

    @abstractmethod
    def read_routed_state(self, environment):
        """Read back the actual externally served revision and slot/revision metadata."""
