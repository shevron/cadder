"""What a project says about its booklet, in ``[tool.cadder.docs]`` of its ``pyproject.toml``."""

import tomllib
from collections.abc import Mapping
from dataclasses import dataclass, field, fields
from pathlib import Path

#: Paper sizes by name (width, height in mm)
PAPERS: Mapping[str, tuple[float, float]] = {"A4": (210, 297), "A5": (148, 210), "Letter": (215.9, 279.4)}
#: The colors a project can change: the page's, and the arrows' in the pictures
COLORS: Mapping[str, str] = {
    "text": "#111111",
    "accent": "#111111",
    "background": "#ffffff",
    "arrow": "#ffffff",
    "arrow-outline": "#373e4a",
}


@dataclass(frozen=True, kw_only=True)
class DocsConfig:
    """The booklet's settings: all optional. A front matter's ``title`` and ``subtitle`` in
    ``index.md`` take precedence over these."""

    source: str = "booklet"  #: the Markdown folder, relative to the project's root
    title: str = ""  #: on the cover and in the footer (default: the project's name)
    subtitle: str = ""
    paper: str = "A4"
    margin: float = 14  #: mm
    colors: Mapping[str, str] = field(default_factory=dict)  #: some of :data:`COLORS`
    #: the module ``{param}`` reads names from (default: the project's ``params_file``)
    params: str = ""
    css: tuple[str, ...] = ()  #: stylesheets added after cadder's, relative to the project's root

    def __post_init__(self) -> None:
        if self.paper not in PAPERS:
            raise ValueError(f"[tool.cadder.docs] paper {self.paper!r} is not one of {', '.join(PAPERS)}")
        if unknown := set(self.colors) - set(COLORS):
            raise ValueError(
                f"[tool.cadder.docs] colors: no {', '.join(sorted(unknown))} (they are {', '.join(COLORS)})"
            )

    def color(self, name: str) -> str:
        """The color ``name`` of :data:`COLORS`, the project's if it changes it."""
        return self.colors.get(name, COLORS[name])

    @property
    def page_size(self) -> tuple[float, float]:
        """(width, height) of the paper in mm."""
        return PAPERS[self.paper]

    @property
    def text_width(self) -> float:
        """The width inside the margins, mm."""
        return self.page_size[0] - 2 * self.margin


def load_config(root: Path) -> DocsConfig:
    """The settings of the project at ``root``."""
    pyproject = root / "pyproject.toml"
    table: dict[str, object] = {}
    if pyproject.is_file():
        with pyproject.open("rb") as f:
            table = tomllib.load(f).get("tool", {}).get("cadder", {}).get("docs", {})
    known = {f.name for f in fields(DocsConfig)}
    if unknown := set(table) - known:
        raise ValueError(f"[tool.cadder.docs] has no {', '.join(sorted(unknown))} (it has {', '.join(sorted(known))})")
    if "css" in table:
        table["css"] = tuple(table["css"])  # type: ignore[arg-type]
    return DocsConfig(**table)  # type: ignore[arg-type]
