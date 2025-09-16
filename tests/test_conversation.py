from agent.agent import get_agent
import asyncio

def run(coro):
    return asyncio.get_event_loop().run_until_complete(coro)

def test_mock_flow():
    agent = get_agent()  # default mock
    sid = "test:sms:123"
    r1 = run(agent.chat("Check availability for 2 guests on 2025-10-05", sid))
    assert "Rooms available" in r1
    r2 = run(agent.chat("Book Deluxe for John Doe", sid))
    assert "Confirmation" in r2 and "Pay link" in r2
