from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from typing import Any

VERSION = "R2.4.2-unit-dimension-verifier-1"

# SI base-dimension vector order: M, L, T, I, Theta, N, J(luminous intensity)
# The table intentionally covers the units NovelFinder is currently verifying and
# common SI derived units. Pint is optional fallback, never the sole authority.
_DIM: dict[str, tuple[int, int, int, int, int, int, int]] = {
    "dimensionless": (0,0,0,0,0,0,0),
    "mass":          (1,0,0,0,0,0,0),
    "length":        (0,1,0,0,0,0,0),
    "time":          (0,0,1,0,0,0,0),
    "current":       (0,0,0,1,0,0,0),
    "temperature":   (0,0,0,0,1,0,0),
    "amount":        (0,0,0,0,0,1,0),
    "luminous":      (0,0,0,0,0,0,1),
    "frequency":     (0,0,-1,0,0,0,0),
    "force":         (1,1,-2,0,0,0,0),
    "pressure":      (1,-1,-2,0,0,0,0),
    "energy":        (1,2,-2,0,0,0,0),
    "power":         (1,2,-3,0,0,0,0),
    "charge":        (0,0,1,1,0,0,0),
    "voltage":       (1,2,-3,-1,0,0,0),
    "capacitance":   (-1,-2,4,2,0,0,0),
    "resistance":    (1,2,-3,-2,0,0,0),
    "conductance":   (-1,-2,3,2,0,0,0),
    "mag_flux":      (1,2,-2,-1,0,0,0),
    "mag_flux_density": (1,0,-2,-1,0,0,0),
    "inductance":    (1,2,-2,-2,0,0,0),
}

_ALIASES: dict[str, str] = {
    "1":"dimensionless", "dimensionless":"dimensionless",
    "kg":"mass", "kilogram":"mass", "kilograms":"mass", "g":"mass", "gram":"mass", "grams":"mass",
    "m":"length", "meter":"length", "meters":"length", "metre":"length", "metres":"length",
    "s":"time", "sec":"time", "second":"time", "seconds":"time",
    "a":"current", "amp":"current", "amps":"current", "ampere":"current", "amperes":"current",
    "k":"temperature", "kelvin":"temperature", "kelvins":"temperature",
    "mol":"amount", "mole":"amount", "moles":"amount",
    "cd":"luminous", "candela":"luminous", "candelas":"luminous",
    "hz":"frequency", "hertz":"frequency",
    "n":"force", "newton":"force", "newtons":"force",
    "pa":"pressure", "pascal":"pressure", "pascals":"pressure",
    "j":"energy", "joule":"energy", "joules":"energy",
    "w":"power", "watt":"power", "watts":"power",
    "c":"charge", "coulomb":"charge", "coulombs":"charge",
    "v":"voltage", "volt":"voltage", "volts":"voltage",
    "f":"capacitance", "farad":"capacitance", "farads":"capacitance",
    "ohm":"resistance", "ohms":"resistance", "omega":"resistance", "Ω":"resistance", "ω":"resistance",
    "siemens":"conductance", "mho":"conductance",
    "wb":"mag_flux", "weber":"mag_flux", "webers":"mag_flux",
    "t":"mag_flux_density", "tesla":"mag_flux_density", "teslas":"mag_flux_density",
    "h":"inductance", "henry":"inductance", "henries":"inductance",
}

@dataclass(frozen=True)
class DimensionCheck:
    known: bool
    compatible: bool
    left_dimension: str | None
    right_dimension: str | None
    method: str
    note: str | None = None


def _norm(text: str) -> str:
    s = unicodedata.normalize("NFKC", str(text or "")).strip()
    s = s.replace("Ω", "Ω")
    if s in {"Ω", "ω"}:
        return s
    s = s.casefold().strip(" .,:;[](){}")
    s = re.sub(r"\s+", " ", s)
    return s


def dimension_name(unit: str) -> str | None:
    return _ALIASES.get(_norm(unit))


def dimension_vector(unit: str) -> tuple[int,int,int,int,int,int,int] | None:
    name = dimension_name(unit)
    return _DIM.get(name) if name else None


def dimensional_compatibility_local(unit_a: str, unit_b: str) -> DimensionCheck:
    da = dimension_name(unit_a)
    db = dimension_name(unit_b)
    if da is not None and db is not None:
        return DimensionCheck(True, _DIM[da] == _DIM[db], da, db, "builtin_si_vector")

    # Optional general fallback for compound/unlisted units. Missing Pint is not
    # interpreted as a physics failure.
    try:
        import pint  # type: ignore
        ureg = pint.UnitRegistry()
        qa = 1 * ureg.parse_units(str(unit_a))
        qb = 1 * ureg.parse_units(str(unit_b))
        ok = qa.dimensionality == qb.dimensionality
        return DimensionCheck(True, bool(ok), str(qa.dimensionality), str(qb.dimensionality), "pint")
    except Exception as exc:
        return DimensionCheck(False, False, da, db, "unavailable", f"{type(exc).__name__}")


def selftest() -> dict[str, Any]:
    positives = [("N","newton"),("newtons","N"),("J","joule"),("joules","J"),("A","ampere"),("amps","A"),("V","volt"),("ohms","ohm")]
    negatives = [("N","joule"),("A","newton"),("J","ampere")]
    assert all(dimensional_compatibility_local(a,b).compatible for a,b in positives)
    assert all(not dimensional_compatibility_local(a,b).compatible for a,b in negatives)
    assert dimension_vector("N") == (1,1,-2,0,0,0,0)
    assert dimension_vector("J") == (1,2,-2,0,0,0,0)
    assert dimension_vector("A") == (0,0,0,1,0,0,0)
    return {"version": VERSION, "pass": True, "positive_cases": len(positives), "negative_cases": len(negatives)}


if __name__ == "__main__":
    print("R242_UNIT_VERIFIER_SELFTEST=PASS" if selftest()["pass"] else "R242_UNIT_VERIFIER_SELFTEST=FAIL")
