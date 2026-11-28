from datetime import datetime, timedelta, timezone


class SimulatedClock:

    def __init__(self, start_time=None):
        self.current_time = start_time or datetime.now(timezone.utc)

    def now(self):
        return self.current_time

    def advance(self, minutes: int):
        if minutes < 0:
            raise ValueError("Cannot move time backwards")

        self.current_time += timedelta(minutes=minutes)
        return self.current_time
