"""Passive feedback analysis, for commands and observations with the same causal ID."""

from dataclasses import dataclass
import math


@dataclass
class Stop:
    token: str
    command_ns: int
    environment: str
    linear: float
    angular: float
    hold_ns: int
    max_gap_ns: int
    obstacle_ns: int | None = None
    decision_ns: int | None = None
    first_ns: int | None = None
    last_ns: int | None = None
    stationary_ns: int | None = None
    confirmed_ns: int | None = None

    def __post_init__(self):
        if (
            not self.token
            or self.environment not in ("simulation", "hardware")
            or not all(
                math.isfinite(v) and v > 0
                for v in (self.linear, self.angular, self.max_gap_ns, self.hold_ns)
            )
            or any(
                v is not None and not 0 <= v <= self.command_ns
                for v in (self.obstacle_ns, self.decision_ns)
            )
        ):
            raise ValueError("invalid stop observation contract")

    def observe(self, token, at_ns, speed, yaw, guard_zero):
        if (
            self.confirmed_ns is not None
            or token != self.token
            or at_ns <= self.command_ns
            or (self.last_ns is not None and at_ns <= self.last_ns)
        ):
            return False
        if self.last_ns is not None and at_ns - self.last_ns > self.max_gap_ns:
            self.stationary_ns = None
        self.last_ns = at_ns
        if not guard_zero or not all(map(math.isfinite, (speed, yaw))):
            self.stationary_ns = None
            return False
        if self.first_ns is None:
            self.first_ns = at_ns
        if abs(speed) >= self.linear or abs(yaw) >= self.angular:
            self.stationary_ns = None
            return False
        if self.stationary_ns is None:
            self.stationary_ns = at_ns
        if at_ns - self.stationary_ns >= self.hold_ns:
            self.confirmed_ns = at_ns
            return True
        return False

    def intervals(self):
        for name, begin, end in (
            ("brake_decision_to_command", self.decision_ns, self.command_ns),
            ("command_to_feedback", self.command_ns, self.first_ns),
            ("command_to_zero_velocity", self.command_ns, self.confirmed_ns),
            ("obstacle_to_stop", self.obstacle_ns, self.confirmed_ns),
        ):
            if begin is not None and end is not None:
                yield name, begin, end

    def emit(self, publisher, sequence):
        for stage, begin, end in self.intervals():
            publisher.record(
                self.token,
                "actuation",
                stage,
                sequence,
                begin,
                end,
                dict(
                    environment=self.environment,
                    linear_threshold=self.linear,
                    angular_threshold=self.angular,
                    hold_ms=self.hold_ns / 1e6,
                    max_gap_ms=self.max_gap_ns / 1e6,
                ),
            )
