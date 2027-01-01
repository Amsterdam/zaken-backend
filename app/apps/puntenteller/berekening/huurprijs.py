from datetime import date
from decimal import ROUND_HALF_UP, Decimal

from apps.puntenteller.berekening.helpers import afronden_op_hele_punten, geldend_op
from apps.puntenteller.models import Kengetal
from apps.puntenteller.resultaat import Huurprijsopslag, MaximaleHuurprijs

CENT = Decimal("0.01")
# Artikel 8b: de WOZ-opslag rekent vanaf de huurprijs bij 186 punten.
WOZ_OPSLAG_BASIS_PUNTEN = Decimal("186")


def maximale_huurprijs(
    totaal_punten: Decimal,
    huurprijsopslagen: list[Huurprijsopslag],
    kengetal: Kengetal,
    punten_zonder_woz_cap: Decimal | None = None,
) -> MaximaleHuurprijs | None:
    # Beleidsboek bijlage 3: de maximale huurprijs hoort bij het puntenaantal,
    # volgens de huurprijstabel die nu geldt.
    tabel = geldend_op(kengetal.huurprijstabel_per_ingangsdatum, date.today())
    if tabel is None:
        return None
    ingangsdatum, bedragen = tabel
    bedragen = [Decimal(str(bedrag)) for bedrag in bedragen]
    bedrag = _bedrag_bij(totaal_punten, bedragen)

    # Artikel 8b (per 2027): als de WOZ-cap is toegepast, geldt een prijsopslag
    # van de huurprijs bij het puntenaantal zonder cap min de huurprijs bij 186
    # punten. De punten (en dus de sector) blijven die na de cap.
    woz_opslag = Decimal("0")
    if punten_zonder_woz_cap is not None:
        woz_opslag = max(
            _bedrag_bij(punten_zonder_woz_cap, bedragen)
            - _bedrag_bij(WOZ_OPSLAG_BASIS_PUNTEN, bedragen),
            0,
        )

    # Beleidsboek 2.13.1: de percentages van de opslagen worden opgeteld en
    # daarna in één keer over de maximale huurprijs berekend. Artikel 8b: de
    # WOZ-opslag wordt daarna als bedrag opgeteld, dus niet met de percentages
    # vermeerderd.
    procent = sum((o.procent for o in huurprijsopslagen), Decimal("0"))
    met_opslagen = bedrag * (1 + procent / 100) + woz_opslag
    return MaximaleHuurprijs(
        bedrag=_op_centen(bedrag),
        met_opslagen=_op_centen(met_opslagen),
        prijspeil=ingangsdatum,
        woz_opslag=_op_centen(woz_opslag),
        punten_zonder_woz_cap=(
            int(afronden_op_hele_punten(punten_zonder_woz_cap)) if woz_opslag else None
        ),
    )


def _bedrag_bij(totaal_punten: Decimal, bedragen: list[Decimal]) -> Decimal:
    punten = max(int(afronden_op_hele_punten(totaal_punten)), 0)
    hoogste = len(bedragen) - 1
    if punten <= hoogste:
        return bedragen[punten]
    # Beleidsboek 2.1.6: elk punt boven de 250 telt mee met het verschil
    # tussen de bedragen bij 249 en 250 punten.
    return bedragen[hoogste] + (punten - hoogste) * (
        bedragen[hoogste] - bedragen[hoogste - 1]
    )


def _op_centen(bedrag: Decimal) -> Decimal:
    return bedrag.quantize(CENT, rounding=ROUND_HALF_UP)
