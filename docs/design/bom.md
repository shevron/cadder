# Bill of materials

A line of the bill of materials is a **part number**, not a Python object (C13). Code: `cadder.bom`,
`naming`, `ledger`.

`bom(model)` counts every listed part in the tree of sub-assemblies, except reference geometry (C11).
The command line, the studio and booklets render that one `Bom`. The CSV's columns are `ipn, qty, name,
description, kind, material, manufacturer, mpn, supplier_url`.

## Identity

| Field | Is | From |
|---|---|---|
| `name` | Short, unique, ASCII: what one types into a vendor's search box | `bom_name()` |
| `description` | For people; may use Ø and × | `bom_description()` |
| `ipn` | The internal part number: unique, stable, `A-Z a-z 0-9 . -`, so it survives file names, URLs and CSV | `ipn_parts()` after a prefix |

A hardware class derives all three from its fields. A project's own part takes its name from the
registry (`motor_mount` → `Motor Mount`). A one-off bought part states them in a `BomInfo`, and what is
stated wins over what is generated.

**Equal IPNs mean interchangeable parts.** Lines group by IPN, and two different specs with one IPN are
an error naming both. Dimensions are therefore rounded deliberately: to 0.1 mm, and lengths cut to
measure up to the next millimeter, so two belts of 768.82 and 768.84 mm are one line.

## Part numbers

The first segment is always four letters and says how the part is sourced:

| Prefix | Meaning | Example |
|---|---|---|
| `COTS` | A catalog standard; any vendor will do | `COTS-FAST-SHCS-ISO4762-M5x16-A2` |
| `VEND` | One maker's model | `VEND-MOTR-FT90M` |
| `CUST-PRN`, `CUST-CUT`, `CUST-SHT` | Made by the project: printed, cut to length, cut from sheet | `CUST-PRN-MOTOR-MOUNT` |

- **Standard parts' numbers are generated from the spec,** so every project has the same number for the
  same screw.
- **Custom parts' numbers are their registry names.** That needs no file and no upkeep, and matches the
  name used for the STL and the verdict. The price: renaming a part changes its number. Numbering by
  position in the registry was rejected, because adding a part would renumber the rest.
- **A ledger is optional** (`Project(ipn_ledger="ipn.toml")`), for projects that want opaque numbers
  (`CUST-PRN-0007`). `cadder ipn --sync` appends new parts and retires removed ones, never reusing a
  number; `cadder check` and the BOM fail while a part has no entry.

An IPN identifies the design item, not its revision.
