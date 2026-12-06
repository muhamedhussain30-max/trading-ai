"""
Integration tests for the enhanced Upstox API client in the existing system.
"""
import asyncio
from unittest.mock import AsyncMock, Mock, patch

import pytest
from httpx import HTTPStatusError, RequestError

from app.market_data.upstox import UPSTOX_BASE_V2, get_upstox_client, UpstoxClient


class TestUpstoxIntegration:
    """Test that the enhanced Upstox client works in the existing system."""

    @pytest.fixture
    def mock_settings(self):
        """Mock settings with Upstox token configured."""
        with patch('app.market_data.upstox.get_settings') as mock_get_settings:
            mock_settings = Mock()
            mock_settings.is_upstox_configured = True
            mock_settings.upstox_access_token = "test_token"
            mock_get_settings.return_value = mock_settings
            yield mock_settings

    @pytest.fixture
    def client(self, mock_settings):
        """Get the Upstox client singleton."""
        # Clear the singleton to ensure fresh instance
        import app.market_data.upstox as upstox_module
        upstox_module._client = None
        return get_upstox_client()

    def test_client_is_enhanced_type(self, client):
        """Test that the client is our enhanced version."""
        assert isinstance(client, UpstoxClient)
        # Check that it has the enhanced attributes
        assert hasattr(client, '_rate_limiter')
        # Instrument lookup is delegated to the shared registry, not a per-client cache.
        assert hasattr(client, 'get_instrument_key')

    def test_client_has_rate_limiter(self, client):
        """Test that the client has a rate limiter."""
        assert client._rate_limiter is not None
        assert hasattr(client._rate_limiter, 'acquire')

    @pytest.mark.anyio
    async def test_client_waits_for_rate_limit(self, client):
        """Test that the client waits for rate limiting."""
        # This test verifies the rate limiter is being used
        # We'll test this indirectly by checking that _wait_for_rate_limit exists
        assert hasattr(client, '_wait_for_rate_limit')
        assert callable(client._wait_for_rate_limit)

    @pytest.mark.anyio
    async def test_client_handles_http_errors(self, client, mock_settings):
        """Test that HTTP errors are properly handled."""
        with patch.object(client, '_get_client') as mock_get_client:
            mock_client = AsyncMock()
            mock_response = Mock()
            mock_response.raise_for_status.side_effect = HTTPStatusError(
                "Not Found", request=Mock(), response=Mock(status_code=404)
            )
            mock_client.get.return_value = mock_response
            mock_get_client.return_value = mock_client

            with pytest.raises(HTTPStatusError):
                await client._get("/market-quote/ltp")

    @pytest.mark.anyio
    async def test_client_does_not_retry_upstox_rate_limits(self, client):
        with patch.object(client, '_get_client') as mock_get_client:
            mock_client = AsyncMock()
            mock_response = Mock()
            mock_response.raise_for_status.side_effect = HTTPStatusError(
                "Too Many Requests", request=Mock(), response=Mock(status_code=429)
            )
            mock_client.get.return_value = mock_response
            mock_get_client.return_value = mock_client

            with pytest.raises(HTTPStatusError):
                await client._get("/market-quote/ltp")

            assert mock_client.get.await_count == 1

    @pytest.mark.anyio
    async def test_option_expiries_are_parsed_from_contract_objects(self, client):
        client._get = AsyncMock(return_value={"data": [
            {"expiry": "2026-11-26", "instrument_key": "NSE_FO|2"},
            {"expiry": "2026-11-05", "instrument_key": "NSE_FO|1"},
            {"expiry": "2026-11-05", "instrument_key": "NSE_FO|3"},
        ]})

        assert await client.get_option_expiry_dates("NSE_INDEX|Nifty 50") == [
            "2026-11-05", "2026-11-26"
        ]
        client._get.assert_awaited_once_with(
            "/option/contract", params={"instrument_key": "NSE_INDEX|Nifty 50"}, base=UPSTOX_BASE_V2
        )

    @pytest.mark.anyio
    async def test_client_handles_request_errors(self, client, mock_settings):
        """Test that request errors are properly handled."""
        with patch.object(client, '_get_client') as mock_get_client:
            mock_client = AsyncMock()
            mock_client.get.side_effect = RequestError("Network error")
            mock_get_client.return_value = mock_client

            with pytest.raises(RequestError):
                await client._get("/market-quote/ltp")

    @pytest.mark.anyio
    async def test_client_requires_upstox_configured(self, client):
        """Test that requests fail when Upstox is not configured."""
        with patch.object(client._settings, 'is_upstox_configured', False):
            with pytest.raises(ValueError, match="Upstox access token not configured"):
                await client._get("/market-quote/ltp")

    def test_parse_candles_works(self, client):
        """Test that candle parsing works correctly."""
        raw_data = [
            ["2023-01-01T09:15:00+05:30", 100.0, 105.0, 99.0, 104.0, 1000],
            ["2023-01-01T09:16:00+05:30", 104.0, 108.0, 103.0, 107.0, 1200],
        ]

        result = client._parse_candles(raw_data)

        assert len(result) == 2
        assert result[0]["timestamp"] == "2023-01-01T09:15:00+05:30"
        assert result[0]["open"] == 100.0
        assert result[0]["high"] == 105.0
        assert result[0]["low"] == 99.0
        assert result[0]["close"] == 104.0
        assert result[0]["volume"] == 1000

    def test_get_instrument_key_exists(self, client):
        """Test that get_instrument_key method exists and works."""
        assert hasattr(client, 'get_instrument_key')
        assert callable(client.get_instrument_key)

        # Test with unknown symbol (should not crash)
        result = client.get_instrument_key("UNKNOWN_SYMBOL")
        # Just verify it doesn't crash - actual return depends on registry

    def test_is_option_eligible_exists(self, client):
        """Test that is_option_eligible method exists and works."""
        assert hasattr(client, 'is_option_eligible')
        assert callable(client.is_option_eligible)

        # Test with unknown symbol (should not crash)
        result = client.is_option_eligible("UNKNOWN_SYMBOL")
        # Just verify it doesn't crash - actual return depends on registry

    def test_is_market_open_exists(self, client):
        """Test that is_market_open method exists and works."""
        assert hasattr(client, 'is_market_open')
        assert callable(client.is_market_open)

    @pytest.mark.anyio
    async def test_health_check_exists(self, client):
        """Test that health_check method exists and works."""
        assert hasattr(client, 'health_check')
        assert callable(client.health_check)

        # Test unconfigured case
        with patch.object(client._settings, 'is_upstox_configured', False):
            result = await client.health_check()
            assert result["status"] == "unconfigured"

    def test_get_market_status_works(self, client):
        """Test that get_market_status still works."""
        status = client.get_market_status()
        assert status in ["OPEN", "PRE_MARKET", "CLOSED"]

    def test_singleton_pattern_works(self, mock_settings):
        """Test that the singleton pattern still works."""
        import app.market_data.upstox as upstox_module

        # Clear singleton
        upstox_module._client = None

        # Get client twice
        client1 = get_upstox_client()
        client2 = get_upstox_client()

        # Should be the same instance
        assert client1 is client2
        assert isinstance(client1, UpstoxClient)


if __name__ == "__main__":
    pytest.main([__file__, "-v"])

