#!/usr/bin/env python3
"""
filter_termen.py - bepaalt welke records nieuw zijn voor de partner en schrijft
de sdo:name van die records naar een CSV.

Invoer: een N-Triples-bestand met CONSTRUCT-resultaat (schema:name en
schema:alternateName per resource). Gebruik:

  python3 filter_termen.py personen --bron bron_personen.nt \
      --partner partner.csv --uit docs/personen.csv \
      --uitsluiten uitsluiten_personen.txt --rapport rapport/personen_beslissingen.csv

  python3 filter_termen.py termen --bron bron_termen.nt ...

Een record wordt uitgesloten als één van zijn labels (sdo:name of
sdo:alternateName) overeenkomt met de partnerlijst. Regels per label:
  - exact:      genormaliseerde waarde komt voor in de partnerlijst
  - omgekeerd:  'Voornaam Achternaam' tegen 'Achternaam, Voornaam (jaar)'
                (jaartallen en lege haakjes weg, tokens gesorteerd)
  - review:     bijna-dubbel (één kant heeft haakjes, de andere niet)
                of (personen) partner bevat alleen de achternaam
Review-records worden niet gepubliceerd maar staan in het rapport.
Het script stopt met fout bij een lege bron of een ongeldige N-Triples-regel.
"""
import argparse
import csv
import re
import sys
import unicodedata
from pathlib import Path

NORM_VERSIE = 1
KOLOM = "naam"              # kopregel van de CSV; None voor geen kopregel
ENCODING_UIT = "utf-8-sig"  # met BOM; "utf-8" als de partner dat vereist

PRED_NAME = {"http://schema.org/name", "https://schema.org/name"}
PRED_ALT = {"http://schema.org/alternateName", "https://schema.org/alternateName"}

TRIPLE = re.compile(
    r'^\s*(<[^>]*>|_:\S+)\s+<([^>]+)>\s+'
    r'("(?:[^"\\]|\\.)*"(?:@[A-Za-z-]+|\^\^<[^>]*>)?|<[^>]*>|_:\S+)\s*\.\s*$'
)
LITERAL = re.compile(r'^"((?:[^"\\]|\\.)*)"')


def unesc(s: str) -> str:
    def vervang(m):
        code = m.group(1)
        if code[0] in "uU":
            return chr(int(code[1:], 16))
        return {"t": "\t", "n": "\n", "r": "\r", '"': '"', "\\": "\\"}.get(code, code)
    return re.sub(r"\\(u[0-9A-Fa-f]{4}|U[0-9A-Fa-f]{8}|.)", vervang, s)


def norm(s: str) -> str:
    """Vergelijkingssleutel. Verander dit niet zonder NORM_VERSIE te verhogen."""
    s = unicodedata.normalize("NFKC", s)
    s = unicodedata.normalize("NFKD", s)
    s = "".join(c for c in s if not unicodedata.combining(c))
    s = s.casefold()
    s = re.sub(r"[^\w\s]|_", " ", s)
    return " ".join(s.split())


def omgekeerd_sleutel(s: str) -> str:
    s = re.sub(r"\b\d{4}\b", " ", s)
    s = re.sub(r"\(\s*\)", " ", s)
    return " ".join(sorted(norm(s).split()))


def basis(s: str) -> str:
    return norm(re.sub(r"\([^)]*\)", " ", s))


TITELS = {"dr", "prof", "drs", "ir", "mr", "ing", "ds", "jhr", "mevr", "mej", "hr", "mw"}


def partner_tokens(s: str) -> frozenset[str]:
    """Partnernaam: zonder haakjesdelen, jaartallen en titels."""
    s = re.sub(r"\([^)]*\)", " ", s)
    s = re.sub(r"\b\d{4}\b", " ", s)
    return frozenset(t for t in norm(s).split() if t not in TITELS)


def bron_tokens(s: str) -> frozenset[str]:
    """Bronnaam: haakjesinhoud (roepnaam) blijft, jaartallen en titels weg."""
    s = re.sub(r"[()]", " ", s)
    s = re.sub(r"\b\d{4}\b", " ", s)
    return frozenset(t for t in norm(s).split() if t not in TITELS)


def lees_partner(pad: Path) -> list[str]:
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


def lees_nt(pad: Path) -> dict[str, dict[str, list[str]]]:
    """Groepeert name- en alternateName-waarden per subject."""
    records: dict[str, dict[str, list[str]]] = {}
    for nr, regel in enumerate(pad.read_text(encoding="utf-8").splitlines(), start=1):
        if not regel.strip() or regel.lstrip().startswith("#"):
            continue
        m = TRIPLE.match(regel)
        if not m:
            sys.exit(f"FOUT: ongeldige N-Triples-regel {nr} in {pad.name}: {regel[:120]}")
        subj, pred, obj = m.group(1), m.group(2), m.group(3)
        if pred not in PRED_NAME and pred not in PRED_ALT:
            continue
        if not obj.startswith('"'):
            continue
        lm = LITERAL.match(obj)
        if not lm:
            continue
        waarde = unesc(lm.group(1)).strip()
        if not waarde:
            continue
        sleutel = "name" if pred in PRED_NAME else "alt"
        records.setdefault(subj, {"name": [], "alt": []})[sleutel].append(waarde)
    return records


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

    records = lees_nt(args.bron)
    if not records:
        print("FOUT: bron bevat geen records; niets gepubliceerd.", file=sys.stderr)
        return 1
    partner = lees_partner(args.partner)
    if not partner:
        print("FOUT: partnerlijst is leeg; niets gepubliceerd.", file=sys.stderr)
        return 1
    uitsluiten = lees_uitsluiten(args.uitsluiten)

    p_exact = {norm(p) for p in partner}
    p_rev = {omgekeerd_sleutel(p): p for p in partner}
    p_basis: dict[str, list[str]] = {}
    for p in partner:
        p_basis.setdefault(basis(p), []).append(p)
    p_enkel = {norm(p) for p in partner if len(norm(p).split()) == 1}
    p_tokens = [(p, partner_tokens(p)) for p in partner]
    p_tokens = [(p, t) for p, t in p_tokens if len(t) >= 2]

    nieuw: list[tuple[str, str]] = []   # (publicatienaam, subject)
    besluiten: list[tuple[str, str, str, str]] = []  # (subject, naam, besluit, toelichting)
    gezien_namen: set[str] = set()

    for subj in sorted(records):
        namen, alts = records[subj]["name"], records[subj]["alt"]
        labels = namen + alts
        publicatienaam = namen[0] if len(namen) == 1 else ""
        if not labels:
            besluiten.append((subj, "", "leeg", "geen name of alternateName"))
            continue
        besluit, toel = None, ""
        if any(norm(l) in uitsluiten for l in labels):
            besluit, toel = "uitgesloten", "uitsluitingslijst"
        if besluit is None:
            for l in labels:
                if norm(l) in p_exact:
                    besluit, toel = "partner_exact", l
                    break
        if besluit is None:
            for l in labels:
                k = omgekeerd_sleutel(l)
                if k in p_rev:
                    besluit, toel = "partner_omgekeerd", f"{l} ~ {p_rev[k]}"
                    break
        if besluit is None and args.variant == "personen":
            for l in labels:
                bt = bron_tokens(l)
                for p, pt in p_tokens:
                    if pt <= bt:
                        besluit, toel = "partner_subset", f"{l} ⊇ {p}"
                        break
                if besluit:
                    break
        if besluit is None and args.variant == "termen":
            for l in labels:
                for p in p_basis.get(basis(l), []):
                    if ("(" in p) != ("(" in l):
                        besluit, toel = "review_bijna_dubbel", f"{l} ~ {p}"
                        break
                if besluit:
                    break
        if besluit is None and args.variant == "personen":
            for l in labels:
                laatste = norm(l).split()[-1:] if norm(l) else []
                if laatste and laatste[0] in p_enkel:
                    besluit, toel = "review_alleen_achternaam_bij_partner", l
                    break
        if besluit is None:
            if len(namen) == 0:
                besluit, toel = "geen_sdo_name", "alleen alternateName; niet gepubliceerd"
            elif len(namen) > 1:
                besluit, toel = "meerdere_sdo_name", "; ".join(namen) + "; niet gepubliceerd"
            elif norm(publicatienaam) in gezien_namen:
                besluit, toel = "dubbel_in_bron", publicatienaam
            else:
                gezien_namen.add(norm(publicatienaam))
                besluit, toel = "nieuw", ""
                nieuw.append((publicatienaam, subj))
        besluiten.append((subj, publicatienaam, besluit, toel))

    args.uit.parent.mkdir(parents=True, exist_ok=True)
    with args.uit.open("w", encoding=ENCODING_UIT, newline="") as f:
        schrijver = csv.writer(f, lineterminator="\r\n")
        if KOLOM:
            schrijver.writerow([KOLOM])
        for naam, _ in sorted(nieuw, key=lambda x: norm(x[0])):
            schrijver.writerow([naam])

    args.rapport.parent.mkdir(parents=True, exist_ok=True)
    with args.rapport.open("w", encoding="utf-8", newline="") as f:
        schrijver = csv.writer(f, delimiter=";", lineterminator="\r\n")
        schrijver.writerow(["resource", "naam", "besluit", "toelichting"])
        schrijver.writerows(besluiten)

    tellingen: dict[str, int] = {}
    for _, _, besluit, _ in besluiten:
        tellingen[besluit] = tellingen.get(besluit, 0) + 1
    print(f"{args.variant}: records={len(records)} nieuw={len(nieuw)} NORM_VERSIE={NORM_VERSIE}")
    for besluit, aantal in sorted(tellingen.items()):
        print(f"  {besluit}: {aantal}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
