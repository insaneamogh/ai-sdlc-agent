from cart import Cart, Item


def test_subtotal_counts_quantities():
    cart = Cart()
    cart.add(Item("pen", 150, quantity=3))
    cart.add(Item("book", 1200))
    assert cart.subtotal() == 1650


def test_total_takes_off_the_discount():
    cart = Cart([Item("lamp", 4000)], discount=25)
    assert cart.total() == 3000
