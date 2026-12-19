from __future__ import annotations
from dataclasses import dataclass
from enum import Enum
from typing import Any
import math

class Decision(str, Enum):
    ALLOW='ALLOW'; DENY='DENY'; NOT_APPLICABLE='NOT_APPLICABLE'; INDETERMINATE='INDETERMINATE'
class Enforcement(str, Enum):
    OFF='OFF'; AUDIT='AUDIT'; WARN='WARN'; ASK='ASK'; ENFORCE='ENFORCE'
class Kind(str, Enum):
    POLICY='POLICY'; PARAMETER='PARAMETER'; PERMISSION='PERMISSION'; BUDGET='BUDGET'; FEATURE='FEATURE'

@dataclass(frozen=True)
class Quantity:
    value: float
    unit: str
    def validate(self) -> None:
        if not math.isfinite(float(self.value)): raise ValueError('NON_FINITE_QUANTITY')

@dataclass(frozen=True)
class PolicyContext:
    actor: str='system'; project: str=''; stage: str=''; operation: str=''; backend: str=''; language: str=''; content_type: str=''

@dataclass(frozen=True)
class PolicyResult:
    decision: Decision
    value: Any = None
    reason: str = ''
    generation: int = 0
    rule_ids: tuple[str,...] = ()
    obligations: tuple[str,...] = ()

SAFE_UNITS={'bool','count','percent','MiB','GiB','seconds','milliseconds','USD','USD/hour','celsius','string','ratio'}

def validate_typed_value(value: Any, typ: str, unit: str|None=None) -> None:
    if unit and unit not in SAFE_UNITS: raise ValueError(f'UNKNOWN_UNIT:{unit}')
    if typ=='boolean' and type(value) is not bool: raise TypeError('EXPECTED_BOOLEAN')
    if typ=='integer' and (type(value) is not int): raise TypeError('EXPECTED_INTEGER')
    if typ=='number' and (type(value) not in (int,float) or isinstance(value,bool)): raise TypeError('EXPECTED_NUMBER')
    if typ=='string' and not isinstance(value,str): raise TypeError('EXPECTED_STRING')
    if typ=='array' and not isinstance(value,list): raise TypeError('EXPECTED_ARRAY')
    if typ=='object' and not isinstance(value,dict): raise TypeError('EXPECTED_OBJECT')
    if isinstance(value,float) and not math.isfinite(value): raise ValueError('NON_FINITE_VALUE')
    if unit=='percent' and not (0 <= float(value) <= 100): raise ValueError('PERCENT_OUT_OF_RANGE')
    if unit in {'MiB','GiB','seconds','milliseconds','USD','USD/hour','count'} and float(value) < 0: raise ValueError('NEGATIVE_DIMENSIONAL_VALUE')

def effective_integer(desired:int, physical_cap:int, semantic_cap:int|None=None)->int:
    if desired < 0 or physical_cap < 0: raise ValueError('NEGATIVE_CAPACITY')
    cap=physical_cap if semantic_cap is None else min(physical_cap, semantic_cap)
    return min(desired, cap)

def policy_energy(conflicts:int, oscillations:int, failures:int, waste:float, indeterminate:int, weights=(1.,1.,1.,1.,1.))->float:
    vals=(conflicts,oscillations,failures,waste,indeterminate)
    if any(float(v)<0 or not math.isfinite(float(v)) for v in vals): raise ValueError('INVALID_POLICY_ENERGY_INPUT')
    return sum(float(w)*float(v)**2 for w,v in zip(weights,vals))
