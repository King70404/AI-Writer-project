"""Stable failures without prompt, prose, endpoint, or transport details."""

from aiwebnovel.domain.errors import DomainError


class InvalidAIInput(DomainError):
    message = "AI writing input is invalid."


class AIProviderNotConfigured(DomainError):
    message = "AI provider not configured"


class AIProviderConfigurationInvalid(DomainError):
    message = "AI provider configuration is invalid."


class AIProviderUnavailable(DomainError):
    message = "AI provider connection or upstream request failed."


class AIProviderAuthFailed(DomainError):
    message = "AI provider rejected the API credential."


class AIProviderAccessDenied(DomainError):
    message = "AI provider denied access to the requested model."


class AIProviderPaymentRequired(DomainError):
    message = "AI provider account balance is insufficient."


class AIProviderRateLimited(DomainError):
    message = "AI provider request rate limit was reached."


class AIProviderEndpointInvalid(DomainError):
    message = "AI provider endpoint or model was not found."


class AIProviderRequestRejected(DomainError):
    message = "AI provider rejected the model or request parameters."


class AIProviderInvalidResponse(DomainError):
    message = "AI provider returned an invalid response."


class AIProviderTimeout(DomainError):
    message = "AI provider request timed out."


class AIContextChanged(DomainError):
    message = "Chapter context changed during reading; request a new candidate."


class AIRequiredMethodsOverflow(DomainError):
    message = "Required writing methods do not fit. Reduce the selection and prepare again."


class AIWorkflowSchemaRequired(DomainError):
    message = "AI collaboration requires an explicit database upgrade after backup."


class AISceneGoalChanged(DomainError):
    message = "The selected scene goal changed or is unavailable. Reload it and prepare again."


class _SelectionError(DomainError):
    """P1-04 selection failures carry safe, author-facing details (titles, counts, keys)."""

    def __init__(self, details: dict[str, object] | None = None) -> None:
        super().__init__()
        self.details: dict[str, object] = dict(details or {})


class AISelectionBudgetConflict(_SelectionError):
    message = (
        "Required or pinned material does not fit the context budget. Split the scene, "
        "unpin some material or exclude broad background, then prepare again."
    )


class AISelectionSecretLeak(_SelectionError):
    message = (
        "A withheld secret would reach the writer through another source. Exclude that "
        "source or choose a safe excerpt, then prepare again."
    )


class AISelectionBlocked(_SelectionError):
    message = "A pinned material cannot be sent for this request. Unpin it or change the request."


class AISelectionChanged(_SelectionError):
    message = "Selected material changed after preparation. Prepare the request again."


class ReferenceMaterialBlocked(DomainError):
    """P3-01: an original-writing request carried reference sentences or protected names."""

    message = (
        "This request contains reference-work sentences or protected names; nothing was sent. "
        "Remove the copied material and prepare again."
    )
