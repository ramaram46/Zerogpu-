from sqlalchemy.orm import Session
from ..config import settings
from ..models import User, UsageLog

def count_tokens(text: str) -> int:
    try:
        import tiktoken
        enc = tiktoken.get_encoding("cl100k_base")
        return len(enc.encode(text))
    except Exception:
        return max(1, len(text.split()))

def cost_for_tokens(total_tokens: int) -> float:
    return (total_tokens / 1_000_000) * settings.PRICE_PER_1M_TOKENS

def deduct_usage(db: Session, user: User, prompt_tokens: int, completion_tokens: int, model_id: int | None, latency_ms: float) -> dict:
    total = prompt_tokens + completion_tokens
    cost = cost_for_tokens(total)
    # Prefer free daily quota first
    free_used = min(user.free_daily_tokens_remaining, total)
    remaining = total - free_used
    paid_cost = cost_for_tokens(remaining) if remaining > 0 else 0.0
    # Atomic-ish deduction within transaction
    user.free_daily_tokens_remaining = max(0, user.free_daily_tokens_remaining - free_used)
    if remaining > 0:
        if user.credit_balance_usd < paid_cost:
            # Roll back free deduction if insufficient credit
            user.free_daily_tokens_remaining += free_used
            db.rollback()
            raise ValueError("Insufficient credits. Top up your wallet or wait for daily free quota reset.")
        user.credit_balance_usd = round(user.credit_balance_usd - paid_cost, 6)
    log = UsageLog(
        user_id=user.id,
        model_id=model_id,
        prompt_tokens=prompt_tokens,
        completion_tokens=completion_tokens,
        cost_usd=round(paid_cost, 6),
        latency_ms=round(latency_ms, 2),
    )
    db.add(log)
    db.commit()
    db.refresh(log)
    return {"cost_usd": paid_cost, "free_used": free_used, "log_id": log.id}
