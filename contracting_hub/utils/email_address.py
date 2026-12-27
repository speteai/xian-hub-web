"""Which text is exactly one mailbox."""

import re

MAX_ADDRESS_LENGTH = 254
_LABEL = r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?"
_ADDRESS = re.compile(
    rf"[a-z0-9.!#$%&'*+/=?^_`{{|}}~-]+@{_LABEL}(?:\.{_LABEL})+", re.ASCII | re.IGNORECASE
)


def is_mailbox(address: str) -> bool:
    """Accept what a browser's email field accepts, with a dot in the domain.

    Mail headers allow more, like `anything<me@example.com>`. That would let one mailbox
    confirm any number of accounts.
    """
    return len(address) <= MAX_ADDRESS_LENGTH and _ADDRESS.fullmatch(address) is not None


__all__ = ["is_mailbox"]
