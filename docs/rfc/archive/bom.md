# RFC: a BOM that other tools can use (names, descriptions, IPNs)

| | |
|---|---|
| **State** | **IMPLEMENTED** |
| **Version** | 1.0 |
| **Created** | 2026-12-06 |
| **Updated** | 2026-12-22 |
| **Decisions** | C13 ([`decisions.md`](../../decisions.md)) |
| **Design** | [`design/bom.md`](../../design/bom.md) |

> An archived record: it says what was proposed and learned, not how cadder works now.

## 1. Problem

`cadder bom` prints `count, part, kind, class, material, details, description`. Vendor sites and
PLM/ERP tools want a part number, a short unambiguous name, a quantity and a description:

* `class` is a Python class name: debugging noise. Dropped.
* `part` (what to buy, `SHCS M5×42 (ISO 4762)`) and `description` (the first sentence of the
  class docstring: the same for every `SocketHeadScrew`, whatever its size) say overlapping,
  inconsistent things. `details` repeats the dataclass fields (`size 5; length 42`).
* There is no part number. Lines are grouped by `Part` equality, so two belts of 768.82 and
  768.84 mm are two lines of the same name.

## 2. Proposed columns

`ipn, qty, name, description, kind, material, manufacturer, mpn, supplier_url` (UTF-8 CSV, one
header row; the last three are empty unless a part gives them). `class` and `details` go; what `details` carried is now in
`name`.

| column | meaning |
|---|---|
| `ipn` | internal part number: unique, stable, ASCII (§4) |
| `qty` | how many (sub-assemblies included) |
| `name` | short, unique, accurate, ASCII: what you type in a vendor's search box |
| `description` | human-friendly and equally accurate (may use Ø × ·) |
| `kind` | `printed`, `cut`, `sheet`, `purchased` (the make/buy split) |
| `material` | as now ("" for most bought parts) |
| `manufacturer`, `mpn`, `supplier_url` | from `BomInfo`; empty when not given |

Lines are grouped by **IPN**, not by `Part` equality: equal IPN means interchangeable. Two
distinct specs that produce one IPN are an error (`cadder bom` fails, naming both).

## 3. Names and descriptions: two hooks per class

`Hardware.designation()` already is "what to buy", so it becomes the name's hook rather than
adding a parallel concept. Per class, three methods (all on `Part`, with defaults):

```python
class SocketHeadScrew(Hardware):
    size: float
    length: float
    grade: str = ""  # "A2", "12.9", ... ("" = unspecified, left out)

    def bom_name(self) -> str:  # replaces designation()
        return join("ISO 4762 SHCS", f"M{num(self.size)}x{num(self.length)}", self.grade)

    def bom_description(self) -> str:
        return join(
            "ISO 4762 socket-head cap screw", f"M{num(self.size)}x{num(self.length)} mm", GRADES.get(self.grade)
        )  # "A2 stainless steel"

    def ipn_parts(self) -> tuple[str, ...]:  # joined by "-" after the prefix, see §4
        return ("FAST", "SHCS", "ISO4762", f"M{num(self.size)}x{num(self.length)}", self.grade)
```

* `Hardware.name` becomes `bom_name()` (as it is `designation()` today); `description` becomes
  `bom_description()` instead of the docstring's first sentence. Nothing else reads them.
* Helpers in `cadder.bom`: `num()` formats a number the same way everywhere (`:g`, rounded to
  0.1 mm; lengths bought by cut-to-length round up to 1 mm, so belts merge), `join()` drops empty
  parts, and `ascii_name()` replaces `× → x`, `Ø → D`, `· → -`.
* **Printed, cut and sheet parts** (project-made): `bom_name` = the registry name humanized
  (`x_motor_mount` → `X Motor Mount`: `_` to space, words capitalized, all-caps words such as
  `PSU` kept), `bom_description` = the part's `description` as now. Nothing to write. The IPN
  still comes from the registry name, not the humanized one.
* **One-off bought parts** give the strings at construction, via one small frozen dataclass so
  the fields don't collide with the methods:

```python
HORN_PIN = PurchasedPart(
    name="horn_pin",
    description="...",
    bom=BomInfo(
        name="ISO 4762 SHCS M2x8 A2",
        description="M2 screw through the servo horn",
        ipn="COTS-FAST-SHCS-ISO4762-M2x8-A2",
        manufacturer="",
        mpn="",
        supplier_url="",
    ),
)
```

  Any field of `BomInfo` left empty is derived (`name` from the part's name, `ipn` from §4), and
  a non-empty one wins over a class's hook. A project overrides a standard part's identity by
  passing `bom=` or by subclassing and overriding the hooks (e.g. `class Fastener(SocketHeadScrew)`
  with its own `ipn_parts()` for a house numbering).

## 4. IPNs

Format: `<SRC>-<segment>-<segment>...`, upper-case ASCII plus `.` and the `x` in sizes
(`[A-Za-z0-9.-]`, checked), so it survives file names, URLs and CSV.

### Prefix: how the part is sourced

| prefix | sourcing | examples |
|---|---|---|
| `COTS` | common off-the-shelf: a catalog standard, any vendor will do | ISO/DIN fasteners, bearings, GT2 belt, V-slot, NEMA17, shafts |
| `VEND` | vendor-specific: one maker's model, not substitutable | FT90M servo, a named PSU, an XT60E-F connector |
| `CUST-PRN` | custom, 3D-printed | `x_motor_mount` |
| `CUST-CUT` | custom, cut to length from stock | a cut tube |
| `CUST-SHT` | custom, cut from sheet (laser, CNC, saw) | baseboard, bed panel |

The first segment is always four letters.

### Standard parts: `COTS-<CATEGORY>-<TYPE>-<STANDARD>-<SIZE>-<GRADE>`

Generated by the class's `ipn_parts()`, so every project that uses cadder produces the same IPN
for the same screw. Category codes come from `CATEGORY` (a small table in cadder; an unknown
category uses its first four letters, upper-case): `FAST`, `BRNG`, `LMOT`, `MOTR`, `BELT`,
`EXTR`, `ELEC`, `PULY`, `SPRG`, `HNGE`, `STCK`, `TOOL`, `CABL`.

### Custom parts: derived from the registry name; ledger as a fallback

The question is what makes `CUST-PRN-…` unique *and* stable. Options:

| | how | stable under | needs upkeep |
|---|---|---|---|
| A. registry order | `CUST-PRN-0007` = 7th registered | nothing (inserting a part renumbers everything) | no |
| B. ledger file | committed `ipn.toml`: `x_motor_mount = "CUST-PRN-0007"`, new parts appended by a command, ids never reused | renames (alias entry), reordering | a command and a test |
| C. derived from name | `CUST-PRN-X-MOTOR-MOUNT` (name upper-cased, `_` → `-`) | order, additions | no |

**Decided: C by default; B as an opt-in fallback, built after C** (`Project(ipn_ledger="ipn.toml")`):

* C needs no file, no command and no discipline; registry names are already unique and are the
  names the project uses everywhere (STL files, FEM verdicts, the studio), so the IPN is
  readable in a CSV and cannot drift from them. A is rejected: the numbers change whenever
  someone adds a part.
* C's weakness is that renaming a part changes its IPN. A rename is already a visible change
  (the STL, the verdicts), and a part that must keep its number passes `bom=BomInfo(ipn=...)`.
* A project that wants opaque sequential numbers (PLM practice) switches B on: `cadder ipn
  --sync` appends new parts to the ledger (and marks vanished ones `retired`, never reusing the
  id); `cadder check` and the BOM fail while a listed custom part has no entry, so it cannot be
  forgotten. Entries may also carry the part's old names (aliases) after a rename. The ledger
  holds only the number, so it never conflicts with the code except by adding a line.
* IPNs identify the *design item*, not its revision. A revision column (from the part's spec
  hash) can be added later without changing any IPN.

Examples (this repository's BOM):

| part | `name` | `ipn` |
|---|---|---|
| `SocketHeadScrew(5, 16, "A2")` | `ISO 4762 SHCS M5x16 A2` | `COTS-FAST-SHCS-ISO4762-M5x16-A2` |
| `LowHeadScrew(5, 25)` | `DIN 7984 LHCS M5x25` | `COTS-FAST-LHCS-DIN7984-M5x25` |
| `CountersunkScrew(5, 30)` | `ISO 10642 CSK M5x30` ¹ | `COTS-FAST-CSK-ISO10642-M5x30` |
| `HexNut(3)` | `ISO 4032 Hex Nut M3` | `COTS-FAST-NUT-ISO4032-M3` |
| `Washer(5)` | `ISO 7089 Washer M5` | `COTS-FAST-WSH-ISO7089-M5` |
| `TNut(5)` | `T-Nut M5 V-Slot 20` | `COTS-FAST-TNUT-VSLOT20-M5` |
| GT2 belt, 768.82 mm | `GT2 Belt 6mm L769` | `COTS-BELT-GT2-W6-L769` |
| GT2 pulley | `GT2 Pulley 20T B5` | `COTS-PULY-GT2-20T-B5` |
| `Nema17(39.2)` | `NEMA17 Stepper L39.2` | `COTS-MOTR-NEMA17-L39.2` |
| V-slot 2040 × 520 | `V-Slot 2040 L520` | `COTS-EXTR-VSLOT-2040-L520` |
| bearing 625 | `Bearing 625` | `COTS-BRNG-625` |
| FT90M servo | `FT90M Micro Servo` | `VEND-MOTR-FT90M` |
| `x_motor_mount` (printed) | `X Motor Mount` | `CUST-PRN-X-MOTOR-MOUNT` |
| `baseboard` (sheet) | `Baseboard` | `CUST-SHT-BASEBOARD` |

¹ standard to be confirmed against the head diameter cadder models.

Checks (in cadder's test helpers, so a project's own tests get them): every listed part's IPN
matches the charset; two parts with one IPN are the same spec; one name ↔ one IPN.

## 5. Rounded dimensions and grouping

Because lines group by IPN, `num()` decides what counts as "the same part". Rules: screw and
shaft lengths as given (they are catalog sizes); lengths that are cut to measure (belts,
extrusion, tubes) round **up** to the next mm in the name and IPN; the exact length stays on the
part (and is a column option later, "cut length"). The 25.0 vs 25 float noise in today's BOM
disappears.

## 6. Work

1. `cadder.bom`: columns, `BomInfo`, `num`/`join`/`ascii_name`, group by IPN, collision error,
   `Bom.to_dict` (`ipn` replaces the studio's `id` use; `part_id` stays for the 3D link).
2. `Part`/`Hardware`: `bom` field, `bom_name()`, `bom_description()`, `ipn()` (prefix by kind,
   then `ipn_parts()`); `Hardware.name`/`description` from them.
3. All ~28 hardware classes: rename `designation()` → `bom_name()`, add `bom_description()` and
   `ipn_parts()`; fasteners get `grade`.
4. Optional ledger: `ipn.toml`, `cadder ipn --sync`, the check.
5. Tests (the old names in `test_assembly.py` change), README, `docs/decisions.md` (new
   decision), the studio's BOM table and CSV download.
6. plotzker: `BomInfo` on its one-off purchased parts (horn pin, PSU, steel sheet, belt ends and
   returns, loom, pen), a `grade` for its screws, re-run `cadder bom` and review the CSV.

## 7. Decisions (review of 2026-12-06)

1. Custom IPNs: name-derived (C); the ledger (B) is a nice-to-have fallback (§6 step 4, last).
2. Fasteners' default `grade` is `""`: left out of name, description and IPN.
3. First IPN segment is four letters: `COTS`, `VEND`, `CUST` (then `PRN`, `CUT` or `SHT`).
4. Columns include `manufacturer`, `mpn` and `supplier_url` now; `qty` replaces `count`.
5. Printed and cut parts' `name` is the humanized registry name.
