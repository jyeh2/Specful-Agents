"""Exception hierarchy for Specful."""


class SpecfulError(Exception):
    """Base exception for all intentional Specful errors."""


class ProjectError(SpecfulError):
    """Raised when loading or running a target project fails."""


class GraderError(SpecfulError):
    """Raised when loading, checking, or installing a grader fails."""


class SandboxError(SpecfulError):
    """Raised when creating, inspecting, or destroying a sandbox fails."""


class ValidationError(SpecfulError):
    """Raised when running grader validation fails."""


class AgentError(SpecfulError):
    """Raised when loading or configuring coding agents fails."""


class JudgeError(SpecfulError):
    """Raised when judging an attempt fails."""


class StoreError(SpecfulError):
    """Raised when loading configuration paths or accessing the results store fails."""


class SecurityError(SpecfulError):
    """Raised when security scanning fails."""


class SpecfulMemoryError(SpecfulError):
    """Raised when Cognee memory operations or leak checks fail."""
