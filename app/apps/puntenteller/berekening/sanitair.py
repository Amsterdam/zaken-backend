from decimal import Decimal

from apps.puntenteller.berekening.helpers import (
    begrensd,
    eigen_ruimte,
    gedeeld_door_adressen,
    nl,
    regel,
    som,
    voorziening_regels,
)
from apps.puntenteller.models import Kengetal
from apps.puntenteller.resultaat import Regel, Rubriek
from apps.puntenteller.ruimte_types import (
    BadkamerRuimte,
    Buitenruimte,
    GemeenschappelijkeBuitenruimte,
    OverigeRuimte,
    Ruimten,
    ToiletRuimte,
    VerkeersRuimte,
    VertrekRuimte,
)

# "baddouche" is een aparte douche én bad: per 2027 samen 10 punten (was 7).
BAD_DOUCHE = ("douche", "bad", "baddouche")
BADKAMER_TOILETTEN = ("toilet_hangend", "toilet_normaal")
BADKAMER_WASTAFELS = ("wastafel", "meerpersoons_wastafel")
# Extra badkamervoorzieningen met een vaste factor per stuk (kengetal badkamer_<veld>_factor).
BADKAMER_EXTRA_VOORZIENINGEN = (
    "bubbelfunctie_bad",
    "volledige_afscheiding_douche",
    "handdoekenradiator",
    "kast_bij_wastafel",
    "eenhandsmengkraan",
    "thermostatische_mengkraan",
)


def sanitair_rubriek(ruimten: Ruimten, kengetal: Kengetal) -> Rubriek:
    # Beleidsboek 2.6: rubriek 6 sanitair, gewaardeerd per ruimte. Sanitair in
    # gedeelde binnenruimten valt onder rubriek 9.
    regels = [
        r
        for ruimte in [
            *ruimten.vertrekken,
            *ruimten.overige_ruimten,
            *ruimten.verkeersruimten,
        ]
        if eigen_ruimte(ruimte)
        for r in sanitair_regels(ruimte, kengetal)
    ]
    # Per 2027: een wastafel in een buitenruimte telt mee. Een gemeenschappelijke
    # buitenruimte wordt gedeeld door het aantal adressen, net als de m².
    for buitenruimte in ruimten.buitenruimten:
        buitenruimte_regels = _wastafel_regels(buitenruimte, kengetal)
        if isinstance(buitenruimte, GemeenschappelijkeBuitenruimte):
            buitenruimte_regels = gedeeld_door_adressen(
                buitenruimte_regels, buitenruimte
            )
        regels += buitenruimte_regels
    return Rubriek("Sanitair", regels)


def sanitair_regels(
    ruimte: VertrekRuimte | OverigeRuimte | VerkeersRuimte, kengetal: Kengetal
) -> list[Regel]:
    if isinstance(ruimte, BadkamerRuimte):
        return _badkamer_regels(ruimte, kengetal)
    if isinstance(ruimte, ToiletRuimte):
        return _toiletruimte_regels(ruimte, kengetal)
    if isinstance(ruimte, VerkeersRuimte):
        # Per 2027: een wastafel in een verkeersruimte (hal, overloop) telt mee.
        return _wastafel_regels(ruimte, kengetal)
    # Beleidsboek 2.6.1: wastafel, meerpersoonswastafel, douche, bad en
    # bad/douche kunnen ook in andere vertrekken en overige ruimten voorkomen.
    return _sanitair_regels(ruimte, kengetal)


def _badkamer_regels(badkamer: BadkamerRuimte, kengetal: Kengetal) -> list[Regel]:
    basis = voorziening_regels(
        badkamer,
        [*BADKAMER_TOILETTEN, *BADKAMER_WASTAFELS, *BAD_DOUCHE],
        kengetal,
        "badkamer",
    )
    extra = _badkamer_extra_regels(badkamer, kengetal)
    if not (badkamer.wastafel or badkamer.meerpersoons_wastafel):
        # Beleidsboek 2.6.2: extra voorzieningen tellen alleen in een ruimte met
        # een wastafel.
        return [
            *basis,
            *begrensd(
                extra,
                Decimal("0"),
                "Geen extra voorzieningen zonder wastafel",
                badkamer.naam,
            ),
        ]
    # Afwijking op beleidsboek 2.6.2: in deze toepassing wordt per badkamer
    # afgetopt op de bad/douchepunten, zodat sanitair in een andere ruimte de
    # cap niet vergroot.
    maximum = som(
        r.punten for r in voorziening_regels(badkamer, BAD_DOUCHE, kengetal, "badkamer")
    )
    extra = begrensd(
        extra,
        maximum,
        "Extra voorzieningen afgetopt op de punten voor douche en bad",
        badkamer.naam,
    )
    return [*basis, *extra]


def _toiletruimte_regels(toilet: ToiletRuimte, kengetal: Kengetal) -> list[Regel]:
    # Beleidsboek 2.6.1: toilet in een toiletruimte wordt als aparte sanitaire
    # voorziening per toiletruimte gewaardeerd.
    return [
        *voorziening_regels(
            toilet, ("toilet_staand", "toilet_hangend"), kengetal, "apart"
        ),
        *_sanitair_regels(toilet, kengetal),
    ]


def _badkamer_extra_regels(badkamer: BadkamerRuimte, kengetal: Kengetal) -> list[Regel]:
    regels = voorziening_regels(
        badkamer, BADKAMER_EXTRA_VOORZIENINGEN, kengetal, "badkamer"
    )
    if badkamer.kastruimte:
        regels.append(
            regel(
                "Kastruimte (afgetopt op 1)",
                min(badkamer.kastruimte, 1),
                kengetal.badkamer_kastruimte_factor,
                badkamer.naam,
            )
        )
    if badkamer.stopcontacten:
        # Beleidsboek 2.6.2: maximaal twee stopcontacten per (meerpersoons)wastafel.
        per_wastafel = kengetal.badkamer_stopcontacten_max
        maximum = per_wastafel * (badkamer.wastafel + badkamer.meerpersoons_wastafel)
        regels.append(
            regel(
                f"Stopcontacten (afgetopt op {per_wastafel} per wastafel)",
                min(badkamer.stopcontacten, maximum),
                kengetal.badkamer_stopcontacten_factor,
                badkamer.naam,
            )
        )
    return regels


def _sanitair_regels(
    ruimte: VertrekRuimte | OverigeRuimte, kengetal: Kengetal
) -> list[Regel]:
    return [
        *voorziening_regels(ruimte, BAD_DOUCHE, kengetal, "badkamer"),
        *_wastafel_regels(ruimte, kengetal),
    ]


def _wastafel_regels(
    ruimte: OverigeRuimte | VertrekRuimte | VerkeersRuimte | Buitenruimte,
    kengetal: Kengetal,
) -> list[Regel]:
    # Beleidsboek 2.6.1: een wastafel buiten de badkamer krijgt maximaal 1 punt
    # per ruimte, een meerpersoonswastafel maximaal 1,5 punt per ruimte.
    regels = []
    if ruimte.wastafel > 0:
        maximum = Decimal(kengetal.sanitair_wastafel_niet_badkamer_max_punten)
        regels.append(
            Regel(
                f"Wastafel (afgetopt op {nl(maximum)} per ruimte)",
                maximum,
                ruimte=ruimte.naam,
            )
        )
    if ruimte.meerpersoons_wastafel > 0:
        maximum = Decimal(
            kengetal.sanitair_meerpersoons_wastafel_niet_badkamer_max_punten
        )
        regels.append(
            Regel(
                f"Meerpersoons wastafel (afgetopt op {nl(maximum)} per ruimte)",
                maximum,
                ruimte=ruimte.naam,
            )
        )
    return regels
