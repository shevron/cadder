"""How a part is named in a bill of materials: a short unique name, a human description and an
internal part number (IPN), and the helpers that keep the spelling the same everywhere.

* :class:`BomInfo`: what a part states about itself for the bill of materials; any field left
  empty is generated (:meth:`cadder.part.Part.bom_entry`), one stated wins over the generated one.
* :func:`num`, :func:`num_up`, :func:`join`, :func:`ascii_name`, :func:`humanize`, :func:`slug`:
  the helpers a class's ``bom_name()``, ``bom_description()`` and ``ipn_parts()`` are built from.
* :func:`check_ipn`: an IPN is ASCII (``A-Z a-z 0-9 . -``), so it survives file names, URLs, CSV.

An IPN is ``<SOURCING>-<segment>-<segment>...``: the first segment (always four letters) says how
the part is sourced, see :data:`SOURCING`.
"""

import math
import re
from dataclasses import dataclass

#: the first segment of an IPN: how the part comes to us
COTS = "COTS"  #: common off-the-shelf: a catalog standard, any vendor will do
VEND = "VEND"  #: vendor-specific: one maker's model, not substitutable
CUST = "CUST"  #: custom, made by the project (followed by its kind: ``PRN``, ``CUT``, ``SHT``)

#: segments by :attr:`~cadder.hardware.Hardware.CATEGORY`; any other uses its first four letters
CATEGORY_CODES: dict[str, str] = {
    "fastener": "FAST",
    "bracket": "BRKT",
    "bearing": "BRNG",
    "linear motion": "LMOT",
    "motor": "MOTR",
    "belt": "BELT",
    "extrusion": "EXTR",
    "electrical": "ELEC",
    "electronics": "ELEC",
    "pulley": "PULY",
    "spring": "SPRG",
    "damper": "DAMP",
    "foot": "FOOT",
    "hinge": "HNGE",
    "stock": "STCK",
    "tool": "TOOL",
    "cable": "CABL",
}

#: words that keep their capitals in :func:`humanize`
ACRONYMS = frozenset({"psu", "pcb", "led", "usb", "cnc", "gt2", "xy", "fem"})

_IPN = re.compile(r"[A-Za-z0-9.]+(-[A-Za-z0-9.]+)*")
_ASCII = str.maketrans({"×": "x", "Ø": "D", "ø": "d", "·": "-", "°": "deg", "–": "-", "—": "-", "µ": "u", "Ω": "ohm"})


@dataclass(frozen=True)
class BomInfo:
    """What a part says about itself in a bill of materials; "" leaves a field to be generated.

    ``name``: short, unique and accurate, ASCII ("ISO 4762 SHCS M5x16 A2"); ``description``:
    human-friendly and equally accurate; ``ipn``: the internal part number; the rest is for the
    vendor: ``manufacturer``, its part number ``mpn`` and where to buy it.
    """

    name: str = ""
    description: str = ""
    ipn: str = ""
    manufacturer: str = ""
    mpn: str = ""
    supplier_url: str = ""


def num(value: float) -> str:
    """A dimension as it is written in names and IPNs: rounded to 0.1, no trailing zero
    (``25.0`` → ``"25"``, ``39.2`` → ``"39.2"``)."""
    return f"{round(value, 1):g}"


def num_up(value: float) -> str:
    """A dimension that is cut to measure (a belt, a profile) rounded **up** to the next mm, so
    lengths that are bought as the same piece have the same name (``768.82`` → ``"769"``)."""
    return f"{math.ceil(round(value, 6)):g}"


def join(*parts: object, sep: str = " ") -> str:
    """The non-empty ``parts`` joined (a missing grade leaves no gap)."""
    return sep.join(str(p) for p in parts if p not in (None, ""))


def ascii_name(text: str) -> str:
    """``text`` in ASCII (``×`` → ``x``, ``Ø`` → ``D``...), for names vendors' sites take."""
    return text.translate(_ASCII)


def humanize(name: str) -> str:
    """A registry name as a title: ``x_motor_mount`` → ``X Motor Mount``. Words already in capitals,
    words with a digit in them and the :data:`ACRONYMS` (``psu`` → ``PSU``) keep their capitals."""
    return " ".join(_title(w) for w in re.split(r"[_\s]+", name.strip()) if w)


def _title(word: str) -> str:
    if word.lower() in ACRONYMS:
        return word.upper()
    if word.isupper() or any(c.isdigit() for c in word):
        return word
    return word[:1].upper() + word[1:]


def slug(text: str) -> str:
    """``text`` as one IPN segment: upper case, letters and digits, ``_`` and spaces as ``-``."""
    return re.sub(r"[^A-Z0-9.]+", "-", ascii_name(text).upper()).strip("-")


def check_ipn(ipn: str) -> str:
    """``ipn``, or an error if it is empty or has anything but ``A-Z a-z 0-9 . -`` in it."""
    if not _IPN.fullmatch(ipn):
        raise ValueError(f"bad IPN {ipn!r}: use letters, digits, '.' and single '-' between segments")
    return ipn
