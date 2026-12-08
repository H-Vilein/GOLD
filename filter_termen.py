#!/usr/bin/env python3
"""
filter_termen.py - bepaalt welke sdo:name-waarden nieuw zijn voor de partner
en schrijft die naar een CSV. Gebruik:

  python3 filter_termen.py personen --bron bron.json --partner partner.csv \
      --uit docs/personen.csv --uitsluiten uitsluiten_personen.txt \
      --rapport rapport/personen_beslissingen.csv

  python3 filter_termen.py termen  --bron bron.json --partner partner.csv \
      --uit docs/termen.csv --uitsluiten uitsluiten_termen.txt \
      --rapport rapport/termen_beslissingen.csv

Regels (zie NORM en de functies hieronder):
  - exact:      genormaliseerde naam komt voor in de partnerlijst -> niet publiceren
  - omgekeerd:  'Voornaam Achternaam' komt overeen met 'Achternaam, Voornaam (jaar)'
                (jaartallen en lege haakjes weg, tokens gesorteerd; haakjesinhoud blijft)
                -> niet publiceren
  - review:     bijna-dubbel (één kant heeft haakjes, de andere niet, rest gelijk)
                of partner bevat alleen de achternaam -> niet publiceren, wel in rapport
  - uitgesloten: staat in de uitsluitingslijst
Het script stopt met fout als de bron leeg is, zodat er nooit een lege CSV
wordt gepubliceerd door een kapotte bron.
"""
import argparse
import csv
import io
import json
import re
import sys
import unicodedata
from pathlib import Path

NORM_VERSIE = 1
KOLOM = "naam"          # kopregel van de CSV; zet op None voor een CSV zonder kop
ENCODING_UIT = "utf-8-sig"  # met BOM; zet op "utf-8" als de partner dat vereist


def norm(s: str) -> str:
    """Vergelijkingssleutel. Verander dit niet zonder NORM_VERSIE te verhogen."""
    s = unicodedata.normalize("NFKC", s)
    s = unicodedata.normalize("NFKD", s)
    s = "".join(c for c in s if not unicodedata.combining(c))
    s = s.casefold()
    s = re.sub(r"[^\w\s]|_", " ", s)
    return " ".join(s.split())


def omgekeerd_sleutel(s: str) -> str:
    """Volgorde-onafhankelijk: jaartallen en lege haakjes weg, tokens gesorteerd."""
    s = re.sub(r"\b\d{4}\b", " ", s)
    s = re.sub(r"\(\s*\)", " ", s)
    return " ".join(sorted(norm(s).split()))


def basis(s: str) -> str:
    """Naam zonder haakjesdeel, voor het zoeken naar bijna-dubbelen."""
    return norm(re.sub(r"\([^)]*\)", " ", s))


def lees_partner(pad: Path) -> list[str]:
    """Leest de partnerlijst: één waarde per regel. Gequote regels worden ontleed."""
    tekst = pad.read_bytes().decode("utf-8-sig")
    waarden = []
    for regel in tekst.splitlines():
        if not regel.strip():
            continue
        if regel.startswith('"'):
            try:
                veld = next(csv.reader([regel], delimiter=","))
                regel = veld[0] if veld else regel
            except csv.Error:
                pass
        waarden.append(regel.strip())
    return waarden


def lees_bron(pad: Path) -> list[str]:
    """Leest een SPARQL JSON-resultaat met één variabele 'name'."""
    data = json.loads(pad.read_bytes().decode("utf-8-sig"))
    namen = []
    for rij in data["results"]["bindings"]:
        waarde = rij.get("name", {}).get("value", "")
        if waarde.strip():
            namen.append(waarde.strip())
    return namen


def lees_uitsluiten(pad: Path | None) -> set[str]:
    if pad is None or not pad.exists():
        return set()
    return {norm(r) for r in pad.read_text(encoding="utf-8").splitlines() if r.strip()}


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("variant", choices=["personen", "termen"])
    ap.add_argument("--bron", required=True, type=Path)
    ap.add_argument("--partner", required=True, type=Path)
    ap.add_argument("--uit", required=True, type=Path)
    ap.add_argument("--uitsluiten", type=Path)
    ap.add_argument("--rapport", required=True, type=Path)
    args = ap.parse_args()

    bron = lees_bron(args.bron)
    if not bron:
        print("FOUT: bron bevat geen namen; niets gepubliceerd.", file=sys.stderr)
        return 1
    partner = lees_partner(args.partner)
    if not partner:
        print("FOUT: partnerlijst is leeg; niets gepubliceerd.", file=sys.stderr)
        return 1
    uitsluiten = lees_uitsluiten(args.uitsluiten)

    p_exact = {norm(p) for p in partner}
    p_rev = {omgekeerd_sleutel(p) for p in partner}
    p_basis: dict[str, list[str]] = {}
    for p in partner:
        p_basis.setdefault(basis(p), []).append(p)
    p_enkel = {norm(p) for p in partner if len(norm(p).split()) == 1}

    nieuw: list[str] = []
    besluiten: list[tuple[str, str, str]] = []
    gezien: set[str] = set()
    for naam in bron:
        sleutel = norm(naam)
        if not sleutel:
            besluiten.append((naam, "leeg", "normaliseert naar niets"))
            continue
        if sleutel in gezien:
            besluiten.append((naam, "dubbel_in_bron", ""))
            continue
        gezien.add(sleutel)
        if sleutel in uitsluiten:
            besluiten.append((naam, "uitgesloten", "uitsluitingslijst"))
        elif sleutel in p_exact:
            besluiten.append((naam, "partner_exact", ""))
        elif omgekeerd_sleutel(naam) in p_rev:
            treffer = next(p for p in partner if omgekeerd_sleutel(p) == omgekeerd_sleutel(naam))
            besluiten.append((naam, "partner_omgekeerd", treffer))
        elif args.variant == "termen" and any(
            ('(' in p) != ('(' in naam) for p in p_basis.get(basis(naam), [])
        ):
            treffer = next(p for p in p_basis[basis(naam)] if ('(' in p) != ('(' in naam))
            besluiten.append((naam, "review_bijna_dubbel", treffer))
        elif args.variant == "personen" and sleutel.split() and sleutel.split()[-1] in p_enkel:
            besluiten.append((naam, "review_alleen_achternaam_bij_partner", sleutel.split()[-1]))
        else:
            nieuw.append(naam)
            besluiten.append((naam, "nieuw", ""))

    args.uit.parent.mkdir(parents=True, exist_ok=True)
    with args.uit.open("w", encoding=ENCODING_UIT, newline="") as f:
        schrijver = csv.writer(f, lineterminator="\r\n")
        if KOLOM:
            schrijver.writerow([KOLOM])
        for naam in sorted(nieuw, key=lambda x: norm(x)):
            schrijver.writerow([naam])

    args.rapport.parent.mkdir(parents=True, exist_ok=True)
    with args.rapport.open("w", encoding="utf-8", newline="") as f:
        schrijver = csv.writer(f, delimiter=";", lineterminator="\r\n")
        schrijver.writerow(["naam", "besluit", "toelichting"])
        schrijver.writerows(besluiten)

    tellingen: dict[str, int] = {}
    for _, besluit, _ in besluiten:
        tellingen[besluit] = tellingen.get(besluit, 0) + 1
    print(f"{args.variant}: bron={len(bron)} nieuw={len(nieuw)} NORM_VERSIE={NORM_VERSIE}")
    for besluit, aantal in sorted(tellingen.items()):
        print(f"  {besluit}: {aantal}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
