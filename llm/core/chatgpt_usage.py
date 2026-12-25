"""Included quota and purchased-credit metadata are separate admission paths."""

from dataclasses import dataclass, replace
from decimal import Decimal, InvalidOperation

from .errors import LLMError


@dataclass(frozen=True)
class ChatGPTCreditUsage:
    has_credits: bool | None = None
    unlimited: bool | None = None
    balance: str | None = None
    spend_control_reached: bool | None = None
    limit_reached_type: str | None = None

    @property
    def available(self) -> bool:
        # A workspace spending denial is not an exhausted included quota.
        return (self.spend_control_reached is False
                and self.limit_reached_type in (None, "rate_limit_reached")
                and (self.has_credits is True or self.unlimited is True))


def parse_credit_usage(payload: dict, *, previous: ChatGPTCreditUsage | None = None) -> ChatGPTCreditUsage:
    """Read only the Codex bucket; never borrow another product's balance.

    Rolling notifications are sparse. Null metadata does not recover a previous
    denial; a fresh account/rateLimits/read replaces the whole snapshot instead.
    """
    buckets = payload.get("rateLimitsByLimitId")
    bucket = buckets.get("codex") if isinstance(buckets, dict) else payload.get("rateLimits")
    current = previous or ChatGPTCreditUsage()
    if bucket is None:
        return current
    if not isinstance(bucket, dict):
        raise LLMError("Invalid Codex credit bucket.", code="protocol_error")
    if bucket.get("limitId") not in (None, "codex"):
        return current
    changes = {}
    credits = bucket.get("credits")
    if credits is not None:
        if not isinstance(credits, dict) or any(type(credits.get(key)) is not bool for key in ("hasCredits", "unlimited")):
            raise LLMError("Invalid Codex credit availability.", code="protocol_error")
        balance = credits.get("balance")
        if balance is not None:
            try:
                if not isinstance(balance, str) or len(balance) > 64:
                    raise ValueError()
                number = Decimal(balance)
                if not number.is_finite() or number < 0:
                    raise ValueError()
            except (InvalidOperation, ValueError) as error:
                raise LLMError("Invalid Codex credit balance.", code="protocol_error") from error
        changes.update(has_credits=credits["hasCredits"], unlimited=credits["unlimited"], balance=balance)
    spend = bucket.get("spendControlReached")
    if spend is not None:
        if type(spend) is not bool:
            raise LLMError("Invalid Codex spending permission.", code="protocol_error")
        changes["spend_control_reached"] = spend
    reached = bucket.get("rateLimitReachedType")
    if reached is not None:
        if not isinstance(reached, str) or not reached or len(reached) > 100:
            raise LLMError("Invalid Codex limit state.", code="protocol_error")
        changes["limit_reached_type"] = reached
    return replace(current, **changes)
