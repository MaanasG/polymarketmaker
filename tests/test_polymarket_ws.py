import pytest

from shared.polymarket_ws import wait_for_ws_message


@pytest.mark.integration
@pytest.mark.asyncio
async def test_live_websocket_receives_message(active_token_id: str) -> None:
    message = await wait_for_ws_message([active_token_id], timeout=20.0)
    assert isinstance(message, dict)
    assert message
