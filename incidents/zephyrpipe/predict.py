"""Reference by age and interval length, independent of the C queue implementation."""


def predict(policy, n, read_n, rounds):
    """A full interval owns one queued reference. Only the head may be partial."""
    if policy not in ("upstream", "purge", "drain", "candidate", "guarded"):
        raise ValueError("unknown reopen policy")
    if not 1 <= n <= 11 or not 0 <= read_n <= n or not 1 <= rounds <= 100000:
        raise ValueError("invalid repeated-open inputs")
    unread = b""
    lost = 0
    for i in range(rounds):
        if policy == "purge":
            lost += len(unread) // n
        if policy != "upstream":
            unread = b"" if policy == "candidate" else unread[:len(unread) % n]
        available = lost + (len(unread) + n - 1) // n < 4
        data = b""
        old = len(unread)
        if available:
            unread += bytes([1 + i % 251]) * n
            amount = len(unread) if i + 1 == rounds else read_n
            data, unread = unread[:amount], unread[amount:]
        if policy == "guarded":
            unread = b""
        queued, partial = divmod(len(unread), n)
        held = lost + queued + int(partial > 0)
        yield dict(opened=int(available), length=len(data), stale=min(old, len(data)),
                   queued=queued, partial=partial, held=held, refs=held,
                   lost_refs=lost, bytes=data)
        if not available:
            break


def close_expectation(policy, n, take, point):
    """Predict close progress from the last complete block and reader lifetime."""
    gated = policy == "guarded"
    stalled = n == 48 and take < 12 and not gated
    # A close within recovery runs out of simulated waiting time. The old
    # recovery then notices the request and the deferred worker runs later.
    late = point == 2 and not gated
    left = (n - take + 11) // 12 if not gated else 0
    remaining = (b"OLD" * 16)[take:n] if policy == "upstream" else b""
    payload = b"" if stalled else remaining + b"NEW"
    return dict(close_result=2 if gated and point else int(stalled or late),
                during_read=int(point == 1 and not gated),
                before_disabled=int(not gated and not stalled), closed=int(not stalled),
                held=left, refs=left, open_success=1, running=int(not stalled),
                length=len(payload), final_held=4 if stalled else 0,
                final_refs=4 if stalled else 0, bytes=payload)
