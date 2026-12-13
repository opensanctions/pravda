"""Instance-scoped runtime configuration."""

from dataclasses import dataclass


@dataclass(frozen=True)
class Timeouts:
    """Wall-clock budgets for one capture attempt, in seconds.

    Expiry fails the snapshot or drops the artifact it bounded.
    Browser setup has a separate infrastructure timeout; storage is not timed.

        snapshot: One wall-clock bound over page capture and recording close.
        nav: Reaching the first commit of the target URL.
        load: The document's ``load`` event after commit.
        drive: The caller-provided drive callback.
        download: Waiting for the target's download, then saving it.
        dom_capture: Combined budget for best-effort settling and reading the
            DOM, with time reserved for the read even if mutations continue.
        dom_settle_quiet: Desired mutation-free duration. The DOM is read
            even if the settling window expires before it goes quiet.
        close: Additional cap on closing the recording context to finalize
            its recording, within the snapshot budget.
    """

    snapshot: float = 240.0
    nav: float = 10.0
    load: float = 30.0
    drive: float = 60.0
    download: float = 15.0
    dom_capture: float = 10.0
    dom_settle_quiet: float = 0.5
    close: float = 30.0
