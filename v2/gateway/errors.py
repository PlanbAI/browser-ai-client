class GatewayError(Exception):
    def __init__(self, code: str, message: str, status: int = 503, *, submission: str = 'unknown'):
        super().__init__(message)
        self.code, self.status = code, status
        self.submission = submission
        self.routing = None
