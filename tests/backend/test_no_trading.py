"""
SECURITY TEST — Critical requirement.

Verifies that NO order-placement code exists anywhere in the application.
The application is ANALYSIS ONLY and must never place, modify, or cancel trades.
"""
import ast
import os
from pathlib import Path
import pytest
import re

APP_DIR = Path(__file__).parent.parent.parent / "backend" / "app"

# Forbidden patterns — these should NEVER appear in application code
FORBIDDEN_ENDPOINT_PATTERNS = [
    "/api/order",
    "/api/buy",
    "/api/sell",
    "/api/cancel-order",
    "/api/place-order",
    "/api/modify-order",
    "/api/trade",
]

FORBIDDEN_FUNCTION_NAMES = [
    "place_order",
    "buy_order",
    "sell_order",
    "cancel_order",
    "modify_order",
    "execute_trade",
    "auto_trade",
    "place_trade",
]

FORBIDDEN_IMPORT_PATTERNS = [
    "upstox_client.order",
    "place_order(",
    "OrderType",
    "TransactionType.BUY",
    "TransactionType.SELL",
]


def get_all_python_files():
    return list(APP_DIR.rglob("*.py"))


def get_all_router_files():
    routers_dir = APP_DIR / "routers"
    return list(routers_dir.glob("*.py"))


class TestNoTradingEndpoints:
    """Verify no broker order endpoints exist."""

    def test_no_order_api_routes(self):
        """No /api/order, /api/buy, /api/sell endpoints must exist."""
        for py_file in get_all_python_files():
            content = py_file.read_text(encoding="utf-8")
            for pattern in FORBIDDEN_ENDPOINT_PATTERNS:
                assert pattern not in content, (
                    f"FORBIDDEN trading endpoint '{pattern}' found in {py_file}. "
                    "This application is ANALYSIS ONLY and must not contain order endpoints."
                )

    def test_no_order_placement_functions(self):
        """No order-placement function names must appear."""
        for py_file in get_all_python_files():
            content = py_file.read_text(encoding="utf-8")
            for func_name in FORBIDDEN_FUNCTION_NAMES:
                # Check for function definitions
                assert f"def {func_name}" not in content, (
                    f"FORBIDDEN function '{func_name}' found in {py_file}."
                )

    def test_no_forbidden_import_patterns(self):
        """No direct broker order API patterns must exist."""
        for py_file in get_all_python_files():
            content = py_file.read_text(encoding="utf-8")
            for pattern in FORBIDDEN_IMPORT_PATTERNS:
                assert pattern not in content, (
                    f"FORBIDDEN broker order pattern '{pattern}' found in {py_file}."
                )

    def test_routers_contain_no_post_order(self):
        """Router files must not contain POST endpoints for orders."""
        for router_file in get_all_router_files():
            content = router_file.read_text(encoding="utf-8")
            # Check for router.post with order-related paths
            for forbidden in ['"order"', '"buy"', '"sell"', '"trade"', '"execute"']:
                # Basic string check — not decorator-aware, but catches obvious cases
                if f"@router.post({forbidden}" in content or f"@router.post('{forbidden}'" in content:
                    pytest.fail(
                        f"Found forbidden POST endpoint {forbidden} in {router_file}. "
                        "This application must not contain broker order endpoints."
                    )

    def test_upstox_client_is_readonly(self):
        """Upstox client must only contain read methods."""
        upstox_file = APP_DIR / "market_data" / "upstox.py"
        assert upstox_file.exists()
        content = upstox_file.read_text(encoding="utf-8")

        forbidden_methods = ["post_order", "place_order", "cancel_order", "modify_order"]
        for method in forbidden_methods:
            assert method not in content, (
                f"FORBIDDEN method '{method}' found in upstox.py. "
                "Upstox client must be read-only."
            )

    def test_repo_has_no_forbidden_upstox_endpoints_or_order_sdk_imports(self):
        """Only UpstoxReadOnlyClient may open a broker connection or import its SDK."""
        root = APP_DIR.parents[1]
        forbidden = re.compile(r"(?:/v[23])?/(?:order|orders|gtt|portfolio|funds?|trades?)(?:/|\?|\b)", re.I)
        violations = []
        for source in root.rglob("*.py"):
            if any(part in {"venv", ".venv", ".task-venv", ".uv-cache", ".runtime", "node_modules", "__pycache__", "tests"} for part in source.parts):
                continue
            text = source.read_text(encoding="utf-8", errors="ignore")
            is_exchange_archive_fetch = source.relative_to(root).as_posix() == "scripts/download_bhavcopy.py"
            if forbidden.search(text):
                violations.append(f"forbidden endpoint in {source.relative_to(root)}")
            try:
                tree = ast.parse(text)
            except SyntaxError:
                continue
            for node in ast.walk(tree):
                if source.name != "upstox.py" and "api.upstox.com" in text:
                    violations.append(f"broker URL outside UpstoxReadOnlyClient in {source.relative_to(root)}")
                if isinstance(node, ast.ImportFrom) and node.module and "upstox_client" in node.module:
                    if source.name != "upstox.py" or any(any(term in alias.name.lower() for term in ("order", "gtt", "trade")) for alias in node.names):
                        violations.append(f"order SDK import in {source.relative_to(root)}:{node.lineno}")
                if isinstance(node, ast.ImportFrom) and node.module in {
                    "app.market_data.upstox_enhanced", "app.market_data.websocket"
                }:
                    violations.append(f"duplicate broker client import in {source.relative_to(root)}:{node.lineno}")
                if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
                    owner = node.func.value.id if isinstance(node.func.value, ast.Name) else ""
                    if not is_exchange_archive_fetch and "api.upstox.com" in text and source.name != "upstox.py" and owner in {"httpx", "requests"} and node.func.attr in {"AsyncClient", "Client", "get", "post", "put", "delete", "request"}:
                        violations.append(f"direct HTTP client use outside UpstoxReadOnlyClient in {source.relative_to(root)}:{node.lineno}")
        assert not violations, "\n".join(violations)

    def test_paper_package_has_no_network_or_mutating_broker_path(self):
        paper_dir = APP_DIR / "paper"
        forbidden_methods = {"place_order", "modify_order", "cancel_order", "place_gtt", "modify_gtt", "cancel_gtt"}
        violations = []
        for source in paper_dir.rglob("*.py"):
            content = source.read_text(encoding="utf-8", errors="ignore")
            if "import httpx" in content or "import requests" in content or "api.upstox.com" in content:
                violations.append(f"direct network access in {source}")
            try:
                tree = ast.parse(content)
            except SyntaxError:
                continue
            for node in ast.walk(tree):
                if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr.lower() in forbidden_methods:
                    violations.append(f"mutating broker method in {source}:{node.lineno}")
        assert not violations, "\n".join(violations)

    def test_duplicate_upstox_clients_are_removed(self):
        market_data = APP_DIR / "market_data"
        assert not (market_data / "upstox_enhanced.py").exists()
        assert not (market_data / "websocket.py").exists()

    def test_disclaimer_present_in_main(self):
        """Main application file must contain the analysis-only disclaimer."""
        main_file = APP_DIR / "main.py"
        assert main_file.exists()
        content = main_file.read_text(encoding="utf-8")
        assert "ANALYSIS ONLY" in content, (
            "Main application file must prominently display the ANALYSIS ONLY disclaimer."
        )

    def test_disclaimer_present_in_upstox(self):
        """Upstox client must document its read-only nature."""
        upstox_file = APP_DIR / "market_data" / "upstox.py"
        content = upstox_file.read_text(encoding="utf-8")
        assert "READ-ONLY" in content or "read-only" in content.lower() or "MUST NOT" in content


class TestAPIStructure:
    """Validate allowed API structure."""

    def test_allowed_router_verbs(self):
        """Routers should only use GET for market data, POST only for backtest/paper."""
        allowed_post_files = {"backtest.py", "paper.py"}
        for router_file in get_all_router_files():
            if router_file.name in allowed_post_files:
                continue
            content = router_file.read_text(encoding="utf-8")
            # market.py and options.py should only have GET endpoints
            if router_file.name in ("market.py", "options.py"):
                assert "@router.post" not in content, (
                    f"{router_file.name} should only contain GET endpoints."
                )
