"""Read a synthetic wire 2 observation through the normal SDK worker."""

from dataclasses import replace

import numpy as np

from wow_sdk import FakeActuator, Frame, ManualClock, WowSDK
from wow_sdk.statebridge import META, META_TAG, N_CELLS, PROTOCOL, PROTOCOL_MAGIC, SESSION, decode, render


def main() -> None:
    clock = ManualClock()
    with WowSDK(actuator=FakeActuator(), clock=clock) as bot:
        words = [0] * N_CELLS
        words[PROTOCOL], words[META], words[SESSION] = PROTOCOL_MAGIC, META_TAG | 2, 1
        state = decode(words, {"player.health_pct": 0.8})
        assert state is not None
        frame = np.zeros((90, 668, 3), dtype=np.uint8)
        render(frame, replace(state, frame_id=1))
        bot.frame_slot.put(Frame(1, clock.mono_ns(), 0, frame))
        assert bot.state_slot.wait_newer(0, timeout=2) is not None
        output = bot.state()
        assert output is not None
        print(f"Wire {bot.status().protocol}, player health {output.player.health_pct}, armed {bot.armed}")


if __name__ == "__main__":
    main()
