class AuctionError(Exception):
    """A business-rule violation. ``code`` is machine readable, ``message`` is shown to users."""

    def __init__(self, message, code="invalid", status=400):
        super().__init__(message)
        self.message = message
        self.code = code
        self.status = status

    def as_dict(self):
        return {"ok": False, "error": self.message, "code": self.code}
