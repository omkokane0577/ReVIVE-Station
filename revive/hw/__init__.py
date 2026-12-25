"""Station back-ends. Both emit the same events, so the rest of the software does not care which one is used.

Events passed to emit(kind, *args):
    ("step", test_name)           a test is starting
    ("current", milliamps)        live supply-current reading
    ("result", test_name, value)  raw measured value (string)
    ("log", text)                 free text for the operator log
"""


class StationError(Exception):
    pass


class Station:
    name = "base"

    def run(self, profile, emit, should_stop):
        """Run the profile's tests in order. Must switch the DUT supply off before returning."""
        raise NotImplementedError

    def abort(self):
        pass
