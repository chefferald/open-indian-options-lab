"""Integer cash and basis-point boundaries shared by the offline scenarios."""

from dataclasses import dataclass


def integer(name: str, value: int, minimum: int | None = 0) -> None:
    # bool is a subclass of int. Accepting it would turn True into one paisa.
    if type(value) is not int or (minimum is not None and value < minimum):
        suffix = "" if minimum is None else f" >= {minimum}"
        raise ValueError(f"{name} must be an integer{suffix}")


def ceil_div(n: int, d: int) -> int:
    return -(-n // d)


@dataclass(frozen=True)
class Credit:
    """Paise needed from one source and the smallest sufficient fraction of it."""

    needed: int
    source: int

    def __post_init__(self) -> None:
        integer("needed", self.needed)
        integer("source", self.source)

    def gap(self, bp: int) -> int:
        """The source releases whole paise only, rounded down separately per book."""
        integer("bp", bp)
        if bp > 10_000:
            raise ValueError("bp must be at most 10000")
        return max(0, self.needed - self.source * bp // 10_000)

    @property
    def minimum_bp(self) -> int | None:
        if self.needed > self.source:
            return None
        return ceil_div(self.needed * 10_000, self.source) if self.needed else 0
