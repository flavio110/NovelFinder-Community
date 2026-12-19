"""NovelFinder A1.12.0.4 shared mathematical operators.

Generated only from proven alpha-equivalent, builtin-pure duplicate functions.
Rollback metadata is stored by the A1.12.0.4 transaction.
"""
VERSION = 'A1.12.0.4-active-mathematical-self-refactoring-controller'

def ewma(previous: float | None, value: float, alpha: float=0.2) -> float:
    if previous is None:
        return float(value)
    alpha = max(0.001, min(1.0, float(alpha)))
    return alpha * float(value) + (1.0 - alpha) * float(previous)

def gradient2_ratio(long_rtt: float, short_rtt: float) -> float:
    return max(0.5, min(1.0, max(1e-09, float(long_rtt)) / max(1e-09, float(short_rtt))))

def quality_score(text: str) -> float:
    normalized = ' '.join(str(text).strip().lower().split())
    score = 0.0
    if '372' in normalized:
        score += 0.55
    if 'olá' in normalized or 'ola' in normalized:
        score += 0.35
    if len(normalized) <= 160:
        score += 0.1
    return round(min(score, 1.0), 6)

__all__ = ['ewma', 'gradient2_ratio', 'quality_score']
