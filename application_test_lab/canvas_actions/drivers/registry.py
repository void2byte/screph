"""Driver registry keyed by catalogue action id."""

DRIVERS: dict = {}


def driver(*identities):
    def register(function):
        for identity in identities:
            if identity in DRIVERS:
                raise ValueError(f"Duplicate Canvas action driver: {identity}")
            DRIVERS[identity] = function
        return function
    return register
