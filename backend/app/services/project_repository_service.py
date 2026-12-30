"""Role-aware catalog and curated snippet extraction for assessment projects."""

from __future__ import annotations

import inspect
import re

from app.assessment_projects.quickcart import inventory, orders, pricing
from app.models.interview import InterviewSession


_PROJECTS = {
    "quickcart": {
        "name": "QuickCart",
        "domain": "E-commerce and Order Management",
        "stack": "Python, FastAPI, SQLite",
        "introduction": (
            "You are joining the QuickCart backend team. The service coordinates "
            "catalogue, carts, pricing, inventory, orders, and payment-provider calls."
        ),
    }
}

_CHALLENGE_DEFINITIONS = [
    {
        "challenge_id": "quickcart-comprehension-01",
        "category": "Code Comprehension",
        "competency": "Code comprehension",
        "title": "Trace the order summary",
        "scenario": "A support engineer needs to explain why an order summary contains a total and item names.",
        "instructions": (
            "Explain the execution flow, inputs, outputs, dependencies, and what happens "
            "if an order line references a product that is not in the supplied mapping."
        ),
        "function": orders.build_order_summary,
        "expected_candidate_task": "Explain the order-summary execution flow and its failure behavior.",
        "evaluation_criteria": [
            "Identifies input mapping and order-line dependencies",
            "Traces item construction and total calculation",
            "Recognizes missing-product KeyError behavior",
        ],
        "hidden_test_cases": [
            {"case": "order with multiple known products", "purpose": "trace names, quantities, and total"},
            {"case": "order references absent product", "purpose": "identify lookup failure"},
        ],
        "imports": "from collections.abc import Mapping\n\nfrom app.assessment_projects.quickcart.models import Order, Product\nfrom app.assessment_projects.quickcart.pricing import calculate_order_total\n",
        "read_only": True,
        "base_difficulty": 2,
    },
    {
        "challenge_id": "quickcart-logic-02",
        "category": "Logic Tracing",
        "competency": "Logical reasoning",
        "title": "Trace coupon pricing",
        "scenario": "A customer checks out with a 10% coupon and several cart lines.",
        "instructions": (
            "For a subtotal of 12,500 paise and coupon SAVE10, predict the discount and "
            "total. Explain how the result changes for an unknown coupon and for a blank code."
        ),
        "function": pricing.apply_coupon,
        "expected_candidate_task": "Trace SAVE10, an unknown coupon, and an empty coupon against the provided amounts.",
        "evaluation_criteria": [
            "Calculates percentage discount in paise",
            "Explains unknown and blank coupon behavior",
            "Identifies the WELCOME250 threshold edge case",
        ],
        "hidden_test_cases": [
            {"case": "SAVE10 on odd subtotal", "purpose": "check integer floor behavior"},
            {"case": "WELCOME250 below and at threshold", "purpose": "check eligibility boundary"},
        ],
        "imports": "from collections.abc import Mapping\n\n",
        "read_only": True,
        "base_difficulty": 2,
        "sample_inputs": [
            {"subtotal_paise": 12500, "coupon_code": "SAVE10"},
            {"subtotal_paise": 12500, "coupon_code": "NO-SUCH-CODE"},
        ],
    },
    {
        "challenge_id": "quickcart-bug-03",
        "category": "Bug Identification",
        "competency": "Bug identification",
        "title": "Review stock reservation",
        "scenario": "A regression report says customers can reserve more units than the warehouse has.",
        "instructions": (
            "Identify the defect in the modified snippet, explain the customer and inventory "
            "impact, and describe a correction plus an edge-case test."
        ),
        "function": inventory.reserve_stock,
        "expected_candidate_task": "Locate the altered stock guard and explain its impact.",
        "evaluation_criteria": [
            "Identifies the reversed inventory comparison",
            "Explains negative stock and valid-order rejection outcomes",
            "Proposes an equality and over-reservation regression case",
        ],
        "hidden_test_cases": [
            {"case": "requested quantity exceeds stock", "purpose": "prevent negative inventory"},
            {"case": "requested quantity equals stock", "purpose": "allow exact depletion"},
        ],
        "imports": "from app.assessment_projects.quickcart.models import Product\n\n",
        "read_only": True,
        "base_difficulty": 2,
        "buggy": True,
    },
    {
        "challenge_id": "quickcart-debug-04",
        "category": "Debugging",
        "competency": "Debugging ability",
        "title": "Diagnose a checkout failure",
        "scenario": "Checkout returns HTTP 500 for an order whose product was archived after it entered the cart.",
        "instructions": (
            "Use the failing trace to identify the root cause, propose a robust correction "
            "at the service boundary, and state what should happen to inventory and payment."
        ),
        "function": orders.build_order_summary,
        "expected_candidate_task": "Diagnose the missing-product lookup failure and describe a safe checkout boundary.",
        "evaluation_criteria": [
            "Connects KeyError to stale cart product reference",
            "Explains why payment must not be captured for invalid lines",
            "Describes inventory and order-state recovery",
        ],
        "hidden_test_cases": [
            {"case": "archived product id absent from active product mapping", "purpose": "avoid unhandled server error"},
        ],
        "imports": "from collections.abc import Mapping\n\nfrom app.assessment_projects.quickcart.models import Order, Product\nfrom app.assessment_projects.quickcart.pricing import calculate_order_total\n",
        "read_only": True,
        "base_difficulty": 3,
        "error": (
            "Failing test: build_order_summary(order, products_by_id) raises KeyError "
            "'sku-archived' when a cart line refers to a product absent from products_by_id."
        ),
    },
    {
        "challenge_id": "quickcart-feature-05",
        "category": "Feature Implementation",
        "competency": "Implementation ability",
        "title": "Add the delivery rule",
        "scenario": "QuickCart is piloting a flat delivery charge for small orders.",
        "instructions": (
            "Modify the existing order-total function to add a delivery charge of ₹50 "
            "when the discounted order total is below ₹500. Keep all existing coupon and "
            "quantity behavior intact; clarify the currency unit and boundary behavior."
        ),
        "function": pricing.calculate_order_total,
        "expected_candidate_task": "Modify order pricing to add the stated small-order delivery charge.",
        "evaluation_criteria": [
            "Applies the delivery fee after discount calculation",
            "Uses the specified strict below-threshold comparison",
            "Preserves existing quantity and coupon behavior",
            "States currency units and boundary behavior",
        ],
        "hidden_test_cases": [
            {"case": "discounted total below 500 rupees", "purpose": "apply delivery charge"},
            {"case": "discounted total exactly 500 rupees", "purpose": "do not apply delivery charge"},
            {"case": "discounted total above 500 rupees", "purpose": "preserve total"},
        ],
        "imports": "from collections.abc import Mapping, Sequence\n\nfrom app.assessment_projects.quickcart.pricing import apply_coupon, calculate_subtotal\n",
        "read_only": False,
        "base_difficulty": 3,
    },
    {
        "challenge_id": "quickcart-optimisation-06",
        "category": "Code Improvement and Optimisation",
        "competency": "Code quality and engineering judgement",
        "title": "Review low-stock reporting",
        "scenario": "The inventory dashboard runs this query over a large product catalogue.",
        "instructions": (
            "Describe a more maintainable or efficient approach, its complexity, and any "
            "trade-offs. Do not change the business rule for inactive products."
        ),
        "function": inventory.low_stock_products,
        "expected_candidate_task": "Propose a maintainable improvement and explain its cost and trade-offs.",
        "evaluation_criteria": [
            "Preserves active-product and threshold semantics",
            "Analyzes current and proposed time/space complexity",
            "Discusses whether indexing or query-level filtering fits the workload",
        ],
        "hidden_test_cases": [
            {"case": "inactive low-stock product", "purpose": "preserve active-only filtering"},
            {"case": "threshold boundary", "purpose": "preserve inclusive comparison"},
        ],
        "imports": "from collections.abc import Iterable\n\nfrom app.assessment_projects.quickcart.models import Product\n",
        "read_only": False,
        "base_difficulty": 3,
    },
]


def list_projects() -> list[dict[str, object]]:
    return [
        {"slug": slug, **details, "available": True}
        for slug, details in _PROJECTS.items()
    ]


def select_project(session: InterviewSession) -> str | None:
    """Choose only projects that fit the role; currently QuickCart is the sole project."""
    role_text = f"{session.target_role} {session.subdomain}".lower()
    role_match = re.search(
        r"\b(engineer|developer|backend|back-end|full[- ]stack|software|api|python|data|platform|ai|machine learning|mlops)\b",
        role_text,
    )
    job_match = re.search(
        r"\b(e-commerce|ecommerce|order management|inventory|payment processing|shopping cart)\b",
        session.job_description.lower(),
    )
    return "quickcart" if role_match or job_match else None


def get_challenge(index: int, *, difficulty_adjustment: int = 0, follow_up: str = "") -> dict:
    definition = _CHALLENGE_DEFINITIONS[index]
    source = inspect.getsource(definition["function"])
    if definition.get("buggy"):
        original_source = source
        source = source.replace(
            "if quantity > product.available_quantity:",
            "if quantity < product.available_quantity:",
            1,
        )
        if source == original_source:
            raise ValueError(f"Controlled bug could not be applied to {definition['challenge_id']}.")
    source = f"{definition.get('imports', '')}\n{source}"

    challenge = {
        "challenge_id": definition["challenge_id"],
        "project_id": "quickcart",
        "index": index,
        "category": definition["category"],
        "competency": definition["competency"],
        "title": definition["title"],
        "scenario": definition["scenario"],
        "instructions": definition["instructions"],
        "expected_candidate_task": definition["expected_candidate_task"],
        "evaluation_criteria": definition["evaluation_criteria"],
        "code": source,
        "language": "python",
        "read_only": definition["read_only"],
        "difficulty": max(1, min(4, definition["base_difficulty"] + difficulty_adjustment)),
        "sample_inputs": definition.get("sample_inputs", []),
        "error_description": definition.get("error", ""),
        "follow_up_question": follow_up,
    }
    if difficulty_adjustment > 0 and index == 4:
        challenge["instructions"] += (
            " Additional constraint: mention how the new charge interacts with a coupon "
            "that brings the discounted total below the threshold."
        )
    return challenge


def challenge_count() -> int:
    return len(_CHALLENGE_DEFINITIONS)
