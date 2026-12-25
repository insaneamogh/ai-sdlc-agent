"""A model that follows a script, so anyone can watch the agent work before connecting a key.

Only the replies are written in advance. The edits, the sandbox, the tests and the final check are real, so if the
harness were broken, the demo would fail too.
"""

import asyncio
import json
import uuid
from types import SimpleNamespace
from typing import List, Optional

from app.coding.model import OnText, Reply, ToolCall, Usage

TASK = "Customers say the cart total is wrong when they buy several of one item or use a discount. Find out why, fix it, and make sure a discount can never be more than 100%."

STEPS = ["Read the cart code and run its tests", "Fix the wrong totals", "Reject impossible discounts", "Add tests and run everything"]
SCRIPT = [
    ("I'll look at how the cart computes its total, then run the tests to see what really fails.", [
        ("update_plan", {"steps": [{"step": s, "status": "pending" if i else "in_progress"} for i, s in enumerate(STEPS)]}),
        ("explore_code", {"query": "Cart total subtotal apply_discount"})]),
    ("", [("run_command", {"command": "python -m pytest -q"})]),
    ("Two separate bugs. `subtotal` ignores the quantity, and `apply_discount` treats 25 as 2500% because it never divides by 100.", [
        ("edit_file", {"path": "cart.py", "old_text": "        return sum(item.price for item in self.items)",
                       "new_text": "        return sum(item.price * item.quantity for item in self.items)"}),
        ("edit_file", {"path": "cart.py", "old_text": "    return amount - amount * percent",
                       "new_text": "    if not 0 <= percent <= 100:\n        raise ValueError(f\"discount must be from 0 to 100, not {percent}\")\n"
                                   "    return amount - amount * percent // 100"})]),
    ("Now tests for the new rule.", [
        ("update_plan", {"steps": [{"step": s, "status": "done" if i < 3 else "in_progress"} for i, s in enumerate(STEPS)]}),
        ("read_file", {"path": "test_cart.py"})]),
    ("", [("edit_file", {"path": "test_cart.py", "old_text": "from cart import Cart, Item",
                         "new_text": "import pytest\n\nfrom cart import Cart, Item, apply_discount"}),
          ("edit_file", {"path": "test_cart.py", "old_text": "    cart = Cart([Item(\"lamp\", 4000)], discount=25)\n    assert cart.total() == 3000",
                         "new_text": "    cart = Cart([Item(\"lamp\", 4000)], discount=25)\n    assert cart.total() == 3000\n\n\n"
                                     "@pytest.mark.parametrize(\"percent\", [-1, 101])\ndef test_impossible_discounts_are_refused(percent):\n"
                                     "    with pytest.raises(ValueError):\n        apply_discount(1000, percent)"})]),
    ("", [("run_command", {"command": "python -m pytest -q"})]),
    ("", [("update_plan", {"steps": [{"step": s, "status": "done"} for s in STEPS]}), ("finish", {"summary": "The totals are right again. There were two bugs in `cart.py`:\n\n- `subtotal` added each price once and ignored the quantity.\n"
                                 "- `apply_discount` used the percentage as a whole number, so 25% took off 25 times the price.\n\n"
                                 "A discount below 0 or above 100 now raises a `ValueError`, and tests cover it."})]),
]
OVER = "This demo follows a fixed script, so it cannot take new requests. Connect a model with your own key to carry on."


PACE = 1.0  # tests set this to 0


class DemoClient:
    provider = SimpleNamespace(id="demo")
    model = "scripted demo"
    context = 128_000

    async def complete(self, system: str, history: List[dict], tools: Optional[List[dict]] = None, on_text: OnText = None) -> Reply:
        step = sum(m["role"] == "assistant" for m in history)
        text, calls = SCRIPT[step] if step < len(SCRIPT) else ("", [("finish", {"summary": OVER})])
        for word in text.split(" "):
            if on_text:
                await on_text("text", word + " ")
            await asyncio.sleep(0.02 * PACE)
        await asyncio.sleep(0.4 * PACE)
        return Reply(text=text, stop="tools", model=self.model, usage=Usage(),
                     tool_calls=[ToolCall(uuid.uuid4().hex[:12], name, args, json.dumps(args)) for name, args in calls])

    async def close(self) -> None:
        pass
