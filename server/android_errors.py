"""Shared transport error for the independent Android API and its domain modules."""


class AndroidError(Exception):
    def __init__(self, message, code=409):
        super().__init__(message)
        self.code = code


class MissingNetworkRuntime(AndroidError):
    """Only an absent optional payload may be skipped during base image startup."""
    def __init__(self, abi):
        super().__init__('No packaged Android network runtime for ' + abi, 503)
        self.abi = abi
