"""The demo project's parameters, as a booklet reads them."""

from dataclasses import dataclass

from demo.slide import HOLE_X, SCREW


@dataclass(frozen=True)
class SlideParams:
    """What the slide's booklet says in numbers."""

    screw: object = SCREW
    hole_x: tuple[float, ...] = HOLE_X
    travel: float = 80

    @property
    def hole_pitch(self) -> float:
        """Between the two screws."""
        return self.hole_x[1] - self.hole_x[0]


SLIDE = SlideParams()
