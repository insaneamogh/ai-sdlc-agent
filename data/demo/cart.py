"""A shopping cart. Prices are whole cents."""

from dataclasses import dataclass, field


@dataclass
class Item:
    name: str
    price: int
    quantity: int = 1


@dataclass
class Cart:
    items: list[Item] = field(default_factory=list)
    discount: int = 0  # percent

    def add(self, item: Item) -> None:
        self.items.append(item)

    def subtotal(self) -> int:
        return sum(item.price for item in self.items)

    def total(self) -> int:
        return apply_discount(self.subtotal(), self.discount)


def apply_discount(amount: int, percent: int) -> int:
    return amount - amount * percent
