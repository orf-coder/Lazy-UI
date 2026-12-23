class UserError(Exception):
    """A problem the user can act on. The message is shown in the interface."""

    def __init__(self, message: str, status: int = 400):
        super().__init__(message)
        self.status = status
