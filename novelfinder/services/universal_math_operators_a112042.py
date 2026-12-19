"""A1.12.0.4.2 exact MathIR-equivalent shared operators."""
VERSION='A1.12.0.4.2-active-cross-system-control-and-compression'

def op_a811f31f7e79(deadline_monotonic: float, now_monotonic: float, estimated_processing_seconds: float) -> float:
    return float(deadline_monotonic) - float(now_monotonic) - max(0.0, float(estimated_processing_seconds))

__all__=['op_a811f31f7e79']
