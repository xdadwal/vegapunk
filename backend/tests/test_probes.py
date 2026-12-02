import asyncio

from vegapunk.ai.probes import Probes


def test_a_crashing_check_ends_failed_and_shutdown_cancels_the_rest():
    async def go():
        probes = Probes()

        async def crash(probe):
            raise RuntimeError("boom")

        async def hang(probe):
            await asyncio.sleep(3600)

        crashed = probes.start("https://a/v1", "m", crash)
        hanging = probes.start("https://b/v1", "m", hang)
        await asyncio.sleep(0)
        await asyncio.sleep(0)
        assert (crashed.state, crashed.error) == ("failed", "The check hit a problem.")
        await probes.shutdown()
        assert (hanging.state, hanging.error) == ("failed", "The check was stopped.")
        # a finished check can be started again
        again = probes.start("https://a/v1", "m", hang)
        assert again is not crashed
        await probes.shutdown()

    asyncio.run(go())
